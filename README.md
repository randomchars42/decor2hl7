# decor2hl7

`decor2hl7` transforms clinical source data queried from a database to HL7
(currently CDA) using an ART-DECOR release and transaction. The normalized dataset and input pipeline remain target-neutral and will allow generation of FHIR documents in the future.

## Documentation

- [Usage](docs/user/index.md)
- [Development & technical reference](docs/index.md#developer-and-technical-reference)

ART-DECOR defines a dataset and a template.

With `decor2hl7` the data will flow like this:

```
(config) --> source database -- (mapping) --> normalized dataset -- (mapping) --> template -- (config) --> target
```

To facilitate this flow `decor2hl7` has three different levels:

1. Import the dataset and template definition from ART-DECOR & review (edit / add to) the recognized mapping between the dataset and the template. _This can be done once per dataset / template version and shared between users_. [Review a specification and publish a mapping](docs/user/specification-and-mapping.md)
2. Map the source data to the normalized dataset. Configure local access to source database and target. [Configure a site's input](docs/user/site-configuration.md)
3. Runtime. Data gets fetched from the database, processed and sent off to the receiver. Check executable values and maintain delivery state. Formal document validation remains with Stage 1. [Operate document generation](docs/user/runtime-operation.md)

## Requirements

- Python 3.10.8 or newer;
- an ODBC driver manager and database-specific ODBC driver when ODBC source
  extraction is enabled;
- Java for setup/build and explicit CDA conformance validation;
- network access to acquire uncached ART-DECOR artifacts during `fetch`.

CSV and native SQLite operation use only the Python standard library. Direct
ODBC extraction uses the optional `pyodbc` dependency; install it with
`python3 -m pip install -e '.[odbc]'` and provide the database-specific ODBC
driver. Setup/build validation packages are
checksum-pinned and cached by `fetch`.

## Install

Currently, `decor2hl7` must be installed from source:

```bash
git clone https://github.com/randomchars42/decor2hl7.git
cd decor2hl7
python3 -m pip install -e .
```

Once the package is published, the editable source installation can be
replaced with `python3 -m pip install decor2hl7`.

## Create a workspace

Create the working directory outside the source checkout:

```bash
cd ..
mkdir decor2hl7-work
cd decor2hl7-work
decor2hl7-spec init
```

CLI text and generated Markdown default to English. To create a workspace with
German explanatory prose, use:

```bash
decor2hl7-spec --output-language de init
```

This setting is independent of ART-DECOR retrieval language and CDA document
language. See [Output language and technical terminology](docs/topics/output-language.md).

Only the specification workflow uses a workspace:

```text
WORKSPACE/
├── decor2hl7.json                   version / transaction and reviewed extensions
├── config/                          acquisition hints and reviewed overlays
├── spec/<release>/                  fetched cache and transaction closures
├── model/<release>/<transaction>/   compiled models, audit and proposal
├── mapping/<release>/<transaction>/ reviewed portable target mapping
└── test/<release>/<transaction>/    mapping verification and formal validation
```

Preserve reviewed mappings and configuration before deleting a workspace. To
rebuild a known reviewed reference, follow the [explicit recovery sequence](docs/user/specification-and-mapping.md#rebuild-the-reviewed-reference-from-a-new-workspace).
Stage 2 requires no workspace. Stage 3 uses an explicitly selected persistent
runtime directory for output and lineage, with no initialization step.

## Command overview

Each production stage has its own entry point with stage-specific help.
All are provided by the same installation.

| Stage | Entry point | Example |
| --- | --- | --- |
| Specification and mapping | `decor2hl7-spec` | `decor2hl7-spec check-cda-mapping` |
| Site input configuration | `decor2hl7-site` | `decor2hl7-site check-site --config config.json` |
| Runtime operation | `decor2hl7-runtime` | `decor2hl7-runtime check-runtime --config config.json` |

The three CLIs share argument conventions, localized help and error handling.
Only Stage 1 accepts `--root`. An independent test utility,
`decor2hl7-test --root WORKSPACE setup-integration-test --output DIRECTORY`,
prepares cross-stage synthetic rehearsals.

```bash
#
# Stage 1: specification and mapping setup, once per version / transaction
#

# list available versions
decor2hl7-spec list-versions

# set the version
decor2hl7-spec set-version RELEASE

# list available transactions for this version
decor2hl7-spec list-transactions

# set the transaction
decor2hl7-spec set-transaction TRANSACTION

# fetch all necessary concepts, templates etc.
# (this might take a while)
decor2hl7-spec fetch

# build the configuration
decor2hl7-spec build

# generate mapping proposals
decor2hl7-spec init-cda-mapping

# now review those mappings

# check the defined mappings
decor2hl7-spec check-cda-mapping
decor2hl7-spec compile-template --output compiled

#
# Stage 2: site configuration, once per site
#
# Author site.json and any required SQL yourself.
decor2hl7-site check-site \
  --input-definition /data/compiled/input-definition.json \
  --site-config /data/site/site.json

#
# Stage 3: runtime operation
#
decor2hl7-runtime check-runtime \
  --template-dir /data/compiled --site-config /data/site/site.json \
  --connections /etc/decor2hl7/connections.json

decor2hl7-runtime transform \
  --template-dir /data/compiled --site-config /data/site/site.json \
  --input /data/clinical-export --runtime-dir /var/lib/decor2hl7
```

Use the actual directory produced by `compile-template --output` (the examples
above assume `/data/compiled`). It contains `input-definition.json` and
`template.json`, which must be kept together. Add `--catalogue` to
`compile-template` to also write a localized, human-readable
`input-definition.md` (no proposed source mapping). Stage 2 needs only the definition
and authored configuration; it reads no source records and produces no files.
SQL paths are relative to the authored site file. Runtime consumes the original
reviewed files, without packaging, recompilation, or access to the full models.

### Optional path configuration

Instead of repeating path flags, place the following flat JSON in a
`config.json` anywhere suitable:

```json
{
  "template_dir": "/data/compiled",
  "site_config": "/data/site/site.json",
  "connections": "/etc/decor2hl7/connections.json",
  "runtime_dir": "/var/lib/decor2hl7",
  "input": "/data/clinical-export"
}
```

```bash
decor2hl7-site check-site --config config.json
decor2hl7-runtime check-runtime --config config.json
decor2hl7-runtime check-input --config config.json
decor2hl7-runtime transform --config config.json --report /data/review.json
decor2hl7-runtime send --config config.json
decor2hl7-runtime status --config config.json
```

The config accepts path strings only, using the flag name with underscores
instead of hyphens: `template_dir`, `input_definition`, `site_config`,
`connections`, `runtime_dir`, `input`, `output`, `report`, `records`,
`snapshot_output`. Unknown keys, nonstrings and empty paths are errors.
Relative paths are resolved beside the config file, explicit flag paths
relative to the current directory. Each command uses only its applicable
paths; explicit flags always override config values. The `template_dir` key (or `--template-dir` flag) names the directory selected by
`compile-template --output`, not a required directory name. For commands requiring
`input_definition`, the config can specify that file or derive it from its
`template_dir` directory. No config file is loaded implicitly. No clinical policy,
credentials or non-path options belong in it.

The runtime directory contains `out/<release>/<transaction>/` and `state/`.
Keep these together and retain them across specification revisions of the same
delivery stream. Keep independent sites/streams in separate runtime directories.
Version the reviewed site files and compiled artifact directories; do not edit
them during operation. Private credentials belong only in the explicitly
selected `connections.json`; database and spool paths are relative to that file.
Neither runtime nor site commands look for a specification workspace.

For configured ODBC or SQLite sources, use `extract-source --config config.json
--output /data/snapshots/review-1` for standalone extraction and `run-source
--config config.json --send` for scheduled extraction, normalization and delivery.
A combined CSV run uses `run --config config.json --send`. Only enable sending
after independent validation and receiver-specific checks.

Stage 1 tests are independent: `setup-test --scenario valid-reference-cases`
and `test-cda-mapping` exercise authored normalized records using runtime
`construct`, then validate actual output through the specification CLI.
Use `validate-dataset REPORT`, `validate-transformation REPORT` and
`validate-cda XML...` in the matching specification workspace. Runtime
construction is not independent clinical conformance.
`decor2hl7-test setup-integration-test --output DIRECTORY` creates a synthetic SQLite rehearsal
with separate specification, portable, site and runtime paths and a convenience
config. See the [testing guide](docs/user/testing.md#build-a-runnable-sqlite-baseline).

## Project maintenance

For repository development, install the development dependencies and run:

```bash
python3 -m pip install -e '.[dev]'
make check
```

`make check-unit` runs the repository-contained suite without the companion
reference workspace. `make check-reference` requires the exact companion
workspace and fails rather than skipping when it is absent or stale. The full
`make check` gate runs both tiers, including the end-to-end reference mapping
test.

If the exact companion workspace has a different local path, use
`make check REFERENCE_WORKSPACE=/path/to/reference-workspace`. Its required
release/transaction identity and baseline checks remain unchanged.

Release verification also regenerates the companion reference workspace and
reviews its baseline changes with `make baseline`. Generated coverage counts
and conformance diagnostics belong in generated artifacts and fixtures rather
than durable prose.

Runtime accepts the current configuration, SQLite state and sidecar formats.
Malformed non-null mappings, mismatched mapping locks, invalid CSV structure and
incomplete pending metadata fail explicitly. Existing delivered revisions remain
available when a correction is generated. No automatic old-format migration is
provided; keep the reviewed mapping lock beside the specification-side mapping.

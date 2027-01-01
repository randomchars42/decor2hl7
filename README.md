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
decor2hl7 init
```

CLI text and generated Markdown default to English. To create a workspace with
German explanatory prose, use:

```bash
decor2hl7 --output-language de init
```

This setting is independent of ART-DECOR retrieval language and CDA document
language. See [Output language and technical terminology](docs/topics/output-language.md).

The workspace separates generated specification/model products, portable
mapping decisions, site configuration, test output, runtime output, and state:

```text
WORKSPACE/
├── decor2hl7.json                   version / transaction selection and
|                                    reviewed local model extensions
├── config/                          acquisition hints and reviewed overlays
├── spec/<release>/                  fetched cache and transaction closures
├── model/<release>/<transaction>/   generated models, audit data, and proposal
├── mapping/<release>/<transaction>/ reviewed portable target mapping
├── site/<release>/<transaction>/    authored site.json and optional SQL
├── portable/                        specification execution files
├── deployment/                      checked runtime products
├── connections.json                 private runtime connections (optional)
├── test/<release>/<transaction>/    isolated mapping verification
├── out/<release>/<transaction>/     generated runtime documents
└── state/                           SQLite lineage, snapshots, runs, quarantine
```

Generated `spec/`, `model/`, `test/`, and `out/` content can be rebuilt.
Preserve reviewed mapping and site configuration before removing a workspace.

## Command overview

The `decor2hl7` command exposes the complete workflow. The same installation
also provides three optional entry points with stage-specific help.

| Stage | Entry point | Example |
| --- | --- | --- |
| Specification and mapping | `decor2hl7-spec` | `decor2hl7-spec check-cda-mapping` |
| Site input configuration | `decor2hl7-site` | `decor2hl7-site check-site` |
| Runtime operation | `decor2hl7-runtime` | `decor2hl7-runtime check-deployment` |

Use the same global options and command arguments with either entry point.
`setup-integration-test` is the combined CLI command for cross-stage rehearsals.

```bash
#
# Stage 1: specification and mapping setup, once per version / transaction
#

# list available versions
decor2hl7 list-versions

# set the version
decor2hl7 set-version RELEASE

# list available transactions for this version
decor2hl7 list-transactions

# set the transaction
decor2hl7 set-transaction TRANSACTION

# fetch all necessary concepts, templates etc.
# (this might take a while)
decor2hl7 fetch

# build the configuration
decor2hl7 build

# generate mapping proposals
decor2hl7 init-cda-mapping

# now review those mappings

# check the defined mappings
decor2hl7 check-cda-mapping
decor2hl7-spec compile-template --output portable

#
# Stage 2: site configuration, once per site
#

# Author site.json and any required SQL yourself.
# No source data or mapping guesses are needed.
decor2hl7-site check-site

# Compile the reviewed site into a new deployment directory
decor2hl7 compile-deployment --output deployment

# Isolated mapping verification with matching packaged cases
decor2hl7 setup-test --scenario valid-reference-cases
decor2hl7 test-cda-mapping

# Independent SQLite integration rehearsal from this reviewed setup
decor2hl7 setup-integration-test --output /tmp/decor2hl7-integration

#
# Stage 3: runtime operation
#

decor2hl7-runtime check-deployment
decor2hl7-runtime check-input --input /data/clinical-export
decor2hl7-runtime extract-source --output /data/snapshots/review-1
decor2hl7-runtime transform --input /data/clinical-export
decor2hl7-runtime send
decor2hl7-runtime status
```

The specification-owned `compile-template` command validates the reviewed
mapping and prepares static CDA assignments, tree and narrative rules. Share
only its `portable/` directory (`input-definition.json`, `template.json`)
with a site; the selection, lock, mapping review and ART-DECOR cache stay at
the specification, along with the full compiled models. Stage 2 reads only
`input-definition.json` for site configuration and passes the template through unchanged.
Stage 2 accepts `--portable PATH` on all site commands
(default `ROOT/portable`). Its `compile-deployment` command copies these files
unchanged and adds checked site.json and active SQL in
a new deployment directory. No deployment manifest or checksum verification
is needed. Runtime restores the prepared products without
compilation. Mapping-fixture verification uses authored normalized records with the runtime construction diagnostic in a disposable directory, then validates actual output through the specification CLI. No site compilation, ingestion or state is involved. Formal dataset and CDA validation
are separate from execution. Use `decor2hl7-spec validate-dataset REPORT` or
`validate-transformation REPORT` on a fresh diagnostic `transform --report REPORT`,
and `decor2hl7-spec validate-cda XML...` with the selected specification workspace
for XSD and Schematron. The runtime deployment contains no conformance validators. The default is `ROOT/deployment`; pass
`--deployment PATH` on any runtime command to use another directory. Local
connection settings belong in `ROOT/connections.json` or the explicit
`--connections PATH`. Previous site and flat record formats are not supported. Recompile to a new directory when SQL, mappings or
transformation policy change. See
[Compile a deployment](docs/topics/input-runtime-and-delivery.md#compile-a-deployment).

`check-deployment` loads the required execution files and checks any configured
source connection. `check-cda-mapping` verifies release integrity and compiled-to-source parity; `check-site` checks only site configuration and SQL files; `check-input` checks and normalizes a real input snapshot using the deployment.

Use `decor2hl7 run --input /data/clinical-export --send` only after the separate
validation and delivery steps are understood for the deployment.
For a configured ODBC or SQLite source, `decor2hl7 run-source --send` performs
bounded extraction into a replayable atomic snapshot and then uses the identical
ingestion, transformation, delivery, and SQLite lineage pipeline. See the
[site configuration guide](docs/user/site-configuration.md#3-add-database-extraction-when-needed)
for native SQLite input. The [testing guide](docs/user/testing.md#build-a-runnable-sqlite-baseline)
explains the packaged scenarios, independent setup command, local spool and
optional receiver rehearsal.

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

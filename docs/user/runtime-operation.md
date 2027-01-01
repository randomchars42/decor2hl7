# Operate document generation

Process an approved source snapshot, inspect the generated documents, then
deliver them. Run the operation commands through `decor2hl7` or the equivalent
`decor2hl7-runtime` entry point.

## Explicit runtime paths

Runtime reads approved Stage 1 artifacts and Stage 2 site files directly.
It neither uses nor initializes a specification workspace. The operator
chooses an independent persistent runtime directory with `--runtime-dir`:

```text
RUNTIME/
├── out/<release>/<transaction>/     XML and pending JSON sidecars
└── state/                           SQLite history, snapshots, quarantine, lock
```

Use the same runtime directory across specification revisions of a delivery
stream; independent sites/streams need separate directories. Private
connection details are in `connections.json`. Relative database and spool
paths resolve beside that file. Normalization uses `--input` for CSV snapshots.
The paired compiled artifacts are supplied through `--template-dir`, the authored
site through `--site-config`. See [path configuration](../../README.md#optional-path-configuration)
for the optional convenience file. Use reviewed, stable versions of the inputs
rather than editing files during execution.

## Populate the practice workspace

If you followed guide 2, use `/data/decor2hl7-site-test` and its reviewed
configuration and copied snapshot. Otherwise create a synthetic environment:

```bash
decor2hl7-test --root /data/decor2hl7-reference setup-integration-test \
  --output /tmp/decor2hl7-integration
cd /tmp/decor2hl7-integration
decor2hl7-runtime check-runtime --config config.json
decor2hl7-runtime extract-source --config config.json --output /data/decor2hl7-test-input --since 2026-06-01
```

Setup copies the exact specification and reviewed mapping into `workspace/`,
publishes the compiled artifacts into `compiled/`, creates scenario site
files in `site/` and generates a fictional `input/source.sqlite`. It writes a
path-only `config.json` and private connection settings, with a fresh
`runtime/` directory selected for operation. Setup sends nothing. Open
`README.md`, `fixture/expected.json` and `integration-test.json` for commands,
expectations and initial identities. The examples below run from the generated
environment root and use its config; substitute your own paths for real
operations. Matching scenarios exist for different exact release identities.

## 1. Check the files for this run

Check configuration first, then the actual input. Resolve identity,
configuration, or input errors before preparing delivery.

```bash
decor2hl7-runtime check-runtime --config config.json
```

`check-runtime` checks the compiled products and configured database access.
Input and record checks run during transformation. To check normalization alone, run `decor2hl7-runtime check-input --config config.json --input PATH --report REPORT`. For source artifact integrity and compiled-to-source parity, use `check-cda-mapping` in the specification workspace.

For a configured database source, first create a snapshot with
`extract-source --config config.json --output /data/snapshots/review-1` and use that path as
`--input` throughout the review. The destination must be new; inspect its
`.decor2hl7-snapshot.json` for the selected window and row counts.

## 2. Prepare and inspect the documents

Transform the snapshot without sending. Optionally add `--report PATH` to
write a new JSON report with normalized clinical values, binding and rendering
evidence; keep the report private. Formal dataset and CDA checks run separately
through the specification CLI, using its own selected workspace. Changed valid records produce paired
files under `runtime/out/2026.1.2/notaufnahmeregister--60/`:

```text
SCENARIO-01--<hash>-v1.xml     CDA document for the case
SCENARIO-01--<hash>-v1.json    identity, validation messages, warnings, source provenance
```

The filename contains a sanitized case key and a hash; the sidecar's `key`
identifies the original case. Inspect these in order:

1. Read the command summary. `emitted` reports prepared documents;
   `unchanged` reports records already committed with the same relevant content;
   `invalid` and `quarantined` need investigation.
2. Open the matching JSON sidecar. Check `validation`, `render_warnings`, and
   the document version. For `run-source`, `source_snapshot` records extraction
   provenance.
3. Open the XML and compare it with the input. For the site guide's example,
   find the postal code under `recordTarget/patientRole/addr/postalCode` and
   compare diagnosis texts with their source occurrences.
4. Validate the XML independently. Open `validation/first-run.md` for the
   overall status and validation stages; the adjacent JSON contains complete
   diagnostics, including affected files and locations.

Prepare and check pending status. Run the independent CDA validation from the
matching specification workspace, with explicit XML paths if the runtime is
deployed elsewhere:

```bash
decor2hl7-runtime transform --config config.json --input /data/decor2hl7-test-input
decor2hl7-spec --root workspace validate-cda runtime/out/2026.1.2/notaufnahmeregister--60/*.xml \
  --report runtime/out/2026.1.2/notaufnahmeregister--60/validation/first-run
decor2hl7-runtime status --config config.json
```

Expect pending documents after a successful first transformation. Delivery and
lineage advance after successful handover. Keep pending XML and JSON sidecars
together and unchanged; delivery checks their identity and XML checksum.
Independent CDA conformance is a separate gate from mapping and input validity.

## 3. Deliver the reviewed output

Send the pending documents after inspection and validation. To deliver only
specific reviewed documents, pass their XML filenames to `send`.

With the practice spool configuration, a successful handover creates:

```text
runtime/spool/
└── YYYY-MM/
    └── <document-stem>/
        ├── <document-stem>.xml
        └── <document-stem>.json
```

The pair becomes visible atomically. Check `status`: `pending_documents`
should clear for the delivered batch, and `delivered_documents` includes local
spool handovers. Confirm downstream import through the receiver's own interface.

```bash
decor2hl7-runtime send --config config.json
decor2hl7-runtime status --config config.json
```

An identical spool retry is safe; conflicting content at the same destination
is rejected. Retry reuses the pending document and preparation month. If spool
publication succeeded before a process stopped, a subsequent transforming run
can recover its local state commit; the summary reports this as `recovered`.

## 4. Repeat or schedule the established workflow

An unchanged record produces no new committed version. Relevant changes to
source data, mapping, compiled specification, site policy, or the renderer
produce a correction. Inspect its new document `id`, stable `setId`, incremented
`versionNumber`, and `relatedDocument typeCode="RPLC"` reference to the prior
committed document. Older delivered XML and sidecars remain available.

For an approved CSV pipeline, transformation and delivery can be combined:

```bash
decor2hl7-runtime run --config config.json --input /data/decor2hl7-test-input --send
decor2hl7-runtime status --config config.json
```

For a configured ODBC or SQLite source, first preview extraction and
classification, then enable delivery:

```bash
decor2hl7-runtime run-source --config config.json --since 2026-06-01 --dry-run
decor2hl7-runtime run-source --config config.json --since 2026-06-01 --send
decor2hl7-runtime status --config config.json
```

The explicit date includes the fixed synthetic records. For a real source, use
the site's approved rescan window. Each invocation creates a replayable snapshot
under `runtime/state/snapshots/`.
The dry run creates source evidence but no XML or document-state commit.
`--snapshot-output PATH` selects a new snapshot directory, and
`--since YYYY-MM-DD` changes the rescan window. `--limit 20` is a development
preview recorded as partial, so it does not advance the completed-snapshot
watermark.

When the freshness guard rejects a snapshot, check replication and the maximum
case write timestamp before retrying. Changing the database, query, or input
relationships starts a separate source baseline.

## 5. Investigate failures and preserve state

For an individual rejected record, open
`runtime/state/quarantine/<run-id>/<case-stem>.json`. Its `stage`, `problems`, and
`record` identify the failing step and normalized values. Later records can
continue; `operation.failure_threshold` controls the overall exit result.
Configuration, extraction, locking, and SQLite failures abort the run.

| Finding | Inspect or return to |
|---|---|
| Missing execution product or selected identity | Specification/site setup and build diagnostics |
| File, column, join, parsing, alias, identifier, or timezone error | Site JSON and the original snapshot |
| Unresolved clinical correspondence | Mapping decision card and clinical review |
| XSD or Schematron failure | Validation Markdown/JSON, affected XML, and mapping reviewer |
| Database error or stale snapshot | SQL files, snapshot manifest, and replication owner |
| Delivery or receiver rejection | Transport settings and the receiver's response |

Preserve the input snapshot, failed output, and reports for diagnosis. Back up
`runtime/state/state.sqlite`: it owns version and replacement lineage. Only current
state and complete current sidecar formats are accepted; legacy import requires
an explicit conversion. Apply site access and retention rules to snapshots,
output, quarantine, state, and the spool.

The generic HTTP adapter requires a separately agreed receiver protocol for
authentication, acknowledgements, and idempotency. Local CDA conformance and
spool success do not establish receiver acceptance; known receiver constraints
are recorded in [open boundaries](../open-boundaries.md#validation-and-delivery).
Further state and delivery details are in the
[technical runtime contract](../topics/input-runtime-and-delivery.md#runtime).

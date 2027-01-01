# Configure a site's input

Connect your source export to the reviewed dataset model.

## Workspace for site configuration

Start with the `portable/` directory published in guide 1 (two files:
`constraints.json`, `template.json`). Put it at the root of your site
workspace or pass `--portable PATH` to each site command. Neither
`decor2hl7.json` nor the original mapping/lock or specification is needed.
The practice workspace includes the original specification only for testing:

```text
/data/decor2hl7-test-input/                    CSV copy for the column/join exercise
/data/decor2hl7-site-test/
├── README.md                                commands for the generated setup
├── integration-test.json                     identities and initial checksums
├── scenario/                                preserved authored cases
├── fixture/                                 fictional CSVs and expected.json
├── input/source.sqlite                      synthetic source, outside workspace/
└── workspace/
    ├── decor2hl7.json                        selected specification
    ├── spec/                                exact evidence and validation tools
    ├── model/2026.1.2/notaufnahmeregister--60/ compiled models and validator
    ├── mapping/2026.1.2/notaufnahmeregister--60/ reviewed mapping and lock (test only)
    ├── portable/                            two portable execution files
    └── site/2026.1.2/
        ├── site.json                        input relationships and test-site values
        └── notaufnahmeregister--60/          CSV/code mappings and extraction SQL
```

Read field names and site placeholder requirements from
`portable/constraints.json`. The site does not read or modify the template. Record local filenames, columns, codes, and
joins in `site/`. The `cda.values` and `cda.fallback_if_active` objects may
contain only the targets delegated to their respective channels by the reviewed
Stage 1 mapping. To change the available placeholders, update the reviewed
mapping and compile a new portable template.

Store deployment-specific SQL and input mappings in a private repository or
an access-controlled configuration directory. Keep credentials, populated
deployment settings, and clinical snapshots outside source control.

If you already have a site bundle, pass the directory containing `site.json`,
`csv-mapping.json`, `codes-mapping.json`, and any extraction SQL as
`--site-config`. Use `extract-source` to create the first CSV snapshot from
the configured database. The commands in the practice exercise generate a
bundle for a new CSV layout.

In Windows Notepad, use **UTF-8 with BOM** when saving local JSON configuration
or extraction SQL. The marker lets Notepad recognize UTF-8 when it reopens the
file. `decor2hl7` also reads UTF-8 files saved without the marker.

## Populate the practice workspace

Use the reviewed `/data/decor2hl7-test` setup from
[guide 1's setup](specification-and-mapping.md#set-up-the-practice-workspace).
If starting here, substitute your prepared specification workspace. Its selected
models, reviewed mapping, lock, and fetched specification must agree.

Create a separate environment with a matching packaged scenario, then check its
generated SQLite source:

```bash
decor2hl7 --root /data/decor2hl7-test setup-integration-test \
  --output /data/decor2hl7-site-test
cd /data/decor2hl7-site-test/workspace
decor2hl7 check
decor2hl7 extract-source --output ../input/baseline-1 --since 2026-06-01
decor2hl7 check-input --input ../input/baseline-1
cp -a ../fixture/input /data/decor2hl7-test-input
```

Use new environment, snapshot, and CSV-copy directories; the environment must be
outside the source workspace. Expect a complete CSV set in `../input/baseline-1/`,
including cases, diagnoses, medications, and vital signs. Compare row counts and
the fixed write timestamp in `.decor2hl7-snapshot.json` with
`../integration-test.json`.

The generated site files contain fictional identifiers, local aliases, required
CDA values, SQL, and local spool transport. They describe the scenario; test
your actual site configuration separately using the [site test setup](testing.md#2-test-the-site-input).
The synthetic setup includes the reviewed specification for independent
validation and produces the portable files. Keep the source workspace for
the full mapping-review reports.

For the CSV exercise below, the last command makes an editable copy of the
authored input. In `site/2026.1.2/site.json`, set `source.adapter` to `null` to
use that copy. Then adapt two column mappings and a diagnosis key, keeping all
other supplied data and configuration.

Examples use release `2026.1.2`, transaction `notaufnahmeregister--60`, and
commands run from the workspace root. JSON examples are excerpts to merge into
the named generated files; retain the rest of their configuration.

## 1. Prepare a small source snapshot

In `/data/decor2hl7-test-input/`, rename only these CSV headers to simulate a
local export:

| File | Existing header | New header |
|---|---|---|
| `cases.csv` | `patient.anschrift.postleitzahl` | `postcode` |
| `diagnoses.csv` | `occurrence_1` | `diagnosis_id` |
| `diagnoses.csv` | `abschlussdiagnosen.abschlussdiagnose.freitext_abschlussdiagnose` | `diagnosis_text` |

Keep every other column and row. The relevant part of the input layout is:

```text
/data/decor2hl7-test-input/
├── cases.csv
└── diagnoses.csv
```

These excerpts show only the renamed columns. `cases.csv` has one row per case:

```csv
case_id,postcode
SCENARIO-01,10111
SCENARIO-02,10112
```

`diagnoses.csv` has one row per diagnosis, with the same case key and a stable
diagnosis identifier:

```csv
case_id,diagnosis_id,diagnosis_text
SCENARIO-01,diagnosis-1,"Kreislaufstillstand, erfolgreich reanimiert"
SCENARIO-02,diagnosis-1,Akute schwere Asthmaexazerbation
```

All files in a snapshot describe the same cases and related rows. For your own
site, replace this fictional export with representative source files and retain
the selected dataset's required values.

Generate proposals using the actual join column, then initialize the site files:

```bash
decor2hl7 propose-input --input /data/decor2hl7-test-input --join-column case_id
decor2hl7 init-site-config
```

## 2. Review the generated files in order

The default layout separates release-wide settings from transaction mappings:

```text
site/2026.1.2/
├── site.json
└── notaufnahmeregister--60/
    ├── csv-mapping.json
    ├── csv-mapping.md
    ├── codes-mapping.json
    ├── codes-mapping.md
    └── *.proposed.json
```

1. Open `csv-mapping.md`. Find the intended dataset path and compare the
   proposed source and column with the CSV headers. Expect gaps where names do
   not match. Record the corrected choices in `csv-mapping.json`.
2. Open `codes-mapping.md`. Look for raw local values without a canonical
   dataset value. Record approved aliases in `codes-mapping.json`.
3. Edit `site.json` to describe the files, joins, repeated rows, timezone,
   identifiers, and deployment values.

The Markdown guides explain generated proposals; your edited JSON controls the
run. Initialization preserves the seeded JSON choices. Align them with the
renamed sample columns by merging these entries into
`site/2026.1.2/notaufnahmeregister--60/csv-mapping.json`:

```json
{
  "join": { "column": "case_id" },
  "fields": {
    "patient.anschrift.postleitzahl": "cases:postcode",
    "abschlussdiagnosen.abschlussdiagnose.freitext_abschlussdiagnose": "diagnoses:diagnosis_text"
  }
}
```

In `site/2026.1.2/site.json`, configure the corresponding input relationships:

```json
{
  "input": {
    "join_column": "case_id",
    "case_source": "cases",
    "delimiter": ",",
    "sources": {
      "cases": { "file": "cases.csv", "cardinality": "1:1" },
      "diagnoses": {
        "file": "diagnoses.csv",
        "cardinality": "1:n",
        "occurrence_keys": {
          "abschlussdiagnosen.abschlussdiagnose": "diagnosis_id"
        }
      }
    }
  }
}
```

The case identifier connects the files. `diagnosis_id` identifies each diagnosis
within its case; different cases may both use `diagnosis-1`. Keep the other
fixture sources and their occurrence keys when merging this excerpt. For a new
site, review every generated `1:1` assumption. If order matters, add `order_by`
columns to the source; keys still define identity.

The practice configuration supplies `timezone`, `organization`, and fictional
identifiers. For a real site, replace them with approved deployment values.
For coded input, map local aliases to accepted values shown in the code guide;
a value outside the dataset domain needs review. Run `decor2hl7 check-cda-mapping`
to list site requirements, then fill `cda.values` and `cda.fallback_if_active` in
`site.json`. For explanations, consult the source workspace's
`cda-mapping-trees-extended.md` (`◆` and `R:` lines).

The practice setup already uses a local file handover:

```json
{
  "transport": { "adapter": "spool", "directory": "spool" }
}
```

A relative spool directory resolves from the workspace root. Preserve the
portable mapping when adapting local files and codes.

## 3. Add database extraction when needed

The initial extraction exercised the generated SQLite queries. To repeat that
baseline after the CSV exercise, create a fresh
[SQLite rehearsal](testing.md#build-a-runnable-sqlite-baseline). Its original
column names differ from the renamed CSVs. The SQL excerpts below illustrate
adapting queries to your own source schema.

For ODBC or SQLite, keep the same CSV mappings and input relationships. Create
one query per input source under the transaction directory:

```text
site/2026.1.2/notaufnahmeregister--60/sql/
├── cases.sql
└── diagnoses.sql
```

For example, adapt these queries to your schema. Each accepts one lower-bound
date parameter, and its column names match the snapshot above.

`sql/cases.sql`:

```sql
SELECT case_id, postcode, written_at
FROM source_cases
WHERE written_at >= ?;
```

`sql/diagnoses.sql`:

```sql
SELECT d.case_id, d.diagnosis_id, d.diagnosis_text
FROM source_diagnoses d
JOIN source_cases c ON c.case_id = d.case_id
WHERE c.written_at >= ?;
```

In `site/2026.1.2/site.json`, a native SQLite source could use:

```json
{
  "source": {
    "adapter": "sqlite",
    "database": "/data/source/clinical.sqlite",
    "written_at_column": "written_at",
    "window_days": 90,
    "queries": {
      "cases": "sql/cases.sql",
      "diagnoses": "sql/diagnoses.sql"
    },
    "require_snapshot_advance": false
  }
}
```

The database must exist. Relative database paths resolve beside `site.json`;
SQL paths resolve from the transaction directory. SQLite reads all queries in
one read transaction and expects ISO text timestamps in a consistent timezone.

For ODBC, install the optional [ODBC dependency and driver](../../README.md#requirements)
and adapt SQL to that database's dialect. Set `source.adapter` to `odbc` and
choose one way to supply the connection settings:

- Set `source.dsn_env` to the name of the environment variable supplying the
  ODBC DSN or connection string.
- For a direct SQL Server connection, set `source.server`, `source.database`,
  `source.username`, and `source.password` in the deployed `site.json`. The
  server can include a TCP port, for example `tcp:sql.example.org,1433`. Set
  `source.driver` to the exact installed driver name if it differs from the
  default `ODBC Driver 18 for SQL Server`. This option needs only the ODBC
  driver on Windows.
- To use a registered ODBC data source with a local SQL Server login, set
  `source.dsn`, `source.username`, and `source.password`.

When switching modes, remove the old connection settings and keep the query
and extraction settings. A password in `site.json` is plaintext. Keep the
populated file outside source control in an access-controlled directory.

On Windows, install an ODBC driver that matches your Python architecture and
install `tzdata` in the same Python environment so the site timezone can be
resolved. From the application checkout in PowerShell, run
`python -m pip install '.[odbc]' tzdata`.

Enable `require_snapshot_advance` only when the case write timestamp or
replication watermark advances after every successful replication. Otherwise
leave it disabled and monitor replication separately.

## 4. Validate a snapshot and hand over

First follow the [site test setup](testing.md#2-test-the-site-input) to copy your
site bundle, prepare representative input, and check both valid and invalid
cases in an isolated workspace.

For CSV input, run the site check below. Review errors for the source filename,
column, dataset path, and offending value before changing the owning JSON file.
The combined `decor2hl7 check` is available only in a workspace that also
contains the reviewed specification and mapping.

```bash
decor2hl7-site check-input --input /data/decor2hl7-test-input
```

For a database source, the runtime preflight verifies queries and connectivity. Extract
into a **new** directory, then check that exact snapshot for local input and
conversion problems. Formal normalized dataset validation is a separate
specification-side test:

```bash
decor2hl7-site compile-deployment --output /data/acceptance-deployment
decor2hl7-runtime check-deployment --deployment /data/acceptance-deployment
decor2hl7-runtime extract-source --deployment /data/acceptance-deployment --output /data/snapshots/acceptance-1
decor2hl7-site check-input --input /data/snapshots/acceptance-1
```

Expect the configured CSV files and `.decor2hl7-snapshot.json` in the extracted
directory. The manifest records the window, row counts, and maximum case write
timestamp; compare these with the intended export. Extraction does not advance
document lineage.

Compile the reviewed configuration as directed below and hand over the compiled
deployment, input location or private database connection settings, and receiver
connection instructions. Keep the reviewed setup for future recompilation.
Continue with a transformation and output inspection in
[Operate document generation](runtime-operation.md). For unresolved join,
occurrence, or source behavior, consult the
[technical input contract](../topics/input-runtime-and-delivery.md).

For local delivery, unchanged replay, corrections, and rejected records, continue
with the [runtime rehearsal](testing.md#3-test-runtime-and-delivery).


## Compile the reviewed configuration

When the site files and portable execution files are ready, produce a
checked deployment in a new directory:

```bash
decor2hl7-site compile-deployment --output /data/deployment-2026.1.2
```

The same `--site-config` and `--portable` overrides are available. The command
copies the two prepared files and active reviewed SQL unchanged, and adds
site input and value mappings and policy. There is no deployment manifest
or checksum verification.
Connection details remain in the private site configuration. The command does
not execute queries or create CDA instances. Use `decor2hl7-runtime
check-deployment --deployment /data/deployment-2026.1.2`, and the same
`--deployment` option for other runtime commands. Alternatively compile to
`deployment/` in the workspace for the default location. Keep generated
products private and recompile to a new directory when mappings, SQL or policy
change. Connection settings remain editable without recompilation.

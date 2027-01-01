# Configure a site's input

Connect your source export to the reviewed dataset model.

## Workspace for site configuration

Start with the `portable/` directory published in guide 1 (two files:
`input-definition.json`, `template.json`). Put it at the root of your site
workspace or pass `--portable PATH` to each site command. Neither
`decor2hl7.json` nor the original mapping/lock or specification is needed.
The default authored configuration is
`site/<release>/<transaction>/site.json`, with any SQL paths relative to that
file. To select a different file use `--site-config PATH`. Read field paths,
domains and required site values from `portable/input-definition.json`; the
site does not read or modify the template.

Supply your own source names, filenames or SQL paths, column mappings, aliases,
case and occurrence keys. The site supplies required construction values in one
`values` object; Stage 1 specifies how those values are activated. Keep site
configuration and SQL access-controlled. Database credentials, receiver URLs
and spool destinations belong to the separate runtime-only `connections.json`.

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
decor2hl7-site check-site
decor2hl7-runtime extract-source --output ../input/baseline-1 --since 2026-06-01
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
authored input. In `site/2026.1.2/notaufnahmeregister--60/site.json`, set
`input.adapter` to `csv`, remove `input.extraction`, and change each source
path from its SQL query to its corresponding authored CSV filename. Remove
the database connection from the runtime connections file for CSV operation. Then adapt two column mappings and a diagnosis key, keeping all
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

The site author supplies mappings and joins. No proposal is generated from source headers or values.

## 2. Review the site files in order

The one authored file controls all input relationships and normalization.
Merge the following into the existing `site/2026.1.2/notaufnahmeregister--60/site.json`
while retaining the other sources and mapped fields:

```json
{
  "input": {
    "adapter": "csv",
    "record_key": "case_id",
    "case_source": "cases",
    "delimiter": ",",
    "sources": {
      "cases": {"path": "cases.csv", "cardinality": "1:1"},
      "diagnoses": {
        "path": "diagnoses.csv",
        "cardinality": "1:n",
        "occurrences": {"abschlussdiagnosen.abschlussdiagnose": "diagnosis_id"}
      }
    },
    "fields": {
      "patient.anschrift.postleitzahl": {"source": "cases", "column": "postcode"},
      "abschlussdiagnosen.abschlussdiagnose.freitext_abschlussdiagnose": {
        "source": "diagnoses", "column": "diagnosis_text"
      }
    }
  }
}
```

The case identifier connects files. The explicit diagnosis key identifies
each occurrence within its case. When order matters, use `order_by` columns.
For a coded field, put the site's reviewed code aliases in the relevant field's
`aliases` object. Omit unmapped fields rather than guessing.

Replace fictional identifiers, timezone and organization as needed. Fill all
declared site values in `site.values`, consulting the Stage 1 mapping reports.
For spool delivery, declare `"transport": {"adapter": "spool"}` in the
site configuration and `"transport": {"directory": "spool"}` in
`ROOT/connections.json`. Relative spool paths resolve from the operational root.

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

In the same authored site file, change the adapter and source paths, and
add the extraction policy. The field mappings and occurrence keys are unchanged:

```json
{
  "input": {
    "adapter": "sqlite",
    "extraction": {"written_at_column": "written_at", "window_days": 90},
    "sources": {
      "cases": {"path": "sql/cases.sql", "cardinality": "1:1"},
      "diagnoses": {
        "path": "sql/diagnoses.sql", "cardinality": "1:n",
        "occurrences": {"abschlussdiagnosen.abschlussdiagnose": "diagnosis_id"}
      }
    }
  }
}
```

Provide the connection separately in `ROOT/connections.json`:

```json
{"source": {"database": "/data/source/clinical.sqlite"}}
```

The database must exist; relative database paths resolve beside the connections
file. SQLite reads all queries in one read transaction.

For ODBC, install the optional [ODBC dependency and driver](../../README.md#requirements)
and adapt SQL to that database's dialect. Set `input.adapter` to `odbc` and
choose one way to supply the connection settings:

- Set `source.dsn_env` to the name of the environment variable supplying the
  ODBC DSN or connection string.
- For a direct SQL Server connection, set `source.server`, `source.database`,
  `source.username`, and `source.password` in the local `connections.json`. The
  server can include a TCP port, for example `tcp:sql.example.org,1433`. Set
  `source.driver` to the exact installed driver name if it differs from the
  default `ODBC Driver 18 for SQL Server`. This option needs only the ODBC
  driver on Windows.
- To use a registered ODBC data source with a local SQL Server login, set
  `source.dsn`, `source.username`, and `source.password`.

When switching modes, remove the old connection settings and keep the query
and extraction settings. A password in `connections.json` is plaintext. Keep the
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

Check site configuration statically, then compile it into a new deployment. Runtime checks actual input and reports source filename, column, dataset path and offending value.

```bash
decor2hl7-site check-site
decor2hl7-site compile-deployment --output /data/csv-test-deployment
decor2hl7-runtime check-input --deployment /data/csv-test-deployment --input /data/decor2hl7-test-input
```

For a database source, the runtime preflight verifies queries and connectivity. Extract
into a **new** directory, then check that exact snapshot for local input and
conversion problems. Formal normalized dataset validation is a separate
specification-side test:

```bash
decor2hl7-site compile-deployment --output /data/acceptance-deployment
decor2hl7-runtime check-deployment --deployment /data/acceptance-deployment
decor2hl7-runtime extract-source --deployment /data/acceptance-deployment --output /data/snapshots/acceptance-1
decor2hl7-runtime check-input --deployment /data/acceptance-deployment --input /data/snapshots/acceptance-1
```

Expect one `<source>.csv` per SQL source and `.decor2hl7-snapshot.json` in the extracted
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
Connection details remain in runtime-only `connections.json`. The command does
not execute queries or create CDA instances. Use `decor2hl7-runtime
check-deployment --deployment /data/deployment-2026.1.2`, and the same
`--deployment` option for other runtime commands. Alternatively compile to
`deployment/` in the workspace for the default location. Keep generated
products private and recompile to a new directory when mappings, SQL or policy
change. Connection settings remain editable without recompilation.

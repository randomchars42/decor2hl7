# Configure a site's input

Connect your source export to the reviewed dataset model.

## Site configuration files

No workspace or initialization is needed. Stage 2 reads the
`input-definition.json` published by Stage 1 and one authored `site.json`; SQL
paths resolve beside that file. Stage 2 does not load the CDA template or
original specification. Provide `--input-definition PATH --site-config PATH`
or supply those paths through `--config PATH` (see the [README](../../README.md#optional-path-configuration)).
The checker does not write or package any files.

Author a small `site.json` yourself: no empty mapping slots or source guesses
are generated. For a human-readable field catalogue, ask the specification
maintainer to publish the optional report:

```bash
decor2hl7-spec --output-language de compile-template --output compiled --catalogue
```

Open `compiled/input-definition.md`. It lists the exact paths to use in
`input.fields`, group cardinalities, datatypes, constraints, terminology
domains, explicitly required site values and identifier roots. No site mapping
is proposed. The report is optional and is never read by Stage 2 or Stage 3.

The underlying compiled `input-definition.json` remains authoritative:

- Under `dataset`, follow the named groups and leaf names joined by dots
  (for example `patient.anschrift.postleitzahl`). Each leaf shows its label,
  datatype and `occurs: [minimum, maximum]`; a null maximum means unbounded.
  A field may be required only within an active parent group. The optional
  `required_value` flag refines the minimum. The field's `domain` references
  the accepted choices under `domains`.
- Supply a locator in `input.fields` only for fields actually mapped by your
  site. Omit unused mappings rather than entering empty strings or null slots.
  Consult Stage 1's reviewed mapping guides to see which fields feed the CDA.
  Clinical completeness is checked with representative normalized records,
  not inferred from the presence of a locator.
- Fill every declared `site_values` entry in `site.json:values` and provide
  the `identifier_roots` required by the definition. The mapping check also
  lists site requirements; `check-site` reports missing values or roots.

Supply your own source names, filenames or SQL paths, column mappings, optional
aliases, case and occurrence keys. The site supplies required construction values in one
`values` object; Stage 1 specifies how those values are activated. Keep site
configuration and SQL access-controlled. Database credentials, receiver URLs
and spool destinations belong to the separate runtime-only `connections.json`.

In Windows Notepad, use **UTF-8 with BOM** when saving local JSON configuration
or extraction SQL. The marker lets Notepad recognize UTF-8 when it reopens the
file. Generated editable configuration and rehearsal SQL already include it;
`decor2hl7` also reads UTF-8 files saved without the marker.

## Populate the practice workspace

Use the reviewed `/data/decor2hl7-test` setup from
[guide 1's setup](specification-and-mapping.md#set-up-the-practice-workspace).
If starting here, substitute your prepared specification workspace. Its selected
models, reviewed mapping, lock, and fetched specification must agree.

Create a separate environment with a matching packaged scenario, then check its
generated SQLite source:

```bash
decor2hl7-test --root /data/decor2hl7-test setup-integration-test \
  --output /data/decor2hl7-site-test
cd /data/decor2hl7-site-test
decor2hl7-site check-site --config config.json
decor2hl7-runtime extract-source --config config.json --output input/baseline-1 --since 2026-06-01
decor2hl7-runtime check-input --config config.json --input input/baseline-1
cp -a fixture/input /data/decor2hl7-test-input
```

Use new environment, snapshot, and CSV-copy directories; the environment must be
outside the source workspace. Expect a complete CSV set in `input/baseline-1/`,
including cases, diagnoses, medications, and vital signs. Compare row counts and
the fixed write timestamp in `.decor2hl7-snapshot.json` with
`integration-test.json`.

The generated site files contain fictional identifiers, local aliases, required
CDA values, SQL, and local spool transport. They describe the scenario; test
your actual site configuration separately using the [site test setup](testing.md#2-test-the-site-input).
The synthetic setup includes the reviewed specification for independent
validation and produces the portable files. Keep the source workspace for
the full mapping-review reports.

For the CSV exercise below, the last command makes an editable copy of the
authored input. In `site/site.json`, set
`input.adapter` to `csv`, remove `input.extraction`, and change each source
path from its SQL query to its corresponding authored CSV filename. Remove
the database connection from the runtime connections file for CSV operation. Set the config input path to the copied CSV directory. Then adapt three column mappings and a diagnosis key, keeping all
other supplied data and configuration.

Examples use release `2026.1.2`, transaction `notaufnahmeregister--60`, and
commands run from the practice directory. JSON examples are excerpts to merge into
the named generated files; retain the rest of their configuration.

## 1. Prepare a small source snapshot

In `/data/decor2hl7-test-input/`, rename only these CSV headers to simulate a
local export:

| File | Existing header | New header |
|---|---|---|
| `cases.csv` | `patient.anschrift.postleitzahl` | `postcode` |
| `cases.csv` | `ersteinschatzung.parameter_der_ersteinschatzung.verwendetes_ersteinschatzungssystem` | `triage_system` |
| `diagnoses.csv` | `occurrence_1` | `diagnosis_id` |
| `diagnoses.csv` | `abschlussdiagnosen.abschlussdiagnose.freitext_abschlussdiagnose` | `diagnosis_text` |

Keep every other column and row. The relevant part of the input layout is:

```text
/data/decor2hl7-test-input/
├── cases.csv
└── diagnoses.csv
```

These illustrative fictional excerpts show only the renamed columns; the rows
in your authored scenario may differ. `cases.csv` has one row per case:

```csv
case_id,postcode,triage_system
SCENARIO-01,10111,MTS
SCENARIO-02,10112,ESI
```

`diagnoses.csv` has one row per diagnosis, with the same case key and a stable
diagnosis identifier:

```csv
case_id,diagnosis_id,diagnosis_text
SCENARIO-01,diagnosis-1,"Kreislaufstillstand, erfolgreich reanimiert"
SCENARIO-01,diagnosis-2,Vorhofflimmern
SCENARIO-02,diagnosis-1,Akute schwere Asthmaexazerbation
```

All files in a snapshot describe the same cases and related rows. For your own
site, replace this fictional export with representative source files and retain
the selected dataset's required values.

The site author supplies mappings and joins. No proposal is generated from source headers or values.

## 2. Review the site files in order

The one authored file controls all input relationships and normalization.
Merge the following into the existing `site/site.json`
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
      "ersteinschatzung.parameter_der_ersteinschatzung.verwendetes_ersteinschatzungssystem": {
        "source": "cases", "column": "triage_system",
        "aliases": {
          "MTS": "Manchester Triage System (assessment scale)",
          "ESI": "Emergency Severity Index (assessment scale)"
        }
      },
      "abschlussdiagnosen.abschlussdiagnose.freitext_abschlussdiagnose": {
        "source": "diagnoses", "column": "diagnosis_text"
      }
    }
  }
}
```

The case identifier connects files. The explicit diagnosis key identifies
each occurrence within its case. When order matters, use `order_by` columns.
For a coded field, `aliases` optionally translates a local input value (such
as MTS) into an admitted dataset choice. It is not a dataset-to-CDA mapping
and cannot invent a new member of a bound domain. Omit `aliases` when the source
already supplies an admitted value, for example when user-authored SQL has
already converted it. Omit unmapped fields rather than guessing.

Replace fictional identifiers, timezone and organization as needed. Fill all
declared site values in `site.values`, consulting the Stage 1 mapping reports.
For spool delivery, declare `"transport": {"adapter": "spool"}` in the
site configuration and `"transport": {"directory": "spool"}` in
`connections.json`. Relative spool paths resolve beside that file.

## 3. Add database extraction when needed

The initial extraction exercised the generated SQLite queries. To repeat that
baseline after the CSV exercise, create a fresh
[SQLite rehearsal](testing.md#build-a-runnable-sqlite-baseline). Its original
column names differ from the renamed CSVs. The SQL excerpts below illustrate
adapting queries to your own source schema.

For ODBC or SQLite, keep the same CSV mappings and input relationships. Create
one query per input source beside the site configuration:

```text
site/sql/
├── cases.sql
└── diagnoses.sql
```

For example, adapt these queries to your schema. Each accepts one lower-bound
date parameter, and its column names match the snapshot above.

`sql/cases.sql`:

```sql
SELECT case_id, postcode, triage_system, written_at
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

Provide the connection separately in `connections.json` (Stage 3 only):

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

The static site check needs only the definition and authored site file. For
example, from the directory above `compiled/` (compiled output) and `site/`:

```bash
decor2hl7-site check-site --input-definition compiled/input-definition.json --site-config site/site.json
```

Or create this optional `config.json` beside those directories:

```json
{
  "template_dir": "compiled",
  "site_config": "site/site.json",
  "input": "fixture/input"
}
```

The value of `template_dir` is a directory path, relative to the config file, not a
fixed name. It points to the exact Stage 1 output; Stage 2 derives
`input-definition.json` from it without loading the template. The `input` path
is used only by Stage 3; Stage 2 does not open CSV data. An explicit flag
overrides the corresponding path in the config.

Use a separate test configuration and representative input; see the
[site test setup](testing.md#2-test-the-site-input). In the practice directory
with its generated path config:

```bash
decor2hl7-site check-site --config config.json
decor2hl7-runtime check-input --config config.json --input /data/decor2hl7-test-input
```

For database sources, check query files and connectivity, then extract to a
new snapshot directory and check that snapshot:

```bash
decor2hl7-runtime check-runtime --config config.json
decor2hl7-runtime extract-source --config config.json --output /data/snapshots/acceptance-1
decor2hl7-runtime check-input --config config.json --input /data/snapshots/acceptance-1
```

Inspect the snapshot manifest's row counts, window and maximum case write
timestamp. Standalone extraction does not advance document lineage. Formal
normalized dataset validation is a separate specification-side check.

Hand over the approved site file and SQL, the exact Stage 1 compiled artifacts,
and private connection settings separately. Version the reviewed files and do
not edit them during runtime execution. No deployment compilation is needed.
Continue with [Operate document generation](runtime-operation.md).

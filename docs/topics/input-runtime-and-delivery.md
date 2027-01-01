# Site input, runtime, testing, and delivery

For the canonical handoff contract and the common, explicitly authored CSV/SQL
mapping interface, see [Canonical stage handoffs](handoff-contracts.md). The
following describes the currently operational pipeline; the site and record
shape cutovers are separate from the canonical execution-template cutover.

Site input configuration, portable target mapping, and runtime operation have
different owners. Runtime consumes a checked compiled deployment and local connection settings;
it never accesses ART-DECOR XML or services.

Related decisions: DEC-002, DEC-005, DEC-006, DEC-007, DEC-034, DEC-035,
DEC-041, and DEC-044.

## Site-owned input

The producer owns the external input directory. One command invocation treats
it as one coherent snapshot. `site.json` defines logical sources, relative
filenames, joins, cardinality, occurrence keys, timezone, local identifiers,
and deployment policy. `csv-mapping.json` maps columns into the target-neutral
model; `codes-mapping.json` normalizes local representations.

Local JSON configuration and extraction SQL accept UTF-8 with an optional
byte order mark (BOM). `init` writes a UTF-8 BOM in the workspace settings. The query hashes are
computed from the decoded SQL, so adding a BOM keeps the source baseline.

Source mappings, local aliases, joins and occurrence identities are supplied by the site. No stage proposes them. `build`, `check-cda-mapping`, and `check-site` never read site CSV input.

CSV mappings may specify parsing and small input transforms. Local code or unit
aliases are input policy and cannot extend a bound formal dataset terminology.
This also applies when an input transform returns a code/system object: it must
identify one exact admitted source member. Canonical labels and display names
come from that member, not from the transform.

Both concise `SOURCE:COLUMN` locators and locator objects are current syntax.
Only explicit `null` means unmapped; malformed entries, empty mapping lists,
unknown executable keys and invalid transforms fail configuration admission.
CSV headers must be non-empty and unique, and every row must have exactly the
header width. Integer parsing preserves exact values and rejects fractions;
all numeric input must be finite. An invalid scalar quarantines its record.
Runtime and authored integration scenarios share the same strict CSV parser. The parser and value primitives are shared
under `lib/`; ingesting rows and applying local source transforms is runtime
code. Stage 2 validates the authored configuration in `site/validation.py`
without importing runtime. CDA construction-only checks in `lib/site_values.py`
are shared by Stage 2 and the runtime construction diagnostic.

A scalar field read from multiple rows requires exactly one explicitly marked
primary row. Source order alone never selects a scalar clinical fact. Repeated
group minima and maxima are checked independently within every parent occurrence;
required children of inactive optional groups remain inactive.

### Compile a deployment

Stage 1 first publishes the execution files from the reviewed mapping:
```bash
decor2hl7-spec compile-template --output portable
```
Share this entire directory with the site administrator. It contains
`input-definition.json` (selected identity, input fields/occurrences, value domains,
declared site values and identifier roots) and `template.json`
(ordered XML particle tree, slots, expressions, assignments and narratives). The full dataset and
CDA models, provenance, source artifacts and formal validation rules stay in
Stage 1. The portable products retain reviewed mapping targets, construction
defaults, declared site placeholders and executable system, datatype and
narrative dependencies only. Unreachable optional particle expansions are
removed without changing the source indices of surviving particles. Stage 2
reads only constraints for site configuration; the template
is passed through unchanged. The site needs neither the reviewed mapping and
lock nor the original specification workspace. All site commands accept
`--portable PATH`; the default is `ROOT/portable`.

After reviewing the site inputs, compile a new site-owned deployment:

```bash
decor2hl7-site compile-deployment --output /data/deployment-2026.1.2
```

The combined entry point exposes the same command. It accepts `--portable`
and `--site-config` overrides. Stage 1 checks the selected mapping lock and
portable model/mapping. Stage 2 checks site-owned input/configuration and
required placeholder values without compiling the CDA. Local CDA values or
fallbacks for undeclared targets (or the wrong declared channel) are rejected. This
is a static operation: it does not connect to a database, execute SQL, inspect
a patient snapshot, send documents or touch state. Query files for an active
ODBC or SQLite adapter must exist and be valid UTF-8 (with or without BOM).

The new directory is published atomically and must not already exist. To
change the reviewed policy, edit the original setup files and compile to a
new directory, rather than editing the generated products:

```text
DEPLOYMENT/
├── input-definition.json     identity, dataset, domains and declared site requirements
├── template.json        prepared element, binding and narrative plans
├── csv-mapping.json     query/CSV columns to dataset paths
├── codes-mapping.json   source values to dataset values
├── site.json            frozen input, CDA and operation policy, without connection settings
└── sql/                 configured active SQL files, copied byte-for-byte
```

The original SQL file paths are resolved using the same transaction-site
directory or explicit override as extraction. Files keep their exact bytes;
only their paths in the compiled site policy are rewritten to numbered
relative filenames. The source-to-query association is unchanged. For CSV-only
input no SQL is copied. Query content is not generated, rewritten or validated
against a database at compile time.

The JSON template stores one ordered particle tree, with logical slots,
expressions and construction assignments linked by reference.
Physical particle order and the diagnostic assertion-context markers of
retained particles survive projection so Stage 1 can validate diagnostic output against its full models;
the assertions themselves are not deployed. The two portable files are copied
unchanged. There is no deployment manifest, inventory or checksum verification.
The runtime-owned reader loads the required named products and reconstructs the existing plan
types without compiling the mapping or physical/narrative rules again. Target
locations and subtree membership are simple indexes derived from the retained
canonical tree at load time, not duplicated in the JSON.
Distribute only trusted compiled deployments and keep the files together.
The Stage 3 code has no specification or site workflow dependency. The site
compiler uses only the input definition, not the runtime plan reader or
renderer. Stage-specific CLIs can operate with only their own stage package
and required shared modules; verification across stages invokes the other
CLIs explicitly.

Private connection fields (ODBC DSN/server/driver/database/login and
environment-variable selector, SQLite database filename, HTTP URL/headers,
and spool destination) remain in the local original site configuration; no
credential file, connection-setting digest or source database is generated.
The artifact still contains local identifiers, site data mappings and SQL, so
keep it access-controlled and do not embed credentials in those fields or SQL.
Conformance packages, XSLT and validator manifests remain in the specification
workspace. They are never copied into the runtime deployment.

Runtime consumes this contract directly. Put it at `ROOT/deployment` or pass
`--deployment PATH` to each runtime command. The identity in `input-definition.json`
determines the release and transaction independently of workspace selection. Runtime
`--site-config PATH` reads only local database connection and receiver
destination settings; without an override it reads `site/<release>/site.json`
if present. A standalone connection JSON can contain only `source` and
`transport` objects. For SQLite, relative database paths are resolved beside
that JSON; relative spool paths are anchored at the operational root. Source
and transport adapters and all other policy are compiled. Changing policy,
SQL or mappings requires compiling a new deployment; changing connection
settings does not. Document fingerprints use the actual loaded execution
constraints and template; there is no migration of prior fingerprints.

### Optional database source stage

An ODBC or SQLite deployment configures `site.json:source` and one reviewed SQL
file per declared `input.sources` entry. Every query receives exactly one positional
lower-bound date. The case source must return its configured join column and
`source.written_at_column`; each other query must return its global or
source-specific join column plus configured occurrence/primary columns. An ODBC
connection can use the DSN or connection string from the environment variable
named by `source.dsn_env`. For a SQL Server login, set `source.username` and
`source.password` in the deployed `site.json` and specify either `source.dsn`
or the pair `source.server` and `source.database`. A direct connection uses
`source.driver` or defaults to `ODBC Driver 18 for SQL Server`. Only one
connection mode may be configured. The local login password is excluded from
fingerprints and generated artifacts, and driver errors from that login are
reported without raw connection diagnostics.

`extract-source` executes all queries through one connection and publishes one
new directory by a same-filesystem rename. The target must not already exist.
It contains the configured CSV filenames plus
`.decor2hl7-snapshot.json`, which records the window, row counts, maximum case
write timestamp, query hashes, and relevant configuration hash. Database
scalars receive only stable serialization; opaque ODBC binary values such as
`VARBINARY` hashes are written as lowercase hexadecimal text. Null, datetime,
terminology, unit, and clinical normalization remain owned by `data.ingest`.

Native SQLite uses `source.adapter: sqlite` and a non-empty `source.database`
filename. Absolute filenames are accepted; relative filenames resolve beside
the actual `site.json`, including the default release-wide site file and
`--site-config` overrides. SQL paths still resolve against the transaction
bundle. SQLite never imports `pyodbc` and needs no ODBC driver. ODBC installation
uses the optional `odbc` package extra.

The SQLite file must already exist and contain a valid database. The adapter
opens it with URI `mode=ro`, enables query-only mode, and establishes one read
transaction for the complete extraction. Site SQL is restricted to reads and
computations, including CTEs; it cannot attach databases, change pragmas, or end
that transaction. Closing the connection releases the snapshot. A concurrent
writer cannot cause case and child queries to observe different revisions.
The adapter does not open SQLite's `immutable` mode because the source may be
updated between runs.

SQLite receives the lower-bound parameter as explicit `YYYY-MM-DD` text,
without Python's implicit date adapters. SQLite queries must return timestamps
as ISO text in a consistent timezone/format so date-window and maximum-write
comparisons remain meaningful. Numeric or engine-specific dates need explicit
site-owned SQL conversion. Scalar serialization and all subsequent clinical
normalization remain shared with ODBC and external CSV input. The snapshot
manifest records the selected adapter.

Rows are deterministically ordered by join key, optional site-owned
`order_by`, configured occurrence keys, and remaining columns. `order_by`
records clinically meaningful row order such as diagnosis rank; remaining
columns are only deterministic tie-breakers. Native integers, finite decimals,
and floats compare numerically; text remains text even when it looks numeric.
For mixed columns, finite numbers precede non-finite numbers, then text and
other serialized scalars; nulls sort last. Serialization remains unchanged.
Duplicate `1:1` keys, missing
required columns, orphan child keys, absent query files, and query failures
abort the complete snapshot. No partially populated final directory becomes
visible.

The extraction window is a change-detection rescan, not a declaration that
older cases ceased to exist. Runtime therefore never uses absence from a
bounded database snapshot—or from a `--limit` development run—to delete another
record's pending artifact.

## Occurrences and validation

One source occurrence remains one normalized occurrence. A missing value never
shifts a sibling occurrence. A one-file, one-level repeated source may retain
its declared source order; independent nested repetitions require explicit
occurrence keys at every independent level. Positional zipping is unsupported.

Validation is layered:

1. acquisition and cache integrity;
2. compiled dataset and target integrity;
3. portable mapping validity;
4. site/input configuration validity;
5. normalized record validity;
6. executable target construction;
7. independent CDA assertions, compound datatype/co-occurrence checks, XSD and Schematron.

Configuration validation coordinates separate checks for mapping shapes and
identity, field assignments, construction requirements, input aliases and site
values. Record validation separately traverses occurrences, checks group
cardinality and checks scalar constraints. Diagnostic order and severity are
part of the existing contract.

Mapping review can therefore run without site input, while actual
transformation requires the selected site bundle and its declared construction
values. Site checks cover local configuration, relationships, and normalization
problems. Formal dataset and CDA record validation run only in the specification
workflow. Runtime retains normalization, value conversion and placeholder
construction checks; a successful runtime result does not imply full
specification conformance.

## Runtime

`check-deployment` loads the required execution products and restores the prepared plans.
It checks a configured ODBC or SQLite source by checking the query files and
opening a connection. Run it as `decor2hl7 check-deployment` or
`decor2hl7-runtime check-deployment` in deployed workspaces. Stage 1 `check-cda-mapping` checks the release cache and compiled-to-source parity. Stage 2 `check-site` checks static site configuration. Runtime `check-input` checks only input normalization, without needing the execution template or opening source connections.

Loading the deployment checks the stable shapes of its constraints, mappings,
site policy and restored plans. The returned bundle has named products; malformed
nested executable data fails before ingestion. These structural checks do not
replace terminology, occurrence or construction validation. Each command admits
one bundle and reuses it for recovery, transformation and delivery; runtime
functions receive explicit options rather than parser argument objects.

State-changing commands take an exclusive, nonblocking workspace lock. POSIX
uses a file lock and Windows locks a byte in the same `.runtime.lock` file.
Both reject an overlapping run and release the lock when the command exits.

Before portable compilation in Stage 1, the mapping lock must match release and
transaction identity and exact compiled model and CDA digests. Runtime does not
verify artifact checksums. A digest of the actual loaded constraints and template
contributes to the document fingerprint for change detection only. Sending commands also
validate their complete transport contract before extraction or rendering.


Before ingestion, a transforming command restores the admitted binding,
physical tree and narrative plans from the compiled template. These contain no patient
values: static targets, occurrence alignment, structural source rules, reviewed
target defaults, missing-value policy, physical navigation/construction metadata
and narrative relationships are resolved once. The existing renderer uses those
plans to select and render actual occurrences and record-specific narrative
contributions and references.
Configuration errors remain systemic; patient-specific
assignment and rendering failures remain isolated to the record. The specification compilation command persists these plans. There is no state migration.
Source-stream identity continues to use connection identity and SQL content;
the snapshot configuration digest reflects the actual compiled SQL paths.

The runtime sequence is:

```text
optional database extraction -> immutable external input snapshot
  -> ingest and join
  -> normalize and check conversion
  -> classify the record and execute prepared occurrence-aware assignments
  -> render CDA from the prepared physical tree and narrative rules
  -> optionally publish/send
  -> atomically commit delivery and lineage state
```

Mapped values, target defaults, site values, and `fallback_if_active` values are
resolved through the same compiled target and terminology constraints. Naive
datetimes use the configured site timezone.

The transformation fingerprint includes normalized values and occurrence
structure, the compiled execution constraints and template, relevant site policy, and renderer
identity. It excludes physical input paths and CSV line numbers. State keys are
scoped by transaction OID and raw record identity, allowing corrections while
preventing unchanged duplicate output.

`state/state.sqlite` is the sole production state authority. It contains the
current stream revision, append-only version history, exact current and prior
CDA identities, delivery status, and a run ledger. Only the current SQLite
schema is supported; legacy JSON state and older schemas require an explicit
external conversion rather than an automatic migration. A workspace lock prevents overlapping transforming or delivering commands.

`status` reports `delivered_documents` and `pending_documents`. The delivery count
includes durable spool publication. Both status and explicit resend consult
append-only committed history, so archived delivered revisions never become
pending or get resent merely because a later correction changed the fingerprint.
Status uses the same checked current sidecar contract as reuse and delivery;
it does not reconstruct missing keys. The redundant `sent_documents` status
alias is absent.

State advances only after the selected transport reports a successful
handover. A crash before that point leaves the record pending; retry therefore
reuses the same version and the exact pending XML and sidecar bytes. Pending
artifacts record their preparation time and XML checksum; reuse and delivery
reject incomplete identities, state keys, replacement lineage, timestamps or
checksums. Missing checksums and file modification times are never substitutes
for current sidecar metadata. Delivered XML and sidecars remain available for
every history entry, including superseded versions; cleanup removes only
uncommitted pending artifacts.

Before pruning or replacing output, a transforming command recovers any exact
local spool publication whose delivery-state commit was interrupted. It records
only a handover that is already visible, so changed source data can then produce
the next version with the correct predecessor. The summary's `recovered` count
reports those commits separately from newly emitted or sent documents. A dry
run never performs recovery or commits document state. Unpublished stale output
still follows ordinary invalidation rules.

A changed record increments `versionNumber`, keeps the
same `setId` root and extension, creates a new document `id`, and renders a CDA
`relatedDocument typeCode="RPLC"` that names the exact previously committed
`id`, `setId`, and version. This production role is available only when the
compiled document admits the root `relatedDocument` slot.

For diagnostic runs, `transform --report PATH` writes a new JSON file outside
the compiled deployment. It contains the run summary and per-record status,
normalized records and field-presence names, conversion diagnostics, actual
binding target names for newly rendered documents (before system/fallback/narrative
additions), emitted document paths, rendering warnings or errors, actual CDA
assignments/defaults and the XML preorder indices and compiled node locations
of assertion contexts. `decor2hl7-spec validate-dataset REPORT` validates the
normalized records; `decor2hl7-spec validate-transformation REPORT` also
checks the actual emitted CDA's compound datatype requirements, co-occurrence
and assertions. Use a fresh operational root for the latter, because reused
or unchanged XML does not carry new assignment evidence. Reused/unchanged
documents are identified without recomputing assignments. This optional evidence
does not change fingerprints, pending sidecars or delivery state. It contains
clinical values and record keys; keep it private and use synthetic cases for tests.

Normalization and rendering failures are isolated under
`state/quarantine/<run-id>/` and do not stop later records. Systemic
configuration, extraction, and state errors abort the run. The site-owned
`operation.failure_threshold` controls whether the final process result accepts
a bounded number of quarantined or delivery-failed records. Every runtime run
is recorded with its status and summary.

`run-source` joins extraction and the ordinary runtime without creating a
second normalization or rendering implementation. `--dry-run` still creates a
replayable source snapshot but emits, delivers, and commits no document.
`source.require_snapshot_advance` may guard scheduled replicated sources by
requiring the case query's maximum write timestamp to exceed the last completed
run for that source stream. The stream covers the transaction OID and effective
date, adapter, resolved SQLite filename or configured ODBC connection identity,
input relationships, write-timestamp column, and SQL content hashes. For a SQL
Server login from `site.json`, the username and either the DSN or the server
and database contribute to the source digest. Changing the password or rescan
window keeps the baseline. Changing the destination, queries, or transaction
starts an independent baseline. Only run entries carrying that exact stream
identity can establish its baseline.

Sites where quiet days do not advance that timestamp must disable
this guard or provide a replication watermark with the stated property.

## Mapping scenarios

Authored scenarios contain normalized `records.json` and `scenario.json` pinned to the exact release and transaction. Expected presence/absence, template coverage and test-site construction values are explicit. Integration scenarios additionally contain CSVs and explicit source relationships and aliases. Generated CDA is never its own oracle.

Scenario admission checks exact identity and declared expectations before replacing existing fixtures.

`setup-test --scenario` creates an isolated normalized record fixture. `test-cda-mapping` invokes `compile-template` through the specification CLI, `construct` through the runtime CLI in a new temporary directory, then `validate-transformation` through the specification CLI. The verifier checks
formal dataset and compiled CDA outcomes as well as actual
normalized field presence, assigned target names, conversion/render outcomes
and emitted XML against the scenario. It copies XML and writes the existing
fixture results; it deletes the temporary diagnostic directory and never sends or creates operational state. This uses the same prepared renderer, independently of source normalization. A compile or runtime failure fails the mapping test. The deterministic synthetic generator
remains available for broad smoke coverage, but it cannot prove mutually
exclusive clinical branches.

Fixture coverage treats both structured field selections and checked
narrative-only sources as mapped. This ensures reviewed wording-only fields are
exercised without pretending they produced structured target assignments.

### Independent integration tests

`setup-integration-test --output DIRECTORY` consumes one selected, reviewed
workspace and an authored scenario. A packaged scenario is selected by exact
release key, transaction key, and scenario name; its manifest additionally checks
transaction OID and effective date. An explicit scenario directory uses the same
admission rules. Unknown versions do not fall back to another scenario or to
generated clinical values. `setup-test --scenario` accepts those packaged names
as well as directories.

The setup command copies the release's fetched specification and selected
compiled models, validator assets, reviewed mapping and lock. It retains exact
identities and validates the source manifests, closure and mapping admission.
Its generated SQLite source and site bundle come only from the authored
scenario, not from the source workspace's site configuration. The output includes
an independent `workspace/`, producer-side `input/source.sqlite`, mapping fixture,
scenario snapshot, instructions and `integration-test.json` with initial file
checksums and semantic model/mapping hashes. No source runtime state, pending
documents or delivery history is copied. Existing destinations and overlapping
source/output directories are rejected; admission and copying occur in a
temporary sibling before publication.

The shared packaged SQLite builder stores the scenario's raw strings as TEXT
and generates queries from its explicit case joins. It does not infer clinical
semantics. A fixed, timezone-qualified write timestamp, explicit extraction lower
bound and disabled snapshot-advance guard permit synthetic replay and correction
exercises. Generated site paths are relative to the new setup, and local spool
delivery is the default. `--receiver-url` only configures explicit HTTP delivery;
setup itself extracts, transforms and sends nothing.

Runtime, conformance and receiver operations remain ordinary separate commands.
They report their actual outcomes; creating a setup does not claim that its
profile, receiver acceptance, import/storage or replacement protocol passed.
Clinical expectations remain in the versioned scenario, while replay and
correction mechanics use the common runtime. See the
[runtime and delivery tests](../user/testing.md#3-test-runtime-and-delivery).

## Transport

Site configuration selects one built-in adapter by exact name. Each adapter has
a closed option schema and is validated before document or network I/O.
Configuration cannot import arbitrary code.

The `http-post` adapter sends one CDA document by HTTP(S) POST and accepts only
URL, positive timeout, and single-line scalar headers. Its remote
acknowledgement and crash-window semantics remain protocol-specific.

The `spool` adapter is the local handover boundary for file-based integration.
It atomically renames a complete directory containing the XML and its sidecar
into `directory/YYYY-MM/<document-stem>/`. Repeating an identical publication
is successful; an existing destination with different bytes is never removed
or overwritten. SQLite records the document as `published` only after that
directory is visible. Consumption and acknowledgement beyond the spool remain
the downstream system's responsibility.

The month comes from the persisted preparation time, so a retry after a month
boundary still addresses the same publication. A missing or invalid timestamp
is an error. Preserve pending artifacts and their
metadata until handover and state recovery have completed.

Authentication, batch envelopes, remote acknowledgement parsing, and receiver
idempotency are not generic configuration knobs; they require a concrete
protocol adapter and matching durable state contract.

Those unresolved receiver concerns are tracked in
[`../open-boundaries.md`](../open-boundaries.md).

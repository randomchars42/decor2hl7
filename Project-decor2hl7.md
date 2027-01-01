# Project decor2hl7

## Goal

`decor2hl7` transforms flat clinical source data into an HL7 representation
using specification information obtained from ART-DECOR. CDA is the first
target. Acquisition, dataset compilation, input normalization, validation,
occurrence handling, and state management remain target-neutral so another
target such as FHIR can reuse them.

```text
source data
    -> target-neutral dataset model
        -> CDA model + reviewed CDA mapping -> CDA document
        -> future target model + mapping    -> future output
```

ART-DECOR is a setup-time concern. Runtime consumes the compiled
execution files, authored site files and local connection settings; it does not access ART-DECOR XML or services.

The implementation is procedural, typed and unit-testable. The three stage
entry points share parsing conventions, not command registries. An independent
test utility prepares synthetic cross-stage rehearsals. Clinical and structural semantics are explicit rules, never silent
inference from names, positions, or coincidental source content.

## Canonical knowledge

The `randomchars42/decor2hl7` repository on `main` is authoritative for code,
tests, and durable project documentation. Current rules are organised by topic
under [`docs/`](docs/index.md). Exact owner artifacts establish specification
facts; the reference workspace records one generated transaction state.

Conversations, generated outputs, commit chronology, and unmerged branches are
not decision stores. Stable `DEC-*` identifiers are indexed in
[`docs/decisions.md`](docs/decisions.md), while genuinely unresolved matters are
kept in [`docs/open-boundaries.md`](docs/open-boundaries.md).

## Workflows and ownership

The project has three distinct workflows. Their products remain separable so a
reviewed target mapping can be shared independently of a site's CSV export and
runtime operation.

### Specification and target mapping

The specification maintainer selects an exact release and transaction, fetches
the dependency closure, compiles the target-neutral dataset and target model,
reviews the generated mapping evidence, and publishes a portable mapping
bundle.

For CDA:

```text
select -> fetch -> build -> init-cda-mapping -> check-cda-mapping -> setup-test -> test-cda-mapping
```

The product is `mapping/<release>/<transaction>/cda-mapping.json` plus its
identity lock and generated review guides. It contains no site CSV layout.
`compile-template` publishes two site-independent execution files:
`input-definition.json` (identity, dataset hierarchy, domains and site requirements) and
`template.json` (canonical ordered particle tree, slots, expressions, assignments and narratives). The
full dataset/CDA models, source evidence and formal validation rules stay in
the specification workspace. Mapping tests run construction on normalized records, without source configuration or operational state.

### Site and input configuration

The local administrator connects a deployment's source export, read-only ODBC
replica, or native SQLite file to the target-neutral dataset model. This workflow
owns extraction SQL,
filenames, joins, CSV columns, parsing, local code and unit aliases, occurrence
keys, identifiers, timezone, and other deployment policy.

Its explicitly authored inputs are one `site.json` and optional SQL files
beside it. No CSV or SQL mapping proposals are generated. `check-site` accepts
explicit paths to the input definition and site file; it checks configuration
and SQL without opening a connection, reading source data, or writing files.
Stage 2 has no workspace or deployment compilation. The original reviewed
site files are versioned and handed to the operator without modification.

### Runtime and operation

Runtime consumes the two compiled execution files, the authored site file
and optional private `connections.json`. It can extract an immutable source
snapshot and then ingest, normalize, check conversion and construction, map,
render, deliver and commit SQLite lineage. The runtime does not access
ART-DECOR or compile mappings; each command accepts only its required files.
Stage 1 alone owns formal dataset and CDA assertions, co-occurrence, XSD and
Schematron validation. The specification CLI validates diagnostic output
independently. The stages do not import one another; cross-stage tests invoke
the stage CLIs. Share actual handoff data contracts and common data access,
not setup or execution code.

## Independent paths and storage

Only Stage 1 has a specification workspace:

```text
SPECIFICATION/
├── decor2hl7.json                 selection and reviewed model extensions
├── config/                        acquisition hints and reviewed overlays
├── spec/                          fetched release cache and closures
├── model/                         generated compiled models and evidence
├── mapping/                       reviewed target mapping
└── test/                          disposable mapping and formal validation reports
```

The two portable execution products are published together at an explicit
output path. The site-owned configuration and private connection settings can
live anywhere. Stage 2 performs a stateless check. Stage 3 receives the
required artifacts by explicit paths or an optional path-only `config.json`.
Flags override config entries; relative config entries resolve beside that
file. Only specification commands accept `--root`.

The runtime operator selects a persistent directory (no initialization):

```text
RUNTIME/
├── out/<release>/<transaction>/   generated documents and pending sidecars
└── state/                         SQLite lineage, runs, snapshots, quarantine, lock
```

Source data is external. Release scopes the cache; transaction scopes compiled
models, mapping, tests, and generated output. Delivered state is transaction
OID-scoped rather than release-scoped. Retain the same runtime directory across
specification revisions of the same stream and use distinct directories for
independent sites/streams. State advances only after successful handover; one
runtime lock serializes state-changing operations. Standalone extraction
publishes an atomic snapshot without operational state.

## Project-wide invariants

- The selected transaction controls selection and usage. Exact revisions are
  never substituted or silently combined.
- Formal ART-DECOR origins, ordinary relationships, template containment, and
  editor prototypes retain distinct owner-defined meanings.
- Source, analysis, and terminology-expansion forms remain distinguishable.
- The target-neutral model preserves groups, fields, value domains, provenance,
  and complete repeat/occurrence identity.
- Logical source choices are not automatically formal codes. Lossy terminology
  bridges require an explicit reviewed rule.
- One source occurrence remains one target occurrence. Independent repetitions
  are never joined positionally.
- Mapping evidence and reviewed decisions remain separate. Unresolved and
  deliberately unmapped fields stay visible.
- Target-specific behavior such as CDA templates, `nullFlavor`, XSD structure,
  and FHIR profiles stays inside the target boundary.
- Required values come only from owner constraints, mapped data, reviewed
  defaults, explicit site requirements, or compiler-owned production roles.
- Missing auxiliary evidence may degrade safely; exact identity contradictions
  and mandatory selected inputs fail.

The detailed current contracts are linked from
[`docs/index.md`](docs/index.md).

## Change and release discipline

A semantic or architectural change updates its topic documentation, affected
open boundary, tests, and user-facing behavior together. Stable decision IDs are
added only when durable mapping or recovery metadata needs a reference.

Before a release, regenerate the companion reference workspace for its selected
identity, review the accepted mapping-field and coverage-baseline changes with
`make baseline`, then run `make check`. Generated counts and diagnostics belong
to those artifacts and fixtures rather than copied prose.

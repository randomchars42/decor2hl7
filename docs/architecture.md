# Architecture

## Main boundary

ART-DECOR acquisition and parsing end at generated models. The transformation
pipeline uses compiled rules and assertions. The separate `validate-cda`
command executes XSD and Schematron with the pinned validation assets.

```text
selection
   -> retrieval closure -> spec/
        -> dataset compiler -> model.json
        -> CDA compiler     -> cda.json
             -> mapping analysis -> audit + proposal
                  -> reviewed mapping bundle

external CSV snapshot + site configuration
   -> ingest -> normalize -> validate -> bind -> render -> transport -> state

optional ODBC or SQLite source
   -> bounded extraction -> atomic CSV snapshot -> the same runtime pipeline
```

`model.json` is target-neutral. `cda.json` is the current physical target model.
An optional reviewed `model_extensions` block in root `decor2hl7.json` is
compiled into the former only after collision, parent, cardinality, provenance,
and exact-terminology checks. Target assignments remain in the portable mapping.
`cda-mapping.json` is the portable reviewed bridge between them. Site input
configuration and runtime state are separate products.

The rules governing each boundary are documented by topic in
[`index.md`](index.md). This page records component ownership and data flow,
not a second copy of those semantic rules.

## Package structure

```text
src/decor2hl7/
├── cli.py                    combined CLI, full check and integration setup
├── cli_support.py            common parser, locale and exit handling
├── specification/           selection, acquisition, compilation and mapping review
│   ├── cli.py                decor2hl7-spec
│   ├── selection.py          release and transaction commands and fetch orchestration
│   ├── retrieval/            acquisition, cache and exact dependency closure
│   ├── build.py              build orchestration and compiled-to-source parity
│   ├── compile/              dataset, CDA and mapping-evidence inputs
│   ├── conformance.py        extract pinned packages and generate validators
│   ├── mapping/              proposal, audit, portable mapping and fixture commands
│   └── scenarios/            exactly versioned authored fixture inputs
├── site/                    deployment-specific setup and input verification
│   ├── cli.py                decor2hl7-site
│   ├── proposals.py          CSV inspection and local code suggestions
│   ├── commands.py           site initialization and input checks
│   └── deployment.py         compile and publish deployment products
├── runtime/                 deployment preflight, execution and operation
│   ├── cli.py                decor2hl7-runtime
│   ├── preflight.py          compiled bundle, site and configured source checks
│   ├── source.py             bounded ODBC/SQLite extraction and snapshot publication
│   ├── execution.py          run orchestration and delivery recovery
│   ├── pending.py            checked pending document metadata
│   ├── state.py              SQLite lineage, runs and locking
│   └── transport.py          bounded delivery adapters
├── cda/                     compiled target types, binding rules and rendering
│   └── conformance.py        execution of pinned XSD and compiled Schematron
├── contracts.py              checked artifact and normalized record shapes
├── artifact_config.py        model, mapping and site paths and bundle loading
├── deployment.py             checked compiled deployment contract
├── bundle.py                 shared exact mapping-lock admission
├── code_mapping.py           model-derived input aliases and guide rendering
├── source_config.py          ODBC configuration contract
├── transport_config.py       delivery configuration contract
├── data.py, csv_input.py     target-neutral ingestion and CSV parsing
├── validate.py               compiled configuration and record validation
├── workspace.py              selection and workspace paths
├── i18n.py, locales/         packaged English and German message catalogs
└── integration_testing.py    cross-stage synthetic workspace assembly
```

Each stage defines its commands once. The combined CLI composes the three
registries and adds `check` and `setup-integration-test`. All entry points ship
in one distribution and share global options, diagnostics and localization.
The runtime command `check-deployment` uses compiled artifacts and optionally
checks the configured database connection. The combined `check` also verifies
the fetched release manifest and compiled-to-source parity.

## Setup-time data flow

Selection writes identity to `decor2hl7.json` and creates no generated
directories.
Artifact-producing commands own their output paths:

| Command | Main products |
|---|---|
| `fetch` | release cache, manifest, artifact-owner index, transaction closure |
| `build` | `model.json`, `cda.json`, diagnostics, mapping audit, proposal, and `cda-mapping.proposed.md` |
| `init-cda-mapping` | reviewed mapping bundle and lock |
| `propose-input` | site-local CSV/code proposals |
| `init-site-config` | reviewed site bundle |
| `compile-deployment` | checked executable plans, compiled constraints, site policy, mappings and SQL in a new directory |
| `setup-test` | isolated generated or authored fixture |
| `setup-integration-test` | independent reviewed workspace and synthetic SQLite source |

The detailed acquisition-to-mapping sequence is in
[`specification-to-mapping-pipeline.md`](specification-to-mapping-pipeline.md).

### Retrieval boundary

Retrieval discovers and freezes typed dependencies. `manifest.json` is the
release cache inventory; `closure.json` is one transaction's selected build and
mapping-evidence set. Compiler input assembly verifies paths, checksums,
identities, forms, and mandatory artifacts and does not rediscover closure.

See [`topics/retrieval-and-artifacts.md`](topics/retrieval-and-artifacts.md).

### Dataset boundary

`specification/compile/transaction.py` produces groups, fields, occurrence chains, datatypes,
logical/formal terminology, accepted input values, and provenance without CDA
knowledge. Future targets reuse this output.

See [`topics/dataset-and-terminology.md`](topics/dataset-and-terminology.md).

### CDA boundary

`specification/compile/cda.py` combines exact templates, reviewed overlays, the pinned
CDA/RIM graph, datatype representations, assertions, and supporting Schematron
evidence. `cda.json:targets` is the physical registry. Logical mapping
datapoints are added only after occurrence-aware mapping analysis.

Rendering consumes compiled paths, roles, order, representations, terminology,
and occurrence metadata; it does not dispatch on clinical template names.

See
[`topics/cda-compilation-and-validation.md`](topics/cda-compilation-and-validation.md).

### Mapping boundary

`specification/mapping/analysis.py` combines the target-neutral model, physical CDA model, and
bounded evidence graph. Candidate discovery and admission produce the final
decision state before `mapping/audit.py` serializes it and `mapping/review_report.py`
renders it. The audit and reports use shared coverage/qualification labels;
presentation never changes the proposal. It emits a rich audit and concise proposal. Reviewed
mapping remains outside generated `model/`, is protected by an identity lock,
and may differ from the proposal.

`site/proposals.py` separately owns suggestions based on site-local CSV headers
and observed input values. This keeps the portable dataset-to-CDA mapping
workflow independent of site data.

See [`topics/mapping-and-construction.md`](topics/mapping-and-construction.md).

## Runtime data flow

The input root is external and explicit. It may be producer-supplied or an
immutable snapshot created by the built-in ODBC or SQLite source adapter.
Runtime accepts a reviewed mapping file and a site bundle rather than individual flags for
each JSON file.

```text
ODBC or SQLite source (optional)
  -> source.extract -> atomically published INPUT/

INPUT/
  -> data.ingest
  -> target-neutral normalized records
  -> validate records and configuration
  -> state fingerprints relevant semantics and selects the next version
  -> bindings execute a once-per-run prepared binding plan
  -> cda.render executes once-per-run prepared physical tree and narrative rules
  -> assertions evaluate the complete tree
  -> transport optionally publishes or sends the document
  -> SQLite commits delivery state and CDA lineage
```

Mapping verification uses the same ingestion, validation, binding, rendering,
and assertion code in an isolated test directory, without production state or
delivery.

See
[`topics/input-runtime-and-delivery.md`](topics/input-runtime-and-delivery.md).

## Checked data contracts

CLI argument objects stop at the command handlers; runtime entry points take explicit paths,
dates and execution options. One admitted runtime bundle is reused by rendering,
recovery and delivery within the run.

`contracts.py` defines the shared serialized shapes for dataset fields/groups,
CDA nodes/targets, input and target mappings, site configuration and normalized
occurrences, plus mapping-audit decisions and summaries. Dataset and CDA
compilers check their outputs at the producing boundary; runtime loading checks
serialized input before bundle admission. Nested terminology and diagnostic
metadata have explicit contracts, including legitimate nullable source values.
`RuntimeBundle` names its six products explicitly instead of relying on tuple
positions. Normalization checks its resulting records at the owning boundary.

These types describe the internal format, not the names or membership of a
particular specification. New datapoints, template identities and terminology
members remain data. Additional non-executable owner metadata is retained as
JSON; executable semantics remain checked by their owning validators. The
contract readers preserve serialized values and do not add defaults, rename
keys or migrate formats.

## Dependency direction

The intended dependency direction is:

```text
retrieval -> compiled target-neutral model
          -> target compiler -> target model
model + target model -> mapping analysis
input + reviewed configuration + compiled models -> runtime target adapter
```

Source extraction, ingestion, occurrence normalization, and stream revision
state must not depend on CDA. CDA document and replacement identities are
target artifact metadata attached to each committed version.
Target-specific rules must not leak into site input configuration. Adding a
future output target should introduce a target compiler, mapping specialization,
renderer, and conformance gate without redesigning the normalized dataset
pipeline.

Output localization is a presentation boundary. The selected output language
is threaded into Markdown renderers and CLI presentation; semantic JSON,
mapping locks, runtime fingerprints, and CDA narrative language do not depend
on it. Source verification and endpoint parity live under `specification/`.
Site and runtime use the checked compiled contracts and shared validators.
Mapping verification calls the shared ingestion and CDA operations directly.
The combined CLI and the integration-test assembler compose stages when a
command needs more than one.

## Deployment compilation boundary

The runtime must be independent of the specification and site packages. The
existing distribution is sufficient; separate distributions, a new XML
template language, a pluggable renderer, or a duplicate constraint schema are
not goals. ElementTree remains the single XML construction mechanism. The
target-neutral dataset remains independent of the CDA template.

The first boundary is in memory: `bindings.compile_bindings()` prepares the
admitted model and mapping once per transforming run; `execute_bindings()` uses
that plan for record-specific transforms and assignments. The renderer consumes
the resolved target defaults and required-value policy from the same plan.
Phase 2, `cda.render.compile_tree()`, prepares physical target locations,
repeat dependencies, subtree target membership, child order, XML names, fixed
attributes and coded values, system roles, datatype companions, namespace
prefixes and the replacement slot. The plan retains the existing compiled
nodes by reference and preserves their source indices independently from XML
particle order. The renderer still selects actual occurrences, alternatives,
values, defaults, and assertion contexts for each record. ElementTree remains
the only construction mechanism.

Phase 3, `cda.narrative.compile_narratives()`, prepares section ownership,
section titles and language, mapped and reviewed narrative source labels,
source-to-section occurrence projections, coalesce source rules, and exact
physical entry-to-section reference relationships. The existing presentation
and reference completion functions select the actual contributions, winners,
occurrences and fragment IDs for each record.

Single-record callers use the same preparation and execution functions.

Phase 4 adds the site-owned command
`compile-deployment --output PATH`. It admits the exact reviewed mapping,
validates configuration and compiles the three plans to a JSON executable
template, referencing the existing compiled dataset fields, CDA targets and
physical node locations. A manifest pins release/transaction identity, the
actual reviewed mapping digest and checksums of the complete product set.
No separate constraint schema is introduced. The new directory includes
active SQL files and non-connection site policy, and can carry the already
generated conformance validator and pinned packages. The shared
`deployment.load_deployment()` checks the manifest and restores plans without
running their compilers. See
[`topics/input-runtime-and-delivery.md`](topics/input-runtime-and-delivery.md#compile-a-deployment)
for the file and credential boundaries.

Existing runtime commands still use their admitted in-memory preparation;
runtime-state formats, existing artifact formats and fingerprint inputs are
unchanged.

Further separation proceeds incrementally (Phases 1–4 are implemented):
5. Switch runtime to checked deployment artifacts, not editable mapping-review
   files or acquisition sources. Keep full configuration/mapping checks in
   setup and retain runtime integrity, per-record validation, lineage,
   extraction, quarantine, and delivery checks. Preserve semantic fingerprints
   and existing pending/delivery state across representation changes.
6. Exercise the executor through its runtime CLI from specification and site
   integration verification, using isolated workspaces and no production
   transport/state. Migrate the existing direct mapping-fixture execution at
   that boundary; keep unit tests direct. Remove superseded preparation paths
   only after both reference profiles and regression suites demonstrate parity.
   Do not maintain two production renderers.

Tests for the import boundary must continue to prevent runtime imports of the
other two workflow packages. Shared contracts and genuine semantic checks may
remain common; test-only cross-stage dependencies should use the CLI rather
than importing the other stage's implementation.

## Intentional boundaries

- Generated model and test directories are rebuildable; reviewed mapping and
  site configuration have distinct owners.
- CSV and SQLite runtime use the standard library. ODBC extraction optionally
  uses `pyodbc`; setup/build validation may also use pinned Java tooling.
- Mapping review, site validation, and document conformance are independent
  gates.
- Transport adapters are code-defined and bounded rather than dynamically
  importable.
- Current unresolved technical and external boundaries are listed only in
  [`open-boundaries.md`](open-boundaries.md).

Shared configuration path and bundle functions are explicit module interfaces.
Compiler entry points write their owned artifacts directly, without compatibility
wrappers or duplicate hash exports. Compact compound statements use separate
lines so validation and mutation order remain visible.

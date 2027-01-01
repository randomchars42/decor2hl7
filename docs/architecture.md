# Architecture

## Main boundary

ART-DECOR acquisition and parsing end at generated models. The transformation
pipeline executes compiled construction rules. The specification CLI separately
validates normalized datasets and generated CDA, including assertions, XSD and
Schematron.

```text
selection
   -> retrieval closure -> spec/
        -> dataset compiler -> model.json
        -> CDA compiler     -> cda.json
             -> mapping analysis -> audit + proposal
                  -> reviewed mapping bundle -> portable execution files

external CSV snapshot + site configuration
   -> ingest -> normalize -> bind -> render -> transport -> state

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

The canonical handoff contract for the stage rewrite is described in
[handoff contracts](topics/handoff-contracts.md). The compiler, independent site policy and runtime reader use the canonical artifacts directly.

## Package structure

```text
src/decor2hl7/
├── cli_support.py            common parser, locale and exit handling
├── specification/           selection, acquisition, compilation and mapping review
│   ├── cli.py                decor2hl7-spec
│   ├── selection.py          release and transaction commands and fetch orchestration
│   ├── workspace.py          selection changes and specification artifact paths
│   ├── retrieval/            acquisition, cache and exact dependency closure
│   ├── build.py              build orchestration and compiled-to-source parity
│   ├── compile/              dataset structure/terminology, CDA source/structure/targets and schemas
│   ├── conformance.py        extract pinned packages and generate validators
│   ├── validation.py         model, mapping, record and compiled CDA validation
│   ├── cda_validation.py     execute pinned XSD and compiled Schematron
│   ├── validation_commands.py independent validation of runtime output
│   ├── bindings.py           reviewed binding rules and compilation
│   ├── tree.py, narrative.py physical tree and section-narrative preparation
│   ├── template.py           portable template compilation and serialization
│   ├── catalogue.py          optional localized input definition report
│   ├── contracts.py, bundle.py reviewed mapping and lock admission
│   ├── recovery.py           explicit reviewed configuration restoration
│   ├── cda_contracts.py, dataset_contract.py specification model contracts
│   ├── handoff.py            canonical execution and input-definition compiler
│   ├── mapping/              evidence, candidate generation, admission, audit, guides and authored tests
│   └── scenarios/            exactly versioned authored fixture inputs
├── site/                    deployment-specific setup and input verification
│   ├── cli.py                decor2hl7-site
│   └── configuration.py      stateless check of authored site and SQL files
├── runtime/                 deployment preflight, execution and operation
│   ├── cli.py                decor2hl7-runtime
│   ├── configuration.py      explicit execution files and local connections
│   ├── template.py           restore prepared plans
│   ├── bindings.py           execute prepared assignments
│   ├── render.py, narrative.py traverse the canonical XML tree and build narratives
│   ├── representations.py, completion.py write CDA datatypes and complete required values
│   ├── transforms.py, value_format.py execute declarative value operations
│   ├── preflight.py          execution product and configured source checks
│   ├── source.py, source_config.py bounded ODBC/SQLite extraction and connections
│   ├── input.py, csv.py, normalize.py CSV ingestion and mapped source normalization
│   ├── execution.py          run orchestration and delivery recovery
│   ├── pending.py            checked pending document metadata
│   ├── state.py              SQLite lineage, runs and locking
│   └── transport.py, transport_config.py bounded delivery adapters
├── lib/                     data-only shared primitives
│   ├── json_types.py         shared JSON shape primitives
│   ├── handoff.py, site_config.py input and site handoff admission
│   ├── execution_template.py canonical execution contract
│   ├── records.py, occurrences.py normalized record and occurrence access
│   ├── domain.py, transforms.py domain and declarative transform schema
│   ├── tree.py               physical tree navigation
│   ├── io.py                  artifact and file primitives
│   └── values.py, terminology.py, xmlnames.py, site_values.py shared value primitives
├── integration/             standalone synthetic integration workspace setup
│   └── cli.py                decor2hl7-test
└── i18n.py, locales/         packaged English and German message catalogs
```

Shared modules never import any workflow package. CDA-specific value primitives shared across stages also live in the library; runtime execution plan types stay in runtime; the full CDA model belongs to Stage 1. Site validation does not load source CSV or the prepared runtime
plan. Runtime owns normalization, construction, connections and delivery;
construction-only diagnostics check declared construction values, not unrelated
source or transport configuration. Full formal dataset and CDA verification
remains in specification. The integration setup orchestrator is intentionally
outside the three stages; it is packaged because it is an installed CLI command.

Each stage defines its own commands and imports no other stage. All entry
points ship in one distribution and share parsing, diagnostics and localization.
Only Stage 1 uses a specification workspace; Stages 2 and 3 share explicit
path parsing. The independent `decor2hl7-test` utility owns
`setup-integration-test`, not the production command registries.
The runtime command `check-runtime` uses compiled artifacts and optionally
checks the configured database connection. `check-cda-mapping` verifies the fetched release manifest and compiled-to-source parity. `check-site` validates authored configuration without source data. `check-input` validates normalized input without constructing CDA.

## Setup-time data flow

Selection writes identity to `decor2hl7.json` and creates no generated
directories.
Artifact-producing commands own their output paths:

| Command | Main products |
|---|---|
| `fetch` | release cache, manifest, artifact-owner index, transaction closure |
| `build` | `model.json`, `cda.json`, diagnostics, mapping audit, proposal, and `cda-mapping.proposed.md` |
| `init-cda-mapping` | reviewed mapping bundle and lock |
| `compile-template` | portable execution constraints and prepared template; optional human-readable input catalogue |
| `check-site` | static diagnostics only; no generated artifacts |
| `setup-test` | isolate authored normalized records and construction policy |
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
evidence. `cda.json:targets` is the physical registry. Logical occurrence labels,
explicit physical destinations and owner identities belong to the mapping, not
the physical CDA model.

Rendering consumes compiled paths, roles, order, representations, terminology,
and occurrence metadata; it does not dispatch on clinical template names.

See
[`topics/cda-compilation-and-validation.md`](topics/cda-compilation-and-validation.md).

### Mapping boundary

`specification/mapping/analysis.py` combines the target-neutral model, physical CDA model, and
bounded evidence graph. Owner XML evidence, direct/contextual candidate discovery and admission are separate modules. Admission produces the final
decision state before `mapping/audit.py` serializes it and `mapping/review_report.py`
renders it. The audit and reports use shared coverage/qualification labels;
presentation never changes the proposal. It emits a rich audit and concise proposal. Reviewed
mapping remains outside generated `model/`, is protected by an identity lock,
and may differ from the proposal.

Site input and code mappings are authored explicitly by the site. No code proposes source columns or local aliases.

See [`topics/mapping-and-construction.md`](topics/mapping-and-construction.md).

## Runtime data flow

The input root is external and explicit. It may be producer-supplied or an
immutable snapshot created by the built-in ODBC or SQLite source adapter.
Runtime reads the paired compiled files, authored site configuration and applicable local connection settings. Its runtime directory is solely for output and persistent operational state.

```text
ODBC or SQLite source (optional)
  -> source.extract -> atomically published INPUT/

INPUT/
  -> runtime.input.ingest
  -> target-neutral normalized records
  -> state fingerprints relevant semantics and selects the next version
  -> bindings execute the restored binding plan
  -> runtime.render executes the restored tree and narrative plans
  -> transport optionally publishes or sends the document
  -> SQLite commits delivery state and CDA lineage
```

Mapping verification invokes portable compilation and runtime construction
CLIs in separate processes with explicit temporary artifact and diagnostic paths.
The specification CLI validates the actual normalized records, assignments
and assertion contexts in the runtime's explicit report. Independent XSD and
Schematron validation reads generated XML and the selected specification. No
production state or transport is used.

See
[`topics/input-runtime-and-delivery.md`](topics/input-runtime-and-delivery.md).

## Checked data contracts

CLI argument objects stop at the command handlers; runtime entry points take explicit paths,
dates and execution options. One admitted set of execution inputs is reused by rendering,
recovery and delivery within the run.

`lib/handoff.py`, `lib/site_config.py`, `lib/execution_template.py` and
`lib/records.py` describe the actual exchanged data. Full dataset and CDA
models are checked by `specification/dataset_contract.py` and
`specification/cda_contracts.py`. Reviewed target mapping and mapping-audit decisions and summaries
are owned by `specification/contracts.py`. Dataset and CDA
compilers check their outputs at the producing boundary; runtime loading checks
serialized input before bundle admission. Nested terminology and diagnostic
metadata have explicit contracts, including legitimate nullable source values.
The site loader reads `input-definition.json` and its own configuration;
it never reads or copies `template.json`. Runtime loads its own `ExecutionInputs`. The specification models and their
formal validation evidence never cross the portable boundary. Normalization checks its resulting records at the owning boundary.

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
input + compiled artifacts + site configuration + local connections -> runtime target adapter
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
All three workflow packages are independent at the Python import boundary.
Stage 1 alone owns binding, tree and narrative preparation, reviewed mapping
contracts, the datatype catalogue and formal conformance assets. Stage 3 alone
owns plan restoration and execution, and Stage 2 needs neither the compiler nor
the renderer or its plan types. Only serialized-artifact contracts, data-only
execution plan types, common navigation/value conversion and setup input
checks where needed remain shared.
Formal model, record and CDA validation belongs to the specification workflow.
Mapping verification invokes the specification and runtime CLIs rather than imports
of their implementation.
The independent integration-test assembler orchestrates stages only for
synthetic cross-stage rehearsals.

## Deployment compilation boundary

The runtime must be independent of the specification and site packages. The
source packages can be physically separated with the required shared modules;
standalone operation is tested with the other stage packages absent. No
setup-only code is imported to execute a deployment. The
existing distribution is sufficient; separate distributions, a new XML
template language, a pluggable renderer, or a duplicate constraint schema are
not goals. ElementTree remains the single XML construction mechanism. The
target-neutral dataset remains independent of the CDA template.

The specification-owned `compile-template --output PATH` command admits the
exact reviewed mapping and lock, checks the portable specification and mapping,
and emits the canonical execution template directly:

- `specification.bindings.compile_assignments()` resolves static assignment targets, repeat
  alignment and defaults. `execute_bindings()` applies the actual record
  transforms and structured assignments.
- `specification.tree.compile_document()` emits physical target locations, repeat
  dependencies, subtree membership, child order, XML names, fixed attributes,
  system roles, datatype companions, namespace prefixes and the replacement
  slot. Record execution still selects actual occurrences and alternatives.
- `specification.narrative.compile_narratives()` prepares section ownership, titles,
  source labels and occurrence projections, coalesce rules
  and exact physical entry-to-section relationships. Record execution selects
  actual contributions, winners, occurrences and fragment IDs.

The portable directory contains `template.json` (the executable construction
ordered particle tree, slots, expressions and assignments) and `input-definition.json` (dataset hierarchy, domains and declared site requirements,
release/transaction identity and required site
placeholder channels). Stage 1 projects the reviewed mapping and its executable
dependencies, rather than deploying every possible CDA target. Unreachable
optional expansions are discarded while surviving diagnostic locations remain
stable. Only explicitly delegated site targets are accepted in their declared
channel. The optional `--catalogue` report renders the input definition in the
selected output language; neither deployment workflow reads it. The site
workflow reads only the constraints; no
selection, full model, mapping, mapping lock or acquisition artifacts are
needed. Stage 2 validates the input definition against the authored site file and active
SQL; it produces no files. The reviewed site directory and paired compiled
artifact directory are consumed independently by runtime. Narrative language
is selected from site policy at execution. Conformance validators and pinned
packages stay in the specification workspace.

`runtime.configuration.load_execution()` reads explicit inputs and restores plans without
running their compilers. It derives simple target-location and subtree indexes
from the canonical tree, and derives alignment and narrative indexes from
explicit expressions and scopes rather than persisting duplicate structures. The renderer
requires all three prepared plans; it
has no implicit preparation path. Runtime recovery tests use independent canonical and site files without setup.
Cross-stage tests separately exercise the compilers and handoff, and construction
component tests exercise individual compiler/reader fragments. Extraction, normalization,
rendering, quarantine, delivery, fingerprints and committed lineage share one
runtime implementation. Formal checks are external to runtime;
`decor2hl7-spec validate-cda` uses specification-side assets.

`test-cda-mapping` compiles the reviewed portable mapping through the specification CLI, invokes `runtime construct` with authored normalized records and fixture construction policy, and validates the resulting report. The
optional `transform --report PATH` records actual field presence, binding
assignments, normalized records, compiled-node to XML context correspondence,
and render outcomes. `validate-transformation` checks this evidence independently.
The specification workflow checks
scenario expectations and coverage from this report and copies the emitted
XML into the fixture results directory. The disposable construction directory is removed; no deployment, receiver or operational state is used. Site checks are static, while input normalization is owned by runtime. Full integration rehearsals exercise both CSV and SQLite against the authored normalized records.

See the [deployment contract](topics/input-runtime-and-delivery.md#validate-and-hand-over-the-site-configuration)
and [mapping scenarios](topics/input-runtime-and-delivery.md#mapping-scenarios).
The import boundary is checked both statically and by exercising the CLI
handoffs in physically isolated code and operational workspaces. Mapping
verification still requires the other CLIs to be available for its subprocess
tests; they are not imported by the specification workflow. Shared contract
and semantic checks remain common rather than duplicated.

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

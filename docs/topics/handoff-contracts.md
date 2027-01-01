# Canonical stage handoffs

The canonical contract separates dataset meaning, CDA construction and local
input configuration. It is implemented as a contract compiler and independent
shape tests; publishing and consuming these files are subsequent changes.
The currently installed commands still use the operational files described in
[architecture](../architecture.md). There is no alternate-format reader or
legacy migration in the canonical contract.

| Owner | Product | Consumer |
| --- | --- | --- |
| Stage 1 (specification) | `input-definition.json` | Stage 2 and runtime |
| Stage 1 (specification) | `template.json` | Runtime; Stage 2 packages it unchanged |
| Stage 2 (site) | `site.json`, any user-authored SQL queries | Runtime |
| Runtime operator | `connections.json` | Runtime only |
| Runtime input adapter | Normalized record (in memory) | CDA construction |

## Stage 1: the input definition

Stage 2 needs the input definition, not the CDA tree or original specification.
The root contains `specification` (exact release and transaction identity and
dataset ID), `dataset`, `domains`, and `site_values`.

A dataset is a dictionary of named groups and fields. Each has `occurs`:
minimum and maximum, with JSON null meaning unbounded. Groups have
`children`; leaves have `type`, with applicable precision, units, domain
reference and other input constraints. The dot-separated field paths and
repeat ancestry are derived from this nesting. A declared required-value
condition that differs from the minimum is retained explicitly.

Domains are defined once and referenced from their consumers. The
dataset-domain entries distinguish formally accepted coded members from
admitted logical-only choices; formal terminology status and identity are
retained. A local alias to a logical-only choice does not make it an admitted
formal code. Site-supplied CDA values (for example identifiers that have no
dataset source) have their input-facing requirements here. CDA-only target
domains stay in the template. The specification models and review evidence
remain in Stage 1.

## Stage 1: the execution template

The template is JSON, not a sample XML document. A sample XML instance
cannot express conditional activation, repeat alignment, or the choice of
several alternative XML representations. XML continues to be the object of
Stage 1's clinical verification and is the output of runtime construction.

The root `document` is one recursive, ordered particle tree. Each particle
has its stable physical `id`, name, kind and cardinality. Attributes,
children, fixed content, value representations and repeat scopes occur
at their physical location. The `slots` registry contains one definition
per logical value slot, and placements reference those definitions; a
logical slot can have more than one physical placement. Where the writable
targets of a particle differ from placements (for example a system role),
`writes` declares that difference. Shared site constraints are referenced
rather than copied.

`expressions` contains distinct field/transform pairs; omission of the
transform means identity. The ordered `assignments` and `structures`
reference expressions and slots. This is necessary where an operation
combines fields or affects more than one tree node. Supported forms are:

- Scalar assignments: ordinary assignment, presence, fallback,
  fallback-if-active, and guarded if-active.
- Explicit `for_each` group-to-physical-location anchors. Repeat dimensions
  of scalar assignments are derived from their anchors and the tree scopes;
  independent repeated groups are not aligned by assumption.
- `coalesce`, `concatenate`, `compose_coded`, and
  `repeat_by_discriminator`, including branch constants and the ordered
  sources of each operation.
- Site assignments, fixed/default values, required null-flavor policy,
  narrative sources and links, original-text companions, system roles and
  replacement-document placement.

Existing transform objects retain their meaning, including reviewed coded
maps with exact concept/target-binding identity. Clinical decisions belong
to Stage 1; runtime does not recreate or infer them.

## Stage 2: one user-authored input mapping

The static site contract has `input` and `values`, with optional
deployment policy. The CSV and SQL adapter configurations use the same
named sources, case key, field locators, local aliases and explicit
occurrence keys. Only the adapter, source path and adapter-specific parsing
or extraction options differ. For example:

```json
{
  "input": {
    "adapter": "csv",
    "case_source": "cases",
    "record_key": "case_id",
    "sources": {
      "cases": {"path": "cases.csv"},
      "meds": {"path": "meds.csv", "occurrences": {"medication": "med_id"}}
    },
    "fields": {
      "case.number": {"source": "cases", "column": "case_id"},
      "medication.drug": {"source": "meds", "column": "drug", "aliases": {"local-a": "A"}}
    }
  },
  "values": {"sender": {"root": "1.2.3"}}
}
```

With ODBC or SQLite the same mapping refers to user-authored SQL queries
returning the named columns; the credential and database connection belong
in runtime's separate local connections file. Stage 2 is not to inspect
clinical source CSVs, propose column mappings or guess code aliases,
joins or occurrence keys. Its static tests use the input definition and
user-authored configuration, not the template renderer or source records.

## Normalized records and verification

For a case, a normalized record is `{"key": "...", "data": {...}}`.
Singleton groups are nested objects; repeated groups are ordered arrays of
`{"key": "...", "data": {...}}`. Occurrence keys must be distinct within
the owning group; absent fields are omitted. An adapter may preserve
normalized value details (such as raw input, canonical label, formal
coding or a quantity unit) when these carry distinct meaning for an
explicit mapping rule. Runtime uses the same normalized form regardless
of source adapter.

The small shared `lib/handoff.py` module checks shape, internal references,
and explicit occurrence relationships without importing any workflow.
Stage 1's `specification/handoff.py` compiles from admitted models and
reviewed decisions and checks derived repeat alignments against the existing
compiler. Tests of the canonical form cover all assignment, structural
and transform kinds, with the exact reference workspace checking reviewed
rules, target placements, ordered tree construction and narrative sources.

These tests establish representability, not equivalence of a new runtime
implementation. They do not replace the exact-reference clinical gate:
formal dataset and CDA verification, assertions, XSD and Schematron remain
Stage 1's responsibility. The canonical files must replace the operational
formats when their respective consumers are switched, without adding a
backwards-compatibility reader.

## Validation ownership

- Stage 1 checks manifest integrity, source parity, reviewed mapping rules and formal dataset/CDA evidence. Its mapping-only fixture uses authored normalized records with the same runtime construction code.
- Stage 2 checks explicitly authored site mappings, aliases, requirements and SQL files against the published constraints, with no source data or connection. The operational constraints include required identifier roots until the canonical handoff replaces them.
- Stage 3 checks connectivity and input normalization separately. `check-input` does not load the construction template; `construct` takes normalized records directly and writes XML/evidence without operational state.
- Cross-stage integration exercises CSV and SQLite extraction/normalization and the normal runtime pipeline. The authored reference records are independent of construction and anchor the comparison.

The operational files still use the existing prepared products until their planned cutover; Phase 2 removes the combined validator rather than adding a compatibility layer.

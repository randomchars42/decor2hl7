# Canonical stage handoffs

The specification compiler publishes the canonical `input-definition.json`
and `template.json` directly. Stage 2 reads only the first file and produces no generated artifact; runtime
reads both and derives in-memory execution indexes. No previous serialized
template or constraints reader remains. The site configuration and hierarchical
normalized record below are the only supported formats.

| Owner | Product | Consumer |
| --- | --- | --- |
| Stage 1 (specification) | `input-definition.json` | Stage 2 and runtime |
| Stage 1 (specification) | `template.json` | Runtime only |
| Stage 1 (optional report) | `input-definition.md` | Site administrator (human reference only) |
| Stage 2 (site) | `site.json`, any user-authored SQL queries | Runtime |
| Runtime operator | `connections.json` | Runtime only |
| Runtime input adapter | Normalized record (in memory) | CDA construction |

## Stage 1: the input definition

Stage 2 needs the input definition, not the CDA tree or original specification.
The root contains `specification` (exact release and transaction identity and
dataset ID), `dataset`, `domains`, `site_values`, and `identifier_roots`.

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
formal code. Site-supplied CDA values have their input-facing requirements and channel here.
The `identifier_roots` list names mapped identifier slots that require a
configured root. CDA-only target domains stay in the template. The specification models and review evidence
remain in Stage 1.

With `compile-template --output DIRECTORY --catalogue`, Stage 1 additionally
writes `input-definition.md` in the same newly published directory. It is
rendered only from the canonical input definition and uses the existing
output-language setting or CLI override. It lists group and field paths,
labels, relative cardinalities, explicitly declared required-value flags,
datatypes, precision, units, minimum values, repeating group keys, site
requirements and identifier roots. Each referenced terminology domain is
listed once, retaining exact codes, systems, owner synonyms, logical-only
choices, and incomplete or unresolved status. Site-value binding domains are
also included. The report does not propose source locators, local aliases,
default site values or empty fields to fill. Neither Stage 2 nor runtime reads
it, and enabling it or changing its language leaves both JSON products
byte-identical. The definition remains authoritative.

## Stage 1: the execution template

The template is JSON, not a sample XML document. A sample XML instance
cannot express conditional activation, repeat alignment, or the choice of
several alternative XML representations. XML continues to be the object of
Stage 1's clinical verification and is the output of runtime construction.

The root `document` is one recursive, ordered particle tree. Each particle
has its stable physical `id`, name, kind and cardinality. Attributes,
children, fixed content, value representations and repeat scopes occur
at their physical location. Inactive optional placeholder particles are omitted;
IDs retain their original source indices, and all choice alternatives and
explicit repeat anchors remain addressable. A required complex element whose
optional children have been omitted retains its complex-content classification.
The `slots` registry contains one definition
per logical value slot, and placements reference those definitions; a
logical slot can have more than one physical placement. Where the writable
targets of a particle differ from placements (for example a system role),
`writes` declares that difference. Shared site constraints, including the configured value channel, are
referenced by the slot rather than repeated as a separate assignment registry.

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

The static site contract requires `input`, plus `values` and identifier roots
when declared by the definition, and optional deployment policy. The site
file contains only user-authored locators and local policy; it is not seeded
with empty mapping slots. The dataset hierarchy, cardinality, required-value
flags and referenced domains identify the fields; the reviewed Stage 1 mapping
guides identify their target usage. Stage 2 checks every declared site value and
root, but cannot infer whether source data are clinically complete. The CSV and SQL adapter configurations use the same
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
      "cases": {"path": "cases.csv", "cardinality": "1:1"},
      "meds": {"path": "meds.csv", "cardinality": "1:n", "occurrences": {"medication": "med_id"}}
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
joins or occurrence keys. An optional field alias maps an explicitly authored
local value to an admitted dataset value; omit it when no translation is
needed. See the [site configuration guide](../user/site-configuration.md) for
a concrete CSV/SQL example. Its static tests use the input definition and
user-authored configuration, not the template renderer or source records.

## Normalized record shape and verification

For a case, a normalized record is `{"key": "...", "data": {...}, "problems": []}`.
Singleton groups are nested objects; repeated groups are ordered arrays of
`{"key": "...", "data": {...}, "problems": []}`. Occurrence keys must be distinct within
the owning group; absent fields are omitted. An adapter may preserve
normalized value details (such as raw input, canonical label, formal
coding or a quantity unit) when these carry distinct meaning for an
explicit mapping rule. Runtime uses the same normalized form regardless
of source adapter.

The shared `lib/handoff.py` module checks the input definition and derives its
index. `lib/site_config.py` checks the single site configuration.
`lib/records.py` checks and traverses normalized records;
`lib/execution_template.py` checks execution references and repeat alignment.
None imports a workflow. Stage 1's `specification/handoff.py` compiles from admitted models
and reviewed decisions and verifies derived repeat alignments against the
binding compiler. `runtime/template.py` indexes the canonical particle tree,
slots, expressions and narrative rules without importing the compiler.
Stage 1 emits the canonical products directly, without building runtime plans.
The derived execution plan types in `runtime/plans.py` belong only to Stage 3
and are not serialized.
Neither the complete CDA model nor its formal validation evidence crosses the
handoff. Reference tests pin the reviewed canonical product digests and deterministic
XML, assignment and verification-evidence digests, and verify authored cases
with independent formal dataset and CDA validation.

Formal verification, assertions, XSD and Schematron remain Stage 1's responsibility.

## Validation ownership

- Stage 1 checks manifest integrity, source parity, reviewed mapping rules and formal dataset/CDA evidence. Its mapping-only fixture uses authored normalized records with the same runtime construction code.
- Stage 2 checks explicitly authored site mappings, aliases, requirements and SQL files against the published constraints, with no source data or connection.
- Stage 3 consumes explicit paths (optionally resolved from a path-only config) and checks connectivity and input normalization separately. `check-input` and standalone `extract-source` do not load the construction template or check unrelated transport policy; `construct` takes normalized records directly and writes XML/evidence without operational state.
- Cross-stage integration exercises CSV and SQLite extraction/normalization and the normal runtime pipeline. The authored reference records are independent of construction and anchor the comparison.

The runtime traverses canonical particle objects directly with derived location
and occurrence indexes, rather than recreating the full owner model. Input
parsing, transform execution, datatype representation and completion are runtime
responsibilities. Shared code validates the declarative transform schema; site
input transforms cannot introduce target-specific CDA coded fallback decisions.

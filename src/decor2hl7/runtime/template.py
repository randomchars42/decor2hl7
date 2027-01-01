"""Index the canonical execution tree once, then reuse it for every record."""
from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping

from .plans import (
    BindingPlan, FieldBinding, FieldRule, StructureBinding, StructureSource,
    NarrativeLink, NarrativePlan, NarrativeSection, NarrativeSource,
    PreparedNode, TreePlan, PreparedTemplate,
)
from ..i18n import message as _msg
from ..lib.handoff import dataset_index, input_index
from ..lib.execution_template import check_template, occurrence_alignments
from ..lib.tree import Location


def read_template(definition: Mapping[str, Any], value: Mapping[str, Any], index: Mapping[str, Any] | None = None) -> PreparedTemplate:
    """Derive execution indexes, not a second serialized representation."""
    try:
        check_template(definition, value)
        return _prepare(definition, value, index if index is not None else input_index(definition))
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        raise ValueError(_msg("ui.template_invalid", error=error)) from error


def _prepare(definition: Mapping[str, Any], value: Mapping[str, Any], index: Mapping[str, Any]) -> PreparedTemplate:
    fields = index["fields"]
    _, chains = dataset_index(definition)
    targets: dict[str, Any] = {}
    for name, slot in value["slots"].items():
        site = definition["site_values"].get(slot.get("site"), {})
        targets[name] = {
            **{key: item for key, item in slot.items() if key != "site"},
            **{key: item for key, item in site.items() if key != "channel"},
            "locations": [],
        }

    sources = expression_sources(value, fields)
    tree = read_tree(value, targets, {**definition["domains"], **value["domains"]})
    bindings = read_bindings(value, fields, sources, targets, occurrence_alignments(definition, value),
                             {name: req["channel"] for name, req in definition["site_values"].items()})
    narratives = read_narratives(value["narratives"], sources, chains, bindings.structures)
    return PreparedTemplate(bindings, tree, narratives)


def expression_sources(value: Mapping[str, Any], fields: Mapping[str, Any]) -> dict[str, StructureSource]:
    return {
        name: StructureSource(row["field"], fields[row["field"]], row.get("transform"))
        for name, row in value["expressions"].items()
    }


def read_tree(
    value: Mapping[str, Any], targets: dict[str, Any], domains: Mapping[str, Any],
) -> TreePlan:
    """Derive physical indexes from canonical particles and slot definitions."""
    def location(row: Mapping[str, Any]) -> Location:
        return tuple(map(int, row["id"].split(".")))

    def writes(row: Mapping[str, Any]) -> list[str]:
        for name in row.get("slots", []):
            targets[name]["locations"].append(row["id"])
        return list(row.get("writes", row.get("slots", [])))

    nodes: dict[Location, PreparedNode] = {}
    repeat_sources: dict[Location, tuple[tuple[str, int | None], ...]] = {}
    roles: list[tuple[Location, str, Mapping[str, Any]]] = []

    def particle(row: Mapping[str, Any]) -> dict[str, Any]:
        here = location(row)
        minimum, maximum = row["occurs"]
        raw = {key: row[key] for key in ("name", "kind", "datatype", "mandatory", "conformance",
                         "transparent_inline", "fixed_text", "xsi_type", "unit", "properties") if key in row}
        raw.update(min=minimum, max=maximum, targets=writes(row))
        fixed = row.get("fixed_attributes", {})
        attributes = []
        attribute_qnames = []
        subtree = set(raw["targets"])
        for attr in row.get("attributes", []):
            attribute = {key: attr[key] for key in ("name", "value", "optional", "conditional_fixed") if key in attr}
            qname = attr.get("qname", attr["name"])
            attribute_qnames.append(qname)
            if qname in fixed and "value" not in attribute:
                attribute["value"] = fixed[qname]
            attribute["targets"] = writes(attr)
            subtree.update(attribute["targets"])
            attributes.append(attribute)
        if attributes:
            raw["attributes"] = attributes
        ordered = tuple((location(child)[-1], particle(child)) for child in row.get("children", []))
        if ordered:
            # The particle list remains in physical source order while the
            # renderer uses the declared XML order, including choice branches.
            raw["children"] = [child for _, child in sorted(ordered)]
        for index, _ in ordered:
            subtree.update(nodes[(*here, index)].subtree_targets)
        representation = targets.get(str(row.get("representation") or ""))
        rep = (representation or {}).get("value_representation") or {}
        represented = frozenset(str(name) for name in (
            list(rep.get("attributes", [])) + [rep.get("attribute"), rep.get("scalar_attribute")]
        ) if name)
        nodes[here] = PreparedNode(
            ordered, frozenset(subtree), row.get("qname", row["name"]),
            row.get("diagnostic", row["name"]), tuple(attribute_qnames),
            tuple(fixed.items()), representation, represented, row.get("fixed_code"),
            row.get("assertion_context", False),
        )
        if row.get("repeat_sources"):
            repeat_sources[here] = tuple(tuple(item) for item in row["repeat_sources"])
        for role in row.get("roles", []):
            roles.append((here, role["role"], targets.get(role.get("slot"), {})))
        return raw

    document = particle(value["document"])
    target_locations = {}
    for name, target in targets.items():
        locations = sorted(tuple(map(int, key.split("."))) for key in target["locations"])
        target_locations[name] = tuple(locations)
        target["locations"] = [".".join(map(str, parts)) for parts in locations]
    return TreePlan(
        [document], targets, domains,
        nodes, target_locations, repeat_sources, tuple(value["namespaces"].items()),
        tuple((name, target["system_value"]) for name, target in targets.items() if target.get("system_value") and target.get("writable") and len(target["locations"]) == 1),
        tuple(sorted(roles, key=lambda role: role[0])),
        tuple((tuple(names), tuple(tuple(rule) for rule in rules)) for names, rules in value["companions"]),
        frozenset(value["replacement"]) if value["replacement"] is not None else None,
    )

def read_bindings(
    value: Mapping[str, Any], fields: Mapping[str, Any], sources: Mapping[str, StructureSource],
    targets: Mapping[str, Any], alignments: list[tuple[list[int] | None, int] | None],
    requirements: Mapping[str, str],
) -> BindingPlan:
    """Index canonical scalar and compound assignment rules."""
    field_rules: dict[str, list[FieldRule]] = defaultdict(list)
    for rule, alignment in zip(value["assignments"], alignments, strict=True):
        expr = sources[rule["expression"]]
        positions, depth = alignment if alignment is not None else (None, 0)
        field_rules[expr.path].append(FieldRule(
            rule["slot"], targets[rule["slot"]], expr.transform, rule["mode"],
            rule.get("guard", ""), positions, depth,
        ))
    structures = []
    for rule in value["structures"]:
        kind = rule["type"]
        if kind == "for_each":
            continue
        branches = rule.get("branches", [])
        rule_sources = tuple(sources[key] for key in (
            [branch["expression"] for branch in branches] if kind == "repeat_by_discriminator" else rule["sources"]
        ))
        structures.append(StructureBinding(
            kind, rule["id"], rule["options"], rule["slot"], rule_sources,
            tuple(branch["constants"] for branch in branches), rule.get("depth", 0),
        ))
    return BindingPlan(
        tuple(FieldBinding(path, fields[path], tuple(rules)) for path, rules in field_rules.items()),
        tuple(structures), targets, value["defaults"], value["null_flavor"], requirements,
    )


def read_narratives(
    narrative: Mapping[str, Any], sources: Mapping[str, StructureSource],
    chains: Mapping[str, tuple[str, ...]], structures: tuple[StructureBinding, ...],
) -> NarrativePlan:
    """Index canonical section and narrative rules."""
    sections = tuple(NarrativeSection(narrative_target=name, **row) for name, row in narrative["sections"].items())
    section_ids = {section.narrative_target: index for index, section in enumerate(sections)}
    narrative_sources = []
    for row in narrative["sources"]:
        expr = sources[row["expression"]]
        section_id = section_ids[row["section"]]
        chain = chains[expr.path]
        indices = tuple(row["section_indices"]) if row["section_indices"] is not None else None
        used = frozenset(index for index in indices or () if index is not None)
        local = tuple(item for index, item in enumerate(chain) if index not in used) if indices is not None else chain[sections[section_id].depth:]
        options = {key: item for key, item in row.items() if key not in {"expression", "section", "section_indices"}}
        narrative_sources.append(NarrativeSource(
            source=expr.path, field=expr.field, transform=expr.transform, section_id=section_id,
            source_depth=len(chain), section_indices=indices, used_indices=used, local_repeat_chain=local, **options,
        ))
    coalesces = {
        rule.rule_id: (str(rule.rule.get("policy") or "equal_or_error"), rule.sources)
        for rule in structures if rule.kind == "coalesce" and any(src.coalesce == rule.rule_id for src in narrative_sources)
    }
    return NarrativePlan(
        sections, {name: (section_ids[section], depth) for name, (section, depth) in narrative["activation"].items()},
        tuple(narrative_sources), coalesces,
        tuple(NarrativeLink(**{**row, "owner_targets": frozenset(row["owner_targets"])}) for row in narrative["links"]),
    )

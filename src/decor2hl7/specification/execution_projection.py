"""Project admitted specification models onto the input and renderer contracts.

Only execution properties cross the stage boundary. Physical particle and
attribute order is preserved for the prepared tree and diagnostic locations.
"""
from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from ..cda.plans import PreparedNode
from ..cda.tree import has_required_content
from ..cda.plans import PreparedTemplate
from ..cda.tree import Location


def _select(value: Mapping[str, Any], keys: str) -> dict[str, Any]:
    return {key: value[key] for key in keys.split() if key in value}


def _field(field: Mapping[str, Any]) -> dict[str, Any]:
    result = _select(field, (
        "name concept type parent required repeat repeat_chain precision "
        "unit units min_value accepted_values"
    ))
    if "logical_domain" in field:
        result["logical_domain"] = _select(field["logical_domain"], "options")
    if "formal_terminology" in field:
        result["formal_terminology"] = _select(field["formal_terminology"], "status complete")
    if "coded_domain" in field:
        result["coded_domain"] = _select(field["coded_domain"], "status")
    return result


def input_constraints(model: Mapping[str, Any]) -> dict[str, Any]:
    """Definitions needed for source mapping, normalization and occurrences."""
    return {
        "meta": _select(model.get("meta", {}), "dataset_id transaction_id transaction_effective_date"),
        "fields": {path: _field(field) for path, field in model.get("fields", {}).items()},
        "groups": {
            path: _select(group, "parent min")
            for path, group in model.get("groups", {}).items()
        },
    }


def placeholder_constraints(cda: Mapping[str, Any]) -> dict[str, Any]:
    """Physical value slots (including site-fillable slots) and coding domains."""
    targets = cda.get("targets", {})
    terminology_keys = {
        key for target in targets.values()
        for key in target.get("required_binding_constraints", [])
    }
    return {
        "targets": {
            name: _select(target, (
                "path datatype locations logical_types renderable writable "
                "value_representation fixed permits_null_flavor "
                "required_binding_constraints null_flavor_exceptions properties "
                "system_value narrative_link"
            ))
            for name, target in targets.items()
        },
        "terminology_constraints": {
            key: _select(binding, "resolved members")
            for key, binding in cda.get("terminology_constraints", {}).items()
            if key in terminology_keys
        },
    }


def _particle(node: Mapping[str, Any], names: set[str]) -> dict[str, Any]:
    result = _select(node, (
        "kind name datatype min max mandatory conformance transparent_inline "
        "fixed_text xsi_type unit properties"
    ))
    if "origin" in node:
        result["origin"] = _select(node["origin"], "path")
    if "path" in node:
        result["path"] = node["path"]
    result["targets"] = [name for name in node.get("targets", []) if name in names]
    if "attributes" in node:
        result["attributes"] = [
            {
                **_select(attribute, "name value optional conditional_fixed"),
                "targets": [name for name in attribute.get("targets", []) if name in names],
            }
            for attribute in node["attributes"]
        ]
    return result


def project_template(
    template: PreparedTemplate, site_requirements: Mapping[str, str],
) -> PreparedTemplate:
    """Keep only slots and particles the reviewed execution can actually use."""
    binding, tree, narrative = template.bindings, template.tree, template.narratives
    targets = binding.targets
    explicit = {
        rule.name for field in binding.fields for rule in field.rules if not rule.problem
    }
    for structure in binding.structures:
        explicit.add(structure.target_name)
        for constants in structure.branch_constants:
            explicit.update(constants)
    # Quantity intervals produce physical low/high assignments before narratives.
    for name in tuple(explicit):
        representation = targets[name].get("value_representation") or {}
        range_targets = representation.get("range_targets")
        if isinstance(range_targets, Mapping) and set(range_targets) == {"low", "high"}:
            explicit.update(str(value) for value in range_targets.values())

    activation = {
        name: value for name, value in narrative.activation_targets.items() if name in explicit
    }
    sources = tuple(
        source for source in narrative.sources
        if source.activate or source.target_name in explicit
    )
    section_ids = sorted(
        {section_id for section_id, _ in activation.values()}
        | {source.section_id for source in sources if source.activate}
    )
    section_indices = {section_id: index for index, section_id in enumerate(section_ids)}
    sections = tuple(narrative.sections[index] for index in section_ids)
    sources = tuple(
        replace(source, section_id=section_indices[source.section_id])
        for source in sources if source.section_id in section_indices
    )
    narrative = replace(
        narrative, sections=sections, sources=sources,
        activation_targets={
            name: (section_indices[section_id], depth)
            for name, (section_id, depth) in activation.items()
        },
        coalesces={
            name: rule for name, rule in narrative.coalesces.items()
            if any(source.coalesce == name for source in sources)
        },
    )

    names = explicit | set(site_requirements) | {name for name, _ in tree.system_targets}
    # The renderer completes originalText before section narratives, then adds
    # occurrence-local narrative links. Preserve exactly those dependencies.
    companions = []
    for parents, rules in tree.companions:
        selected = tuple(name for name in parents if name in names)
        if selected:
            companions.append((selected, rules))
            names.update(name for name, _ in rules)
    for section in sections:
        if section.narrative_target:
            names.add(section.narrative_target)
            if section.title_target:
                names.add(section.title_target)
    links = []
    for link in narrative.links:
        owners = link.owner_targets & names
        if owners:
            links.append(replace(link, owner_targets=owners))
            names.update((link.reference_name, link.section_name))
    narrative = replace(narrative, links=tuple(links))
    names.update(binding.target_defaults)

    # Overestimate activation (even fallbacks and generated identifiers) so
    # no optional particle reachable for any record is accidentally removed.
    active = {
        location[:depth]
        for location in (
            [location for name in names for location in tree.target_locations.get(name, ())]
            + [location for location, _, _ in tree.physical_roles]
        )
        for depth in range(1, len(location) + 1)
    }
    nodes: dict[Location, PreparedNode] = {}
    representation_names = {id(target): name for name, target in targets.items()}
    construction: set[str] = set()

    def particle(node: Mapping[str, Any], location: Location, *, forced: bool = False) -> dict[str, Any]:
        prepared = tree.nodes[location]
        kind = node.get("kind")
        # A choice is visited whenever its owner exists, and may select an
        # alternative to satisfy its minimum even in the absence of assignments.
        reachable = (
            forced or kind == "choice" or has_required_content(node)
            or (kind in {"include", "template", "datatype_choice"} and node.get("transparent_inline"))
            or location in active or bool(prepared.subtree_targets & names)
        )
        if not reachable:
            # Leave the inactive particle's source index intact for diagnostics
            # and choice ordering, but discard its entire unused expansion.
            result = _select(node, "kind name min max mandatory conformance")
            nodes[location] = replace(
                prepared, ordered_children=(), subtree_targets=frozenset(),
                attribute_qnames=(), fixed_attributes=(), representation_target=None,
                represented_attributes=frozenset(), fixed_code=None, assertion_context=False,
            )
            return result
        result = _particle(node, names)
        children = [
            particle(child, location + (index,), forced=kind == "choice")
            for index, child in enumerate(node.get("children", []))
        ]
        if "children" in node:
            result["children"] = children
        if prepared.representation_target:
            construction.add(representation_names[id(prepared.representation_target)])
        nodes[location] = replace(
            prepared,
            ordered_children=tuple((index, children[index]) for index, _ in prepared.ordered_children),
            subtree_targets=prepared.subtree_targets & names,
        )
        return result

    document = [
        particle(node, (index,), forced=True)
        for index, node in enumerate(tree.cda["document"])
    ]
    for _, _, target in tree.physical_roles:
        if target:
            construction.add(representation_names[id(target)])
    retained = names | construction
    projected_targets = {name: target for name, target in targets.items() if name in retained}
    binding = replace(binding, targets=projected_targets)
    tree = replace(
        tree, cda={**tree.cda, "document": document, "targets": projected_targets},
        nodes=nodes,
        target_locations={name: locations for name, locations in tree.target_locations.items() if name in retained},
        repeat_sources={
            location: retained_rules
            for location, rules in tree.repeat_sources.items() if location in nodes
            if (retained_rules := tuple(rule for rule in rules if rule[0] in names))
        },
        companions=tuple(companions),
    )
    return PreparedTemplate(binding, tree, narrative)

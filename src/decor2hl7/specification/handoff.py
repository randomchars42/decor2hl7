"""Compile canonical input and execution contracts from admitted specification decisions."""
from __future__ import annotations

from typing import Any, Mapping

from ..lib.template import PreparedTemplate
from ..lib.template import ValueRepresentationKind
from ..lib.tree import Location
from .tree import parse_location
from ..lib.domain import admitted_logical_values
from ..lib.handoff import check_input_definition, dataset_index
from ..lib.execution_template import check_template, occurrence_alignments
from ..lib.io import json_digest
from .bindings import compile_bindings, site_requirement_targets, structure_rules
from .execution_projection import placeholder_constraints, project_template
from .narrative import compile_narratives
from .tree import compile_tree


def _pick(value: Mapping[str, Any], names: str) -> dict[str, Any]:
    return {key: value[key] for key in names.split() if key in value}


def _location(location: Location) -> str:
    return ".".join(map(str, location))


def _input_dataset(model: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    dataset: dict[str, Any] = {}
    domains: dict[str, Any] = {}
    domain_index: dict[str, str] = {}
    source_nodes = {**model.get("groups", {}), **model.get("fields", {})}
    groups = model.get("groups", {})
    fields = model.get("fields", {})
    # Parents must be present in the owner model; no guessing a hierarchy.
    for path, source in sorted(source_nodes.items(), key=lambda item: item[0].count(".")):
        parent, _, name = path.rpartition(".")
        if (source.get("parent") or "") != parent or (parent and parent not in groups):
            raise ValueError(f"{path}: inconsistent compiled dataset parent")
        cursor = dataset
        for part in parent.split(".") if parent else []:
            cursor = cursor[part]["children"]
        minimum, maximum = source["min"], source["max"]
        row: dict[str, Any] = {"occurs": [minimum, maximum]}
        if source.get("name"):
            row["label"] = source["name"]
        if "required" in source and bool(source["required"]) != bool(minimum):
            row["required_value"] = bool(source["required"])
        if path in groups:
            if path in fields:
                raise ValueError(f"{path}: dataset field/group collision")
            row["children"] = {}
        else:
            row.update(_pick(source, "type precision unit units min_value"))
            accepted = source.get("accepted_values", {})
            formal = source.get("formal_terminology", {})
            coded = source.get("coded_domain", {})
            # Keep admitted logical-only choices distinct from formally coded
            # members. The full owner evidence and rejected choices stay in S1.
            logical_only = sorted(set(admitted_logical_values(source)) - set(accepted))
            if accepted or logical_only or formal.get("status") or coded.get("status"):
                domain = {"accepted": accepted, "logical_only": logical_only,
                          "formal": _pick(formal, "status complete value_sets"),
                          "coded": _pick(coded, "status")}
                key = domain_index.setdefault(json_digest(domain), f"dataset:{len(domains) + 1}")
                domains.setdefault(key, domain)
                row["domain"] = key
        cursor[name] = row
    return dataset, domains


def compile_handoff(
    release: Mapping[str, Any], transaction: Mapping[str, Any], model: Mapping[str, Any],
    cda: Mapping[str, Any], mapping: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Produce canonical, JSON-only input and execution contract objects."""
    requirements = {
        name: channel for channel in ("values", "fallback_if_active")
        for name in sorted(site_requirement_targets(cda, mapping, channels={channel}))
    }
    prepared = project_template(PreparedTemplate(
        compile_bindings(model, cda, mapping), compile_tree(cda), compile_narratives(model, cda, mapping),
    ), requirements)
    dataset, domains = _input_dataset(model)
    binding, tree, narratives = prepared.bindings, prepared.tree, prepared.narratives
    projected = placeholder_constraints(tree.targets, tree.domains)
    physical_slots = projected["targets"]
    target_domains = projected["terminology_constraints"]
    site_values: dict[str, Any] = {}
    slots: dict[str, Any] = {}
    site_keys = set("datatype logical_types value_representation fixed permits_null_flavor required_binding_constraints null_flavor_exceptions properties".split())
    for name, metadata in physical_slots.items():
        row = {key: value for key, value in metadata.items() if key != "locations"}
        if name in requirements:
            site_values[name] = {
                "channel": requirements[name],
                **{key: row.pop(key) for key in tuple(row) if key in site_keys},
            }
            if not row.get("writable") or len(metadata.get("locations", [])) != 1:
                raise ValueError(f"{name}: site value must have one writable placement")
            row["site"] = name
        slots[name] = row
    shared = {key for definition in site_values.values() for key in definition.get("required_binding_constraints", [])}
    for key in sorted(shared):
        domains[key] = target_domains.pop(key)
    identifier_targets = {
        rule.name for field in binding.fields for rule in field.rules if rule.mode != "presence"
    }
    for structure in binding.structures:
        identifier_targets.add(structure.target_name)
        for constants in structure.branch_constants:
            identifier_targets.update(constants)
    identifier_roots = sorted(
        name for name in identifier_targets
        if (binding.targets[name].get("value_representation") or {}).get("kind") == ValueRepresentationKind.IDENTIFIER.value
        and not (binding.targets[name].get("fixed") or {}).get("root")
    )
    definition = {
        "specification": {"release": _pick(release, "key date"), "transaction": _pick(transaction, "key id effective_date"),
                          "dataset_id": model.get("meta", {}).get("dataset_id")},
        "dataset": dataset, "domains": domains, "site_values": site_values, "identifier_roots": identifier_roots,
    }
    check_input_definition(definition)
    _, repeats = dataset_index(definition)
    for name, field in model.get("fields", {}).items():
        if tuple(field.get("repeat_chain", [])) != repeats[name]:
            raise ValueError(f"{name}: compiled repeat chain differs from dataset hierarchy")

    # One physical placement per node/attribute and one definition per logical
    # slot. Some system/representation slots have several physical placements.
    placements: dict[Location, list[str]] = {}
    for name, locations in tree.target_locations.items():
        for location in locations:
            placements.setdefault(location, []).append(name)
    target_names = {id(target): name for name, target in binding.targets.items()}
    roles: dict[Location, list[dict[str, Any]]] = {}
    for location, role, target in tree.physical_roles:
        row = {"role": role}
        if target:
            row["slot"] = target_names[id(target)]
        roles.setdefault(location, []).append(row)
    # Named system assignments are separate from physical system roles.
    for name, role in tree.system_targets:
        slots[name]["system_value"] = role

    def particle(raw: Mapping[str, Any], location: Location) -> dict[str, Any]:
        plan = tree.nodes[location]
        row = {"id": _location(location), "name": raw.get("name", ""), "kind": raw.get("kind", "element"),
               "occurs": [raw.get("min") or 0, raw.get("max")]}
        row.update(_pick(raw, "datatype mandatory conformance transparent_inline fixed_text xsi_type unit properties"))
        if plan.qname != row["name"]:
            row["qname"] = plan.qname
        if plan.identity != row["name"]:
            row["diagnostic"] = plan.identity
        if location in placements:
            row["slots"] = placements[location]
        actual = list(raw.get("targets", []))
        if actual != row.get("slots", []):
            row["writes"] = actual
        if plan.fixed_attributes:
            row["fixed_attributes"] = dict(plan.fixed_attributes)
        if plan.fixed_code:
            row["fixed_code"] = plan.fixed_code
        if plan.representation_target:
            row["representation"] = target_names[id(plan.representation_target)]
        if plan.assertion_context:
            row["assertion_context"] = True
        if location in tree.repeat_sources:
            row["repeat_sources"] = [list(item) for item in tree.repeat_sources[location]]
        if location in roles:
            row["roles"] = roles[location]
        attributes = []
        for index, attribute in enumerate(raw.get("attributes", [])):
            at = (*location, 100000 + index)
            item = {"id": _location(at), **_pick(attribute, "name value optional conditional_fixed")}
            if index < len(plan.attribute_qnames) and plan.attribute_qnames[index] != item["name"]:
                item["qname"] = plan.attribute_qnames[index]
            if at in placements:
                item["slots"] = placements[at]
            actual = list(attribute.get("targets", []))
            if actual != item.get("slots", []):
                item["writes"] = actual
            if item.get("qname", item["name"]) in row.get("fixed_attributes", {}):
                if item.get("value") == row["fixed_attributes"][item.get("qname", item["name"])]:
                    item.pop("value", None)
            attributes.append(item)
        if attributes:
            row["attributes"] = attributes
        if plan.ordered_children:
            row["children"] = [particle(child, (*location, index)) for index, child in plan.ordered_children]
        return row

    if len(tree.document) != 1:
        raise ValueError("a CDA execution template needs one root")
    document = particle(tree.document[0], (0,))
    def check_placements(node: Mapping[str, Any]) -> set[str]:
        present = {node["id"], *(attribute["id"] for attribute in node.get("attributes", []))}
        for child in node.get("children", []):
            present.update(check_placements(child))
        return present

    present_locations = check_placements(document)
    for name, targets in tree.target_locations.items():
        if slots[name].get("writable") and any(_location(target) not in present_locations for target in targets):
            raise ValueError(f"{name}: writable slot has a discarded physical location")
    expressions: dict[str, Any] = {}
    expression_index: dict[str, str] = {}

    def expression(path: str, transform: Mapping[str, Any] | None) -> str:
        row: dict[str, Any] = {"field": path}
        if transform is not None and transform != {"type": "identity"}:
            row["transform"] = transform
        key = expression_index.setdefault(json_digest(row), f"e{len(expressions) + 1}")
        expressions.setdefault(key, row)
        return key

    assignments = []
    expected_alignments = []
    for field in binding.fields:
        for rule in field.rules:
            if rule.problem:
                raise ValueError(rule.problem)
            row = {"slot": rule.name, "expression": expression(field.path, rule.transform),
                   "mode": rule.mode or "assign"}
            if rule.active_if:
                row["guard"] = rule.active_if
            expected_alignments.append(None if rule.mode == "presence" else (rule.repeat_positions, rule.target_depth))
            assignments.append(row)
    structures = []
    for loop_rule in structure_rules(mapping):
        if loop_rule.get("type") != "for_each":
            continue
        anchor = cda["targets"][loop_rule["target_repeat"]]["locations"]
        if len(anchor) != 1 or parse_location(anchor[0]) is None:
            raise ValueError("unresolved for_each location")
        structures.append({"id": loop_rule["id"], "type": "for_each", "group": loop_rule["source_group"], "location": anchor[0]})
    for structure in binding.structures:
        options = dict(structure.rule)
        # The owner discriminator evidence stays with the specification. Only
        # the executable slot is needed after admission.
        if "discriminator" in options:
            options["discriminator"] = {"target": options["discriminator"]["target"]}
        row = {"id": structure.rule_id, "type": structure.kind, "slot": structure.target_name, "options": options}
        if structure.kind == "repeat_by_discriminator":
            row["depth"] = structure.repeat_depth
            row["branches"] = [{"expression": expression(source.path, source.transform), "constants": constants}
                               for source, constants in zip(structure.sources, structure.branch_constants, strict=True)]
        else:
            row["sources"] = [expression(source.path, source.transform) for source in structure.sources]
        structures.append(row)
    sections = {section.narrative_target: {key: value for key, value in vars(section).items() if key != "narrative_target"}
                for section in narratives.sections}
    narrative_sources = []
    for source in narratives.sources:
        row = {key: value for key, value in vars(source).items()
               if key not in {"source", "field", "transform", "section_id", "source_depth", "used_indices", "local_repeat_chain"}}
        row.update(expression=expression(source.source, source.transform),
                   section=narratives.sections[source.section_id].narrative_target)
        chain = repeats[source.source]
        used = frozenset(i for i in source.section_indices or () if i is not None)
        depth = narratives.sections[source.section_id].depth
        local = tuple(item for i, item in enumerate(chain) if i not in used) if source.section_indices is not None else chain[depth:]
        if (len(chain), used, local) != (source.source_depth, source.used_indices, source.local_repeat_chain):
            raise ValueError("narrative scope cannot be derived from the dataset hierarchy")
        narrative_sources.append(row)
    template = {
        "document": document, "namespaces": dict(tree.namespaces), "slots": slots, "domains": target_domains,
        "expressions": expressions, "assignments": assignments, "structures": structures,
        "null_flavor": binding.required_null_flavor, "defaults": binding.target_defaults,
        "narratives": {"sections": sections, "sources": narrative_sources,
                       "links": [{**vars(link), "owner_targets": sorted(link.owner_targets)} for link in narratives.links],
                       "activation": {name: [narratives.sections[section].narrative_target, depth]
                                      for name, (section, depth) in narratives.activation_targets.items()}},
        "companions": [[list(names), [list(rule) for rule in rules]] for names, rules in tree.companions],
        "replacement": sorted(tree.replacement_following_names) if tree.replacement_following_names is not None else None,
    }
    # Force the exact JSON representation across the boundary, including tuples
    # whose in-memory form is only an implementation detail of the compiler.
    import json
    definition, template = json.loads(json.dumps([definition, template], allow_nan=False))
    check_template(definition, template)
    if occurrence_alignments(definition, template) != expected_alignments:
        raise ValueError("compiled alignment cannot be derived from the canonical handoff")
    return definition, template

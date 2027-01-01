"""Shared checks of the canonical executable template; no workflow code."""
from __future__ import annotations
from typing import Any, Mapping
from .handoff import shape, array, object_at, occurs, reference, dataset_index, check_input_definition, TEMPLATE, FIELD_MODES, STRUCTURE_TYPES
from .transforms import validate_transform

def occurrence_alignments(definition: Mapping[str, Any], template: Mapping[str, Any]) -> list[tuple[list[int] | None, int] | None]:
    """Derive prepared scalar alignment from explicit for_each and tree scopes.

    No alignment is inferred between independent repetitions. An unmatched
    chain is represented as unresolved; admission remains Stage 1's concern.
    """
    _, chains = dataset_index(definition)
    anchors = {rule["group"]: rule["location"] for rule in template["structures"] if rule["type"] == "for_each"}
    scopes: dict[str, dict[int, str]] = {}

    def visit(node: Mapping[str, Any]) -> None:
        for name, depth in node.get("repeat_sources", []):
            if depth is not None:
                scope = scopes.setdefault(name, {})
                if depth in scope and scope[depth] != node["id"]:
                    raise ValueError(f"{name}: ambiguous repeat scope")
                scope[depth] = node["id"]
        for child in node.get("children", []):
            visit(child)

    visit(template["document"])
    result: list[tuple[list[int] | None, int] | None] = []
    for rule in template["assignments"]:
        if rule["mode"] == "presence":
            result.append(None)
            continue
        scope = scopes.get(rule["slot"], {})
        if set(scope) != set(range(len(scope))):
            raise ValueError(f"{rule['slot']}: incomplete repeat scope")
        chain = chains[template["expressions"][rule["expression"]]["field"]]
        positions: list[int] = []
        for group in chain:
            matches = [index for index, location in scope.items() if location == anchors.get(group)]
            if len(matches) != 1:
                break
            positions.append(matches[0])
        aligned = len(positions) == len(chain) and positions == sorted(set(positions))
        result.append((positions if aligned else None, len(scope)))
    return result


def check_template(definition: Mapping[str, Any], value: Any) -> None:
    """Check canonical references and operation shapes, not clinical validity."""
    check_input_definition(definition)
    nodes, repeats = dataset_index(definition)
    fields = {name for name, row in nodes.items() if "type" in row}
    template = shape(value, TEMPLATE, "document namespaces slots domains expressions assignments structures defaults null_flavor narratives companions replacement")
    slots = object_at(template["slots"], "slots")
    site_values = object_at(definition["site_values"], "site_values")
    target_domains = object_at(template["domains"], "template domains")
    input_domains = object_at(definition["domains"], "input domains")
    if target_domains.keys() & input_domains.keys():
        raise ValueError("a domain must be defined in only one file")
    domains = {**target_domains, **input_domains}
    for name, slot in slots.items():
        row = object_at(slot, name)
        site_constraints = {}
        if "site" in row:
            reference(row["site"], site_values, name)
            if row["site"] != name or not row.get("writable"):
                raise ValueError(f"{name}: site value needs its declared writable slot")
            site_constraints = site_values[row["site"]]
            if set(row) & set(site_constraints):
                raise ValueError(f"{name}: duplicate site constraint")
        for binding in (*row.get("required_binding_constraints", []), *site_constraints.get("required_binding_constraints", [])):
            reference(binding, domains, name)
        if "locations" in row:
            raise ValueError(f"{name}: slot locations belong to the document tree")

    locations: dict[str, Mapping[str, Any]] = {}
    placed: set[str] = set()
    site_placements: set[str] = set()

    def placement(row: Mapping[str, Any]) -> None:
        identity = row.get("id")
        if not isinstance(identity, str) or not identity or identity in locations:
            raise ValueError(f"invalid or duplicate document location {identity!r}")
        locations[identity] = row
        for name in array(row.get("slots", []), identity):
            reference(name, slots, identity)
            placed.add(name)
            if name in site_values:
                if name in site_placements:
                    raise ValueError(f"{name}: ambiguous site placement")
                site_placements.add(name)
        for name in array(row.get("writes", row.get("slots", [])), identity):
            reference(name, slots, identity)

    def walk(node: Any, parent: str = "") -> None:
        row = shape(node, "node", "id name kind occurs", "slots writes attributes children datatype mandatory conformance transparent_inline fixed_text xsi_type unit properties qname diagnostic fixed_attributes fixed_code representation assertion_context repeat_sources roles complex")
        identity = row["id"]
        if not isinstance(identity, str) or (not parent and identity != "0") or (
            parent and (identity.rpartition(".")[0] != parent or not identity.rpartition(".")[2].isdigit()
                        or str(int(identity.rpartition(".")[2])) != identity.rpartition(".")[2]
                        or int(identity.rpartition(".")[2]) >= 100000)
        ):
            raise ValueError(f"invalid physical location {identity!r}")
        placement(row)
        occurs(row["occurs"], str(row["id"]))
        if "representation" in row:
            reference(row["representation"], slots, str(row["id"]))
        for index, attr in enumerate(array(row.get("attributes", []), "attributes")):
            placement(shape(attr, "attribute", "id name", "slots writes qname value optional conditional_fixed"))
            if attr["id"] != f"{identity}.{100000 + index}":
                raise ValueError("invalid attribute location")
        for name, depth in array(row.get("repeat_sources", []), "repeat_sources"):
            reference(name, slots, "repeat source")
            if depth is not None and (type(depth) is not int or depth < 0):
                raise ValueError("invalid repeat dimension")
        for role in array(row.get("roles", []), "roles"):
            role_row = shape(role, "role", "role", "slot")
            if "slot" in role_row:
                reference(role_row["slot"], slots, "role")
        children = array(row.get("children", []), "children")
        for child in children:
            walk(child, identity)
        if row["kind"] == "choice" and {child["id"] for child in children} != {f"{identity}.{i}" for i in range(len(children))}:
            raise ValueError(f"{identity}: incomplete choice alternatives")

    walk(template["document"])
    if placed != set(slots):
        raise ValueError(f"unplaced slots: {sorted(set(slots) - placed)}")
    expressions = object_at(template["expressions"], "expressions")
    for name, raw in expressions.items():
        expr = shape(raw, name, "field", "transform")
        reference(expr["field"], fields, name)
        if "transform" in expr and (expr["transform"] is None or expr["transform"] == {"type": "identity"}):
            raise ValueError(f"{name}: omit identity transforms")
        errors = validate_transform(expr.get("transform"))
        if errors:
            raise ValueError(f"{name}: {errors}")
    for raw in array(template["assignments"], "assignments"):
        rule = shape(raw, "assignment", "slot expression mode", "guard")
        reference(rule["slot"], slots, "assignment slot")
        reference(rule["expression"], expressions, "assignment expression")
        if rule["mode"] not in FIELD_MODES:
            raise ValueError(f"unknown assignment mode {rule['mode']!r}")
        if (rule["mode"] == "if_active") != ("guard" in rule):
            raise ValueError("if_active requires exactly one guard")
        if "guard" in rule:
            reference(rule["guard"], slots, "guard")

    structures: set[str] = set()
    for raw in array(template["structures"], "structures"):
        rule = shape(raw, "structure", "id type", "slot sources options branches depth group location")
        if not isinstance(rule["id"], str) or rule["id"] in structures:
            raise ValueError("duplicate or invalid structural rule")
        structures.add(rule["id"])
        kind = rule["type"]
        if kind == "for_each":
            shape(rule, "for_each", "id type group location")
            reference(rule["group"], nodes, "for_each group")
            if "children" not in nodes[rule["group"]] or not repeats[rule["group"]] or repeats[rule["group"]][-1] != rule["group"]:
                raise ValueError("for_each requires a repeating dataset group")
            reference(rule["location"], locations, "for_each location")
            continue
        if kind not in STRUCTURE_TYPES:
            raise ValueError(f"unknown structural operation {kind!r}")
        reference(rule.get("slot"), slots, "structure slot")
        if kind == "repeat_by_discriminator":
            shape(rule, kind, "id type slot branches depth options")
            if type(rule["depth"]) is not int or rule["depth"] < 0:
                raise ValueError("invalid discriminator occurrence depth")
            options = shape(rule["options"], kind, "discriminator", "coalesce_existing_discriminator")
            discriminator = shape(options["discriminator"], "discriminator", "target")
            reference(discriminator["target"], slots, "discriminator target")
            branches = array(rule["branches"], "branches")
            if not branches:
                raise ValueError("empty discriminator branches")
            for branch in branches:
                item = shape(branch, "branch", "expression constants")
                reference(item["expression"], expressions, "branch expression")
                for name in object_at(item["constants"], "constants"):
                    reference(name, slots, "discriminator constant")
        else:
            shape(rule, kind, "id type slot sources options")
            option_keys = {"coalesce": "policy transform", "concatenate": "separator transform", "compose_coded": "null_flavor"}
            shape(rule["options"], kind, "", option_keys[kind])
            sources = array(rule["sources"], "structure sources")
            if len(sources) < 2 or (kind == "compose_coded" and len(sources) != 2):
                raise ValueError("invalid structure source count")
            for entry in sources:
                reference(entry, expressions, "structure source")
        errors = validate_transform(rule["options"].get("transform"))
        if errors:
            raise ValueError(f"structure transform: {errors}")

    occurrence_alignments(definition, template)

    if {slot.get("site") for slot in slots.values() if "site" in slot} != set(site_values):
        raise ValueError("site requirements and template slots disagree")
    for name in definition["identifier_roots"]:
        reference(name, slots, "identifier root")
    for name in object_at(template["defaults"], "defaults"):
        reference(name, slots, "default slot")
    narratives = shape(template["narratives"], "narratives", "sections sources links activation")
    sections = object_at(narratives["sections"], "sections")
    for name, section in sections.items():
        reference(name, slots, "narrative section")
        if section.get("title_target"):
            reference(section["title_target"], slots, "section title")
    for item in array(narratives["sources"], "narrative sources"):
        reference(item["expression"], expressions, "narrative source")
        reference(item["section"], sections, "narrative source section")
        reference(item["target_name"], slots, "narrative source target")
        if item.get("coalesce"):
            reference(item["coalesce"], structures, "narrative coalesce")
    for name, activation in object_at(narratives["activation"], "activation").items():
        reference(name, slots, "narrative activation")
        reference(activation[0], sections, "narrative activation section")
    for link in array(narratives["links"], "narrative links"):
        for name in (link["source_name"], link["reference_name"], link["section_name"], *link["owner_targets"]):
            reference(name, slots, "narrative link")
    for owners, companions in array(template["companions"], "companions"):
        for name in (*owners, *(name for name, _ in companions)):
            reference(name, slots, "companion")

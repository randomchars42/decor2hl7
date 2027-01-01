"""Prepare XML construction metadata from the reviewed physical CDA tree."""

from __future__ import annotations

from typing import Any, Mapping
from ..lib.tree import Location, element_location, local_name
from ..lib.template import PreparedNode, TreePlan
from ..lib.xmlnames import HL7, XSI


def parse_location(value: Any) -> Location | None:
    """Parse a compiled dotted tree location, returning ``None`` if invalid."""
    try:
        result = tuple(int(part) for part in str(value).split("."))
    except (TypeError, ValueError):
        return None
    return result or None


def document_index(
    cda: Mapping[str, Any],
) -> tuple[dict[Location, Mapping[str, Any]], dict[Location, Location]]:
    """Index compiled elements and attributes together with their parents."""
    nodes: dict[Location, Mapping[str, Any]] = {}
    parents: dict[Location, Location] = {}

    def walk(items: Any, prefix: Location = ()) -> None:
        if not isinstance(items, list):
            return
        for index, node in enumerate(items):
            if not isinstance(node, Mapping):
                continue
            here = prefix + (index,)
            nodes[here] = node
            if prefix:
                parents[here] = prefix
            attributes = node.get("attributes", [])
            if isinstance(attributes, list):
                for attribute_index, attribute in enumerate(attributes):
                    if not isinstance(attribute, Mapping):
                        continue
                    location = here + (100000 + attribute_index,)
                    nodes[location] = attribute
                    parents[location] = here
            walk(node.get("children", []), here)

    walk(cda.get("document", []))
    return nodes, parents


def _qname(name: str, namespace_uri: str | None = None) -> str:
    # ART-DECOR uses XPath-like predicates to distinguish sibling constraint
    # branches (for example ``hl7:id[1]`` or a coded qualifier).  The predicate
    # selects the effective constraint; it is never part of the XML QName.
    name = name.split("[", 1)[0]
    if namespace_uri:
        return f"{{{namespace_uri}}}{name.split(':', 1)[-1]}"
    if name.startswith(("hl7:", "cda:")):
        return f"{{{HL7}}}{name.split(':', 1)[1]}"
    if name.startswith("xsi:"):
        return f"{{{XSI}}}{name.split(':', 1)[1]}"
    if name.startswith("xml:"):
        return f"{{http://www.w3.org/XML/1998/namespace}}{name.split(':', 1)[1]}"
    return name


def _ordered_children(
    node: Mapping[str, Any],
) -> list[tuple[int, Mapping[str, Any]]]:
    """Return source indices in the separately compiled XML render order."""
    return sorted(
        enumerate(node.get("children", [])),
        key=lambda item: (int(item[1].get("render_order", item[0])), item[0]),
    )


def compile_tree(cda: Mapping[str, Any]) -> TreePlan:
    """Prepare physical navigation and construction rules at deployment compilation."""
    document = cda.get("document", [])
    if not document:
        raise ValueError("compiled CDA model contains no document element")
    targets = cda.get("targets", {})
    nodes: dict[Location, PreparedNode] = {}
    target_locations: dict[str, tuple[Location, ...]] = {}
    repeat_sources: dict[Location, list[tuple[str, int | None]]] = {}
    repeated_locations: set[Location] = set()
    namespaces: set[tuple[str, str]] = set()
    system_targets: list[tuple[str, str]] = []
    physical_roles: list[tuple[Location, str, Mapping[str, Any]]] = []
    companions: list[tuple[tuple[str, ...], tuple[tuple[str, bool], ...]]] = []

    def collect_namespace(item: Mapping[str, Any]) -> None:
        prefix = str(item.get("namespace_prefix") or "")
        uri = str(item.get("namespace_uri") or "")
        if prefix and uri:
            namespaces.add((prefix, uri))

    def visit(node: Mapping[str, Any], location: Location) -> frozenset[str]:
        collect_namespace(node)
        maximum = node.get("max")
        if maximum is None or (isinstance(maximum, int) and maximum > 1):
            repeated_locations.add(location)
        attrs = node.get("attributes", [])
        names = tuple(str(name) for name in node.get("targets", []))
        subtree = set(names)
        attribute_qnames = tuple(
            _qname(str(attr.get("name") or ""), str(attr.get("namespace_uri") or "") or None)
            for attr in attrs
        )
        attribute_namespaces = {
            str(attr.get("name") or ""): str(attr.get("namespace_uri") or "")
            for attr in attrs
        }
        conditional_fixed = {
            str(attr.get("name") or "") for attr in attrs if attr.get("conditional_fixed")
        }
        fixed_attributes = tuple(
            (_qname(str(key), attribute_namespaces.get(str(key)) or None), str(value))
            for key, value in node.get("fixed", {}).items()
            if str(key) not in conditional_fixed and value is not None
        )
        for attr in attrs:
            collect_namespace(attr)
            subtree.update(str(name) for name in attr.get("targets", []))
        representation_target = next(
            (targets[name] for name in names if targets.get(name, {}).get("value_representation")),
            None,
        )
        representation = (representation_target or {}).get("value_representation", {})
        represented_attributes = frozenset(
            str(name) for name in (
                list(representation.get("attributes", []))
                + [representation.get("attribute"), representation.get("scalar_attribute")]
            ) if name
        )
        source = node.get("origin", {})
        identity = str(source.get("path") or node.get("name") or "CDA element")
        if source.get("template_id"):
            identity += f" [{source.get('template_id')}@{source.get('template_effective_date') or 'dynamic'}]"
        codes = node.get("codes") or []
        fixed_code = None
        if len(codes) == 1:
            fixed_code = {
                "code": codes[0].get("code"),
                **({"codeSystem": codes[0].get("code_system")} if codes[0].get("code_system") else {}),
                **({"displayName": codes[0].get("display_name")} if codes[0].get("display_name") else {}),
            }
        role = str(node.get("system_value") or "")
        if node.get("kind") == "element" and role:
            physical_roles.append((location, role, representation_target or {}))
        # Preserve source traversal order and select the first writable
        # unambiguous originalText companion exactly as the renderer did.
        companion_rules: list[tuple[str, bool]] = []
        for child in node.get("children", []):
            if child.get("content_role") != "coded_original_text":
                continue
            for child_name in child.get("targets", []):
                target = targets.get(str(child_name), {})
                if target.get("writable") and len(target.get("locations", [])) == 1:
                    companion_rules.append((
                        str(child_name), bool(child.get("mandatory") or int(child.get("min") or 0) >= 1),
                    ))
                    break
        if companion_rules:
            companions.append((names, tuple(companion_rules)))
        for index, child in enumerate(node.get("children", [])):
            subtree.update(visit(child, location + (index,)))
        nodes[location] = PreparedNode(
            tuple(_ordered_children(node)), frozenset(subtree),
            _qname(str(node.get("name") or "element"), str(node.get("namespace_uri") or "") or None),
            identity, attribute_qnames, fixed_attributes, representation_target,
            represented_attributes, fixed_code, bool(node.get("validation_rules")),
        )
        return nodes[location].subtree_targets

    for index, node in enumerate(document):
        visit(node, (index,))

    for name, target in targets.items():
        locations = tuple(
            location for raw in target.get("locations", [])
            if (location := parse_location(raw)) is not None
        )
        target_locations[name] = locations
        # A repeated value may address the particle itself, or a descendant
        # with a repeat ancestor at the corresponding source occurrence depth.
        for location in dict.fromkeys(map(element_location, locations)):
            if location in repeated_locations:
                repeat_sources.setdefault(location, []).append((name, None))
        seen_ancestors: set[Location] = set()
        for depth, raw in enumerate(raw for raw in target.get("repeat_ancestors", []) if raw):
            ancestor = parse_location(raw)
            if ancestor is None:
                raise ValueError(f"invalid CDA repeat ancestor {raw!r} for {name}")
            if ancestor in repeated_locations and ancestor not in seen_ancestors:
                repeat_sources.setdefault(ancestor, []).append((name, depth))
                seen_ancestors.add(ancestor)
        role = str(target.get("system_value") or "")
        if role and target.get("writable") and len(target.get("locations", [])) == 1:
            system_targets.append((str(name), role))

    def root_particles(location: Location) -> list[Mapping[str, Any]]:
        result: list[Mapping[str, Any]] = []
        for index, child in nodes[location].ordered_children:
            if child.get("kind") in {"include", "template", "datatype_choice", "choice"}:
                result.extend(root_particles(location + (index,)))
            else:
                result.append(child)
        return result

    following_names = None
    if len(document) == 1:
        children = root_particles((0,))
        slots = [index for index, node in enumerate(children) if (
            node.get("content_role") == "document_replacement"
            or str(node.get("name") or "").split(":", 1)[-1].split("[", 1)[0] == "relatedDocument"
        )]
        if len(slots) == 1 and children[slots[0]].get("max") != 0:
            following_names = frozenset(
                local_name(str(node.get("name") or "")) for node in children[slots[0] + 1:]
            )
    return TreePlan(
        list(cda.get("document", [])), targets, cda.get("terminology_constraints", {}), nodes, target_locations,
        {location: tuple(sources) for location, sources in repeat_sources.items()},
        tuple(sorted(namespaces)), tuple(system_targets), tuple(physical_roles),
        tuple(companions), following_names,
    )

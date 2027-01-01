"""Prepare XML construction metadata from the reviewed physical CDA tree."""

from __future__ import annotations

from typing import Any, Mapping
from ..lib.tree import Location, element_location, local_name, has_required_content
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


def _pick(value: Mapping[str, Any], keys: str) -> dict[str, Any]:
    return {key: value[key] for key in keys.split() if key in value}


def _id(location: Location) -> str:
    return ".".join(map(str, location))


def compile_document(
    cda: Mapping[str, Any], names: set[str], narratives: dict[str, Any],
    defaults: Mapping[str, Any], *, anchors: set[str] | None = None,
) -> tuple[dict[str, Any], set[str]]:
    """Emit the reachable canonical XML particle tree directly from owner constraints."""
    document = cda.get("document", [])
    if len(document) != 1:
        raise ValueError("a CDA execution template needs one root")
    targets = cda.get("targets", {})
    # Names are the explicitly executable dependencies. Representation-only
    # targets retained for construction are added later, not treated as writes.
    names = set(names) | {
        name for name, target in targets.items()
        if target.get("system_value") and target.get("writable") and len(target.get("locations", [])) == 1
    }
    locations, _ = document_index(cda)
    namespace_pairs = set()
    repeated: set[Location] = set()
    roles: dict[Location, dict[str, Any]] = {}
    representations: dict[Location, str] = {}
    companions = []
    for location, node in locations.items():
        prefix, uri = str(node.get("namespace_prefix") or ""), str(node.get("namespace_uri") or "")
        if prefix and uri:
            namespace_pairs.add((prefix, uri))
        if location[-1] >= 100000:
            continue
        maximum = node.get("max")
        if maximum is None or (isinstance(maximum, int) and maximum > 1):
            repeated.add(location)
        node_names = node.get("targets", [])
        representation = next((name for name in node_names if targets.get(name, {}).get("value_representation")), None)
        if representation:
            representations[location] = representation
        if node.get("kind") == "element" and node.get("system_value"):
            roles[location] = {"role": str(node["system_value"]), **({"slot": representation} if representation else {})}
        selected = [name for name in node_names if name in names]
        if selected:
            rules = []
            for child in node.get("children", []):
                if child.get("content_role") != "coded_original_text":
                    continue
                for name in child.get("targets", []):
                    target = targets.get(name, {})
                    if target.get("writable") and len(target.get("locations", [])) == 1:
                        rules.append([name, bool(child.get("mandatory") or int(child.get("min") or 0) >= 1)])
                        break
            if rules:
                companions.append([selected, rules])
                names.update(rule[0] for rule in rules)
    for name, section in narratives["sections"].items():
        if name:
            names.add(name)
            if section["title_target"]:
                names.add(section["title_target"])
    links = []
    for link in narratives["links"]:
        owners = names.intersection(link["owner_targets"])
        if owners:
            links.append({**link, "owner_targets": sorted(owners)})
            names.update((link["reference_name"], link["section_name"]))
    narratives["links"] = links
    names.update(defaults)

    # Reachability includes both declared placements and raw particle writes.
    # This is deliberately an upper bound: even conditional assignments can
    # activate their entire ancestor chain for some future record.
    target_locations: dict[str, tuple[Location, ...]] = {
        name: tuple(parsed for raw in target.get("locations", [])
                    if (parsed := parse_location(raw)) is not None)
        for name, target in targets.items()
    }
    active_locations = set(roles)
    for name in names:
        active_locations.update(target_locations.get(name, ()))
    for location, node in locations.items():
        if names.intersection(node.get("targets", [])):
            active_locations.add(location)
    active = {location[:depth] for location in active_locations for depth in range(1, len(location) + 1)}
    repeat_sources: dict[Location, list[list[Any]]] = {}
    for name, target in targets.items():
        if name not in names:
            continue
        for location in dict.fromkeys(map(element_location, target_locations[name])):
            if location in repeated:
                repeat_sources.setdefault(location, []).append([name, None])
        seen: set[Location] = set()
        for depth, raw in enumerate(raw for raw in target.get("repeat_ancestors", []) if raw):
            ancestor = parse_location(raw)
            if ancestor is None:
                raise ValueError(f"invalid CDA repeat ancestor {raw!r} for {name}")
            if ancestor in repeated and ancestor not in seen:
                repeat_sources.setdefault(ancestor, []).append([name, depth])
                seen.add(ancestor)

    retained = names | {role["slot"] for role in roles.values() if "slot" in role}
    emitted: dict[Location, dict[str, Any]] = {}

    def particle(node: Mapping[str, Any], location: Location, *, forced: bool = False) -> dict[str, Any]:
        kind = node.get("kind")
        reachable = (
            forced or kind == "choice" or has_required_content(node)
            or (kind in {"include", "template", "datatype_choice"} and node.get("transparent_inline"))
            or location in active
        )
        row = {"id": _id(location), "name": node.get("name", ""), "kind": node.get("kind", "element"),
               "occurs": [node.get("min") or 0, node.get("max")]}
        emitted[location] = row
        row.update(_pick(node, "mandatory conformance"))
        qname = _qname(str(node.get("name") or "element"), str(node.get("namespace_uri") or "") or None)
        if qname != row["name"]:
            row["qname"] = qname
        origin = node.get("origin", {})
        identity = str(origin.get("path") or node.get("name") or "CDA element")
        if origin.get("template_id"):
            identity += f" [{origin.get('template_id')}@{origin.get('template_effective_date') or 'dynamic'}]"
        if identity != row["name"]:
            row["diagnostic"] = identity
        if location in repeat_sources:
            row["repeat_sources"] = repeat_sources[location]
        if location in roles:
            row["roles"] = [roles[location]]
        if not reachable:
            # Keep source index and choice semantics; discard unused expansions.
            return row
        row.update(_pick(node, "datatype transparent_inline fixed_text xsi_type unit properties"))
        attributes = node.get("attributes", [])
        attr_namespaces = {str(attr.get("name") or ""): str(attr.get("namespace_uri") or "") for attr in attributes}
        conditional_fixed = {str(attr.get("name") or "") for attr in attributes if attr.get("conditional_fixed")}
        fixed = {
            _qname(str(key), attr_namespaces.get(str(key)) or None): str(value)
            for key, value in node.get("fixed", {}).items()
            if str(key) not in conditional_fixed and value is not None
        }
        if fixed:
            row["fixed_attributes"] = fixed
        codes = node.get("codes") or []
        if len(codes) == 1:
            row["fixed_code"] = {
                "code": codes[0].get("code"),
                **({"codeSystem": codes[0]["code_system"]} if codes[0].get("code_system") else {}),
                **({"displayName": codes[0]["display_name"]} if codes[0].get("display_name") else {}),
            }
        if representation := representations.get(location):
            retained.add(representation)
            row["representation"] = representation
        if node.get("validation_rules"):
            row["assertion_context"] = True
        attrs = []
        for index, attribute in enumerate(attributes):
            at = (*location, 100000 + index)
            item = {"id": _id(at), **_pick(attribute, "name value optional conditional_fixed")}
            emitted[at] = item
            qname = _qname(str(attribute.get("name") or ""), str(attribute.get("namespace_uri") or "") or None)
            if qname != item["name"]:
                item["qname"] = qname
            if qname in fixed and item.get("value") == fixed[qname]:
                item.pop("value", None)
            attrs.append(item)
        if attrs:
            row["attributes"] = attrs
        if node.get("children"):
            row["children"] = [particle(child, (*location, index), forced=kind == "choice")
                               for index, child in _ordered_children(node)]
        return row

    root = particle(document[0], (0,), forced=True)
    for name, placements in target_locations.items():
        if name not in retained:
            continue
        for location in placements:
            if location not in emitted:
                if targets[name].get("writable"):
                    raise ValueError(f"{name}: writable slot has a discarded physical location")
                continue
            emitted[location].setdefault("slots", []).append(name)
    for location, row in emitted.items():
        # A retained representation may have a physical placement even where
        # its value was not selected for assignment.
        actual = [name for name in locations[location].get("targets", []) if name in names]
        if actual != row.get("slots", []):
            row["writes"] = actual

    # Remove inactive placeholders after placing retained slots. Physical IDs
    # are source identities, not compact child positions. Choice alternatives
    # and explicitly declared repeat anchors must remain addressable.
    inactive_keys = {"id", "name", "kind", "occurs", "qname", "diagnostic", "mandatory", "conformance"}
    def remove_inactive(row: dict[str, Any]) -> None:
        children = row.get("children", [])
        if not children:
            return
        retained_children = []
        for child in children:
            if (row["kind"] != "choice" and child["kind"] != "choice"
                    and child["id"] not in (anchors or ())
                    and child["occurs"][0] == 0 and not child.get("mandatory")
                    and set(child) <= inactive_keys):
                continue
            remove_inactive(child)
            retained_children.append(child)
        if retained_children:
            row["children"] = retained_children
        else:
            row.pop("children")
            # Required complex elements must not acquire scalar fallback merely
            # because their optional child constraints cannot be executed.
            row["complex"] = True

    remove_inactive(root)

    def root_particles(node: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        result = []
        for _, child in _ordered_children(node):
            if child.get("kind") in {"include", "template", "datatype_choice", "choice"}:
                result.extend(root_particles(child))
            else:
                result.append(child)
        return result

    children = root_particles(document[0])
    slots = [index for index, node in enumerate(children) if (
        node.get("content_role") == "document_replacement"
        or str(node.get("name") or "").split(":", 1)[-1].split("[", 1)[0] == "relatedDocument"
    )]
    replacement = None
    if len(slots) == 1 and children[slots[0]].get("max") != 0:
        replacement = sorted({local_name(str(node.get("name") or "")) for node in children[slots[0] + 1:]})
    return {
        "document": root, "namespaces": dict(sorted(namespace_pairs)),
        "companions": companions, "replacement": replacement,
    }, retained

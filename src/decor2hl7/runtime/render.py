"""Render normalized records using prepared CDA construction plans."""

from __future__ import annotations
import hashlib
import xml.etree.ElementTree as ET
from ..lib.occurrences import value_at as _nested_at
from datetime import datetime, timezone
from typing import Any, Mapping
from .bindings import assignment_evidence, assigned_value_at, execute_bindings, fallback_if_active_value, is_fallback_if_active
from .plans import BindingPlan, NarrativePlan, PreparedNode, TreePlan
from ..lib.value_representation import ValueRepresentationKind
from .narrative import execute_narratives, complete_linked_narratives, narrative_language
from ..lib.tree import Location, element_location, local_name
from ..lib.xmlnames import HL7, XSI
from .representations import write_value
from .completion import complete_value_companions, complete_required_value


ET.register_namespace("", HL7)
ET.register_namespace("xsi", XSI)


def _register_compiled_namespaces(pairs: tuple[tuple[str, str], ...]) -> None:
    """Register prepared prefixes (ElementTree's registry is process-global)."""
    claimed = {
        "": HL7,
        "xsi": XSI,
        "xml": "http://www.w3.org/XML/1998/namespace",
    }
    registered_uris = set(claimed.values())
    ET.register_namespace("", HL7)
    ET.register_namespace("xsi", XSI)
    for preferred, uri in pairs:
        if uri in registered_uris:
            continue
        prefix = preferred
        suffix = 2
        while prefix in claimed and claimed[prefix] != uri:
            prefix = f"{preferred}{suffix}"
            suffix += 1
        try:
            ET.register_namespace(prefix, uri)
        except ValueError:
            # Invalid/reserved lexical prefixes do not affect expanded QName
            # correctness; ElementTree will allocate a safe synthetic prefix.
            continue
        claimed[prefix] = uri
        registered_uris.add(uri)


def _format_site(value: Any, variables: Mapping[str, Any]) -> Any:
    if isinstance(value, str):
        try:
            return value.format(**variables)
        except (KeyError, ValueError):
            return value
    if isinstance(value, dict):
        return {key: _format_site(item, variables) for key, item in value.items()}
    if isinstance(value, list):
        return [_format_site(item, variables) for item in value]
    return value


def _required(node: Mapping[str, Any]) -> bool:
    return str(node.get("conformance") or "").upper() != "NP" and (
        bool(node.get("mandatory")) or node["occurs"][0] >= 1
    )


def _fixed_attribute(node: Mapping[str, Any], attr: Mapping[str, Any]) -> Any:
    return attr.get("value", node.get("fixed_attributes", {}).get(attr.get("qname", attr["name"])))


def _assigned_at(value: Any, occurrence: tuple[int, ...]) -> bool:
    current = _nested_at(value, occurrence)
    if isinstance(current, list):
        return any(item is not None for item in current)
    return current is not None


def _subtree_has_assignment(
    names: frozenset[str], assignments: Mapping[str, Any], occurrence: tuple[int, ...],
) -> bool:
    return any(
        _assigned_at(assignments[name], occurrence)
        for name in names & assignments.keys()
    )


def _has_direct_fallback_assignment(
    node: Mapping[str, Any],
    assignments: Mapping[str, Any],
    occurrence: tuple[int, ...],
) -> bool:
    """Return whether this leaf has an activation-scoped completion value."""
    # Attribute completion is consumed only after this element is selected;
    # it must never make an optional element active by itself.
    names = [str(name) for name in node.get("writes", node.get("slots", []))]
    return any(
        name in assignments
        and is_fallback_if_active(assignments[name])
        and assigned_value_at(assignments[name], occurrence)
        is not None
        for name in names
    )


def _has_physical_value_below(
    location: tuple[int, ...],
    physical_values: Mapping[tuple[int, ...], tuple[Any, Mapping[str, Any]]],
) -> bool:
    """Return whether a compiled physical descendant has a runtime value.

    Reusable ART-DECOR includes can expose the same logical target in several
    document contexts.  Such a target is correctly non-writable, but a
    compiler-assigned system role still belongs to one concrete occurrence.
    Physical locations let that role activate only its owning branch.
    """
    return any(here[:len(location)] == location for here in physical_values)


def _generated_identifier(
    marker: Mapping[str, Any], target_name: str, occurrence: tuple[int, ...]
) -> dict[str, str]:
    identity = "|".join((
        str(marker.get("record_key") or ""),
        target_name,
        str(marker.get("document_version") or 1),
        ".".join(str(item) for item in occurrence),
    ))
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:24]
    root = str(marker.get("root") or "")
    if root:
        return {"root": root, "extension": digest}
    # UUID-derived OIDs are legal without a locally configured assigning root.
    return {"root": "2.25." + str(int(digest, 16))}


def _active_target_locations(
    tree: TreePlan, assignments: Mapping[str, Any]
) -> set[tuple[int, ...]]:
    active: set[tuple[int, ...]] = set()
    targets = tree.targets
    for name, value in assignments.items():
        target = targets.get(name, {})
        if (
            target.get("system_value") == "generated_identifier"
            or is_fallback_if_active(value)
        ):
            # Completion values never activate an otherwise unused optional
            # branch; they are consumed only after an explicit descendant has
            # selected that branch.
            continue
        for raw_location in tree.target_locations.get(name, ()):
            location = element_location(raw_location)
            for length in range(1, len(location) + 1):
                active.add(location[:length])
    return active


def _activate_fallback_elements(
    tree: TreePlan,
    assignments: Mapping[str, Any],
    active: set[tuple[int, ...]],
) -> None:
    """Activate a fallback element only below an already active owner.

    Attribute fallbacks are consumed while their owning element renders.  An
    optional element fallback needs its own location activated, but may do so
    only when another assignment has already selected its immediate parent.
    This preserves ``fallback_if_active``'s promise not to create a branch.
    """
    for name, value in assignments.items():
        if not is_fallback_if_active(value):
            continue
        for location in tree.target_locations.get(name, ()):
            if location[-1] >= 100000:
                continue
            if location[:-1] in active:
                active.add(location)


def _nested_count(value: Any, occurrence: tuple[int, ...]) -> int:
    current = _nested_at(value, occurrence)
    if isinstance(current, list):
        return len(current)
    return 1 if current is not None else 0


def _repeat_count(
    node: Mapping[str, Any], location: Location, occurrence: tuple[int, ...],
    assignments: Mapping[str, Any], tree: TreePlan,
) -> int:
    maximum = node["occurs"][1]
    repeats_here = maximum is None or (isinstance(maximum, int) and maximum > 1)
    if not repeats_here:
        return 1
    count = int(node["occurs"][0])
    for name, depth in tree.repeat_sources.get(location, ()):
        if name not in assignments:
            continue
        value = assignments[name]
        if is_fallback_if_active(value):
            continue
        # A direct assignment addresses the repeated particle itself. A
        # descendant uses the prepared depth of this physical repeat ancestor.
        prefix = occurrence if depth is None else occurrence[:depth]
        count = max(count, _nested_count(value, prefix))
    if isinstance(maximum, int):
        count = min(count, maximum)
    return count


def _value_for_node(node: Mapping[str, Any], assignments: Mapping[str, Any]) -> tuple[Any, str | None]:
    for name in node.get("writes", node.get("slots", [])):
        if name in assignments:
            return assignments[name], str(name)
    return None, None


def _value_for_attribute(attr: Mapping[str, Any], assignments: Mapping[str, Any]) -> tuple[Any, str | None]:
    for name in attr.get("writes", attr.get("slots", [])):
        if name in assignments:
            return assignments[name], str(name)
    return None, None


def _render_transparent(
    node: Mapping[str, Any],
    parent: ET.Element | None,
    assignments: Mapping[str, Any],
    target_defaults: Mapping[str, Any],
    active_locations: set[tuple[int, ...]],
    tree: TreePlan,
    location: tuple[int, ...],
    null_flavor: str,
    problems: list[str],
    assertion_contexts: list[tuple[ET.Element, Location]] | None,
    occurrence: tuple[int, ...],
    physical_values: Mapping[tuple[int, ...], tuple[Any, Mapping[str, Any]]],
) -> list[ET.Element]:
    if str(node.get("conformance") or "").upper() == "NP":
        return []
    required = _required(node) or bool(node.get("transparent_inline"))
    active = location in active_locations and (
        _subtree_has_assignment(tree.nodes[location].subtree_targets, assignments, occurrence)
        or _has_physical_value_below(location, physical_values)
    )
    if not required and not active:
        return []
    if parent is None and node.get("attributes"):
        raise ValueError(
            "ART-DECOR template-context attributes have no XML owner"
        )
    for attribute in node.get("attributes", []):
        qname = attribute.get("qname", attribute["name"])
        name = str(attribute.get("name") or "")
        value = _fixed_attribute(node, attribute)
        if not name:
            continue
        if value is None and attribute.get("optional") is False:
            raise ValueError(
                f"required ART-DECOR context attribute @{name} has no value"
            )
        if value is not None and parent is not None:
            current = parent.get(qname)
            if current is not None and current != str(value):
                raise ValueError(
                    f"conflicting ART-DECOR context attribute @{name}: "
                    f"{current!r} != {value!r}"
                )
            parent.set(qname, str(value))
    if assertion_contexts is not None and node.get("assertion_context"):
        if parent is None:
            raise ValueError(
                "ART-DECOR template-context validation rule has no XML owner"
            )
        assertion_contexts.append((parent, location))
    xsi_type = node.get("xsi_type")
    if xsi_type and parent is not None:
        key = f"{{{XSI}}}type"
        existing = parent.get(key)
        if existing and existing != str(xsi_type):
            raise ValueError(
                f"conflicting compiled datatype choices {existing!r} and "
                f"{xsi_type!r} on {parent.tag}"
            )
        parent.set(key, str(xsi_type))
    maximum = node["occurs"][1]
    repeats_here = maximum is None or (isinstance(maximum, int) and maximum > 1)
    occurrences = [occurrence]
    if repeats_here:
        count = _repeat_count(node, location, occurrence, assignments, tree)
        occurrences = [occurrence + (index,) for index in range(count)]
    result: list[ET.Element] = []
    for current_occurrence in occurrences:
        for index, child in tree.nodes[location].ordered_children:
            result.extend(
                _render_node(
                    child, parent, assignments, target_defaults, active_locations, tree,
                    location + (index,), null_flavor, problems, assertion_contexts,
                    current_occurrence, physical_values,
                )
            )
    return result


def _render_choice(
    node: Mapping[str, Any],
    parent: ET.Element | None,
    assignments: Mapping[str, Any],
    target_defaults: Mapping[str, Any],
    active_locations: set[tuple[int, ...]],
    tree: TreePlan,
    location: tuple[int, ...],
    null_flavor: str,
    problems: list[str],
    assertion_contexts: list[tuple[ET.Element, Location]] | None,
    occurrence: tuple[int, ...],
    physical_values: Mapping[tuple[int, ...], tuple[Any, Mapping[str, Any]]],
) -> list[ET.Element]:
    """Render only the selected alternatives of one ART-DECOR choice."""
    children = dict(tree.nodes[location].ordered_children)
    indices = sorted(children)
    selected: list[int] = []
    for index in indices:
        child_location = location + (index,)
        if (
            _subtree_has_assignment(tree.nodes[child_location].subtree_targets, assignments, occurrence)
            or _has_physical_value_below(child_location, physical_values)
            or any(
                candidate[:len(child_location)] == child_location
                for candidate in active_locations
            )
        ):
            selected.append(index)
    minimum = node["occurs"][0]
    maximum = node["occurs"][1]
    if isinstance(maximum, int) and len(selected) > maximum:
        alternatives = [
            str(
                children[index].get("diagnostic")
                or children[index].get("name")
                or f"alternative {index + 1}"
            )
            for index in selected
        ]
        raise ValueError(
            "generated CDA selects too many ART-DECOR choice alternatives "
            f"at {'.'.join(map(str, location))}: {len(selected)} > {maximum}; "
            f"selected {alternatives!r}"
        )
    if len(selected) < minimum:
        for index in indices:
            if index not in selected:
                selected.append(index)
            if len(selected) >= minimum:
                break
    if len(selected) < minimum:
        raise ValueError(
            "generated CDA cannot satisfy ART-DECOR choice minimum: "
            f"{len(selected)} < {minimum}"
        )
    result: list[ET.Element] = []
    for index in selected:
        child = children[index]
        # Once the group has selected an alternative, that particle occurs at
        # least once even when its own source multiplicity was omitted/zero.
        # The branch's maximum and repeated-value handling remain unchanged.
        # Only min changes; the prepared metadata at its physical location
        # remains valid and the shared compiled node is not mutated.
        if not _required(child):
            child = dict(child)
            child["occurs"] = [1, child["occurs"][1]]
        result.extend(_render_node(
            child, parent, assignments, target_defaults,
            active_locations, tree, location + (index,), null_flavor,
            problems, assertion_contexts, occurrence, physical_values,
        ))
    return result


def _render_node(
    node: Mapping[str, Any],
    parent: ET.Element | None,
    assignments: Mapping[str, Any],
    target_defaults: Mapping[str, Any],
    active_locations: set[tuple[int, ...]],
    tree: TreePlan,
    location: tuple[int, ...],
    null_flavor: str,
    problems: list[str],
    assertion_contexts: list[tuple[ET.Element, Location]] | None,
    occurrence: tuple[int, ...] = (),
    physical_values: Mapping[
        tuple[int, ...], tuple[Any, Mapping[str, Any]]
    ] | None = None,
) -> list[ET.Element]:
    physical_values = physical_values or {}
    if node.get("kind") == "choice":
        return _render_choice(
            node, parent, assignments, target_defaults, active_locations, tree,
            location, null_flavor, problems, assertion_contexts, occurrence,
            physical_values,
        )
    if node.get("kind") in {"include", "template", "datatype_choice"}:
        return _render_transparent(
            node, parent, assignments, target_defaults, active_locations, tree, location,
            null_flavor, problems, assertion_contexts, occurrence,
            physical_values,
        )

    if str(node.get("conformance") or "").upper() == "NP":
        return []
    required = _required(node)
    active = location in active_locations and (
        _subtree_has_assignment(tree.nodes[location].subtree_targets, assignments, occurrence)
        or _has_physical_value_below(location, physical_values)
    )
    if parent is not None and _has_direct_fallback_assignment(
        node, assignments, occurrence
    ):
        # Reaching this call means the owning XML element already exists.
        # A direct completion value may fill its leaf without selecting an
        # otherwise absent ancestor branch.
        active = True
    if not required and not active:
        return []

    maximum = node["occurs"][1]
    repeats_here = maximum is None or (isinstance(maximum, int) and maximum > 1)
    if repeats_here:
        count = _repeat_count(node, location, occurrence, assignments, tree)
        result: list[ET.Element] = []
        for index in range(count):
            result.extend(
                _render_node_once(
                    node, parent, assignments, target_defaults, active_locations, tree, location,
                    null_flavor, problems, assertion_contexts, occurrence + (index,),
                    physical_values,
                )
            )
        return result
    return _render_node_once(
        node, parent, assignments, target_defaults, active_locations, tree, location,
        null_flavor, problems, assertion_contexts, occurrence,
        physical_values,
    )


def _render_attributes(
    element: ET.Element, node: Mapping[str, Any], prepared: PreparedNode, tree: TreePlan,
    assignments: Mapping[str, Any], target_defaults: Mapping[str, Any],
    occurrence: tuple[int, ...], node_identity: str,
) -> None:
    for qname, fixed_value_text in node.get("fixed_attributes", {}).items():
        element.set(qname, fixed_value_text)
    for attr in node.get("attributes", []):
        qname = attr.get("qname", attr["name"])
        name = str(attr.get("name") or "")
        if not name:
            continue
        fixed_value = _fixed_attribute(node, attr)
        value = None if attr.get("conditional_fixed") else fixed_value
        assigned, target_name = _value_for_attribute(attr, assignments)
        if target_name is not None:
            value = assigned_value_at(assigned, occurrence)
        if value is None:
            for target in attr.get("writes", attr.get("slots", [])):
                if str(target) in target_defaults:
                    value = target_defaults[str(target)]
                    target_name = str(target)
                    break
        if isinstance(value, Mapping) and value.get("nullFlavor"):
            value = None
        if (
            value is not None
            and attr.get("conditional_fixed")
            and str(value) != str(fixed_value)
        ):
            raise ValueError(
                f"CDA attribute @{name} on {node.get('name')} is fixed to "
                f"{fixed_value!r}, not {value!r}"
            )
        if value is None and attr.get("optional") is False:
            # Composite representations write their own scalar/metadata
            # attributes after this loop.  Defer those checks until the
            # representation, fixed code, or compiled fallback has executed.
            if name not in prepared.represented_attributes:
                raise ValueError(
                    f"required CDA attribute @{name} on {node_identity} has no "
                    "fixed or assigned value"
                )
        if value is not None:
            representation = None
            if target_name is not None:
                representation = tree.targets.get(target_name, {}).get(
                    "value_representation"
                )
            if (
                isinstance(representation, Mapping)
                and representation.get("kind") == ValueRepresentationKind.XML_ATTRIBUTE.value
                and "boolean" in representation.get("logical_types", [])
            ):
                value = "true" if bool(value) else "false"
            element.set(qname, str(value))


def _render_node_once(
    node: Mapping[str, Any], parent: ET.Element | None, assignments: Mapping[str, Any],
    target_defaults: Mapping[str, Any],
    active_locations: set[tuple[int, ...]], tree: TreePlan,
    location: tuple[int, ...], null_flavor: str, problems: list[str],
    assertion_contexts: list[tuple[ET.Element, Location]] | None,
    occurrence: tuple[int, ...],
    physical_values: Mapping[tuple[int, ...], tuple[Any, Mapping[str, Any]]],
) -> list[ET.Element]:
    required = _required(node)
    prepared = tree.nodes[location]
    node_identity = node.get("diagnostic", node["name"])
    qname = node.get("qname", node["name"])
    element = (
        ET.Element(qname) if parent is None
        else ET.SubElement(parent, qname)
    )
    if node.get("xsi_type"):
        element.set(f"{{{XSI}}}type", str(node["xsi_type"]))

    if assertion_contexts is not None and node.get("assertion_context"):
        assertion_contexts.append((element, location))

    _render_attributes(
        element, node, prepared, tree, assignments, target_defaults, occurrence, node_identity,
    )
    if node.get("fixed_text") is not None:
        element.text = str(node.get("fixed_text"))

    assigned, target_name = _value_for_node(node, assignments)
    physical_target: Mapping[str, Any] | None = None
    if target_name is None and location in physical_values:
        assigned, physical_target = physical_values[location]
    if target_name is not None:
        target = tree.targets.get(str(target_name), {})
        if (
            target.get("system_value") == "generated_identifier"
            and isinstance(assigned, Mapping)
            and assigned.get("__generated_identifier__")
        ):
            assigned = _generated_identifier(assigned, str(target_name), occurrence)
        else:
            assigned = assigned_value_at(assigned, occurrence)
    if isinstance(assigned, Mapping) and assigned.get("__presence__") is True:
        # Presence-mode assignments activate an optional, fully constrained
        # structural statement.  Its fixed descendants carry the CDA payload;
        # the container itself is intentionally not a scalar writable target.
        assigned = None
        target_name = None
    default = next(
        (
            target_defaults[str(name)]
            for name in node.get("writes", node.get("slots", []))
            if str(name) in target_defaults
        ),
        None,
    )
    if assigned is not None:
        target = physical_target or tree.targets.get(str(target_name), {})
        write_value(
            element, assigned, target, node, problems,
            tree.domains,
        )
    elif node.get("fixed_code") is not None:
        write_value(
            element, node.get("fixed_code"), prepared.representation_target or {}, node,
            problems, tree.domains,
        )
    elif default is not None:
        default_name = next(
            (str(name) for name in node.get("writes", node.get("slots", [])) if str(name) in target_defaults),
            "",
        )
        write_value(
            element, default, tree.targets.get(default_name, {}),
            node, problems,
            tree.domains,
        )
    for attr in node.get("attributes", []):
        qname = attr.get("qname", attr["name"])
        name = str(attr.get("name") or "")
        if (
            name and attr.get("optional") is False
            and qname not in element.attrib
        ):
            raise ValueError(
                f"required CDA attribute @{name} on {node_identity} has no "
                "fixed or assigned value"
            )

    child_count = 0
    for index, child in tree.nodes[location].ordered_children:
        child_count += len(
            _render_node(
                child, element, assignments, target_defaults, active_locations, tree,
                location + (index,), null_flavor, problems, assertion_contexts,
                occurrence, physical_values,
            )
        )

    complete_required_value(
        element, node, prepared, tree, required=required, assigned=assigned, default=default,
        child_count=child_count, null_flavor=null_flavor,
        node_identity=node_identity, problems=problems,
    )
    return [element]


def _inject_document_replacement(
    root: ET.Element,
    tree: TreePlan,
    previous: Mapping[str, Any],
    current_set_id: Mapping[str, Any],
    document_version: int,
) -> None:
    """Render CDA RPLC lineage through the compiled, owner-admitted slot."""
    following_names = tree.replacement_following_names
    if following_names is None:
        raise ValueError(
            "compiled CDA model does not admit one relatedDocument replacement slot"
        )
    previous_document = previous.get("document_id", {})
    previous_set = previous.get("set_id", {})
    if not isinstance(previous_document, Mapping) or not isinstance(previous_set, Mapping):
        raise ValueError("previous CDA identity is incomplete")
    required = (
        previous_document.get("root"), previous_document.get("extension"),
        previous_set.get("root"), previous_set.get("extension"),
    )
    if not all(str(value or "") for value in required):
        raise ValueError("previous CDA identity is incomplete")
    if int(previous.get("version") or 0) + 1 != document_version:
        raise ValueError("previous CDA version is not the direct predecessor")
    if (
        str(previous_set.get("root")) != str(current_set_id.get("root"))
        or str(previous_set.get("extension")) != str(current_set_id.get("extension"))
    ):
        raise ValueError("previous CDA setId differs from the current document setId")

    namespace = root.tag[1:].split("}", 1)[0] if root.tag.startswith("{") else ""
    def tag(name: str) -> str:
        return f"{{{namespace}}}{name}" if namespace else name

    related = ET.Element(tag("relatedDocument"), {"typeCode": "RPLC"})
    parent = ET.SubElement(related, tag("parentDocument"))
    ET.SubElement(parent, tag("id"), {
        "root": str(previous_document["root"]),
        "extension": str(previous_document["extension"]),
    })
    ET.SubElement(parent, tag("setId"), {
        "root": str(previous_set["root"]),
        "extension": str(previous_set["extension"]),
    })
    ET.SubElement(parent, tag("versionNumber"), {
        "value": str(previous["version"]),
    })
    insertion = next(
        (index for index, child in enumerate(root) if local_name(child.tag) in following_names),
        len(root),
    )
    root.insert(insertion, related)


def emit(
    record: Mapping[str, Any],
    site: Mapping[str, Any],
    *,
    binding_plan: BindingPlan,
    tree_plan: TreePlan,
    narrative_plan: NarrativePlan,
    document_version: int = 1,
    previous_document: Mapping[str, Any] | None = None,
    assigned_targets: set[str] | None = None,
    validation_evidence: dict[str, Any] | None = None,
) -> tuple[bytes, list[str]]:
    """Render a record using only prepared plans; optionally collect binding evidence."""
    plan, tree, narrative = binding_plan, tree_plan, narrative_plan
    targets = plan.targets
    assignments, problems = execute_bindings(record, plan, site)
    target_defaults = plan.target_defaults
    explicit_assignment_names = set(assignments)
    if assigned_targets is not None:
        assigned_targets.update(explicit_assignment_names)

    generation_time = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    organization = site.get("organization", {})
    document_root = site.get("identifiers", {}).get("document_root")
    system_values = {
        "document_generation_time": generation_time,
        "document_identifier": {
            "root": document_root or "",
            "extension": f"{record.get('key')}-{document_version}",
        },
        "document_set_identifier": {
            "root": document_root or "", "extension": str(record.get("key")),
        },
        "document_version_number": document_version,
        "custodian_organization_identifier": (
            {"root": organization.get("oid")}
            if isinstance(organization, Mapping) and organization.get("oid") else None
        ),
        "custodian_organization_name": (
            organization.get("name") if isinstance(organization, Mapping) else None
        ),
    }
    for name, role in tree.system_targets:
        value = system_values.get(role)
        if value is not None:
            assignments.setdefault(name, value)

    variables = {"key": record.get("key"), "document_version": document_version}

    for name, value in site.get("values", {}).items():
        channel = plan.site_requirements.get(name)
        if channel is None or name not in targets or not targets[name].get("renderable") or len(targets[name].get("locations", [])) != 1:
            problems.append(f"site value {name!r} is not a declared, unambiguous target")
            continue
        formatted = _format_site(value, variables)
        if channel == "fallback_if_active":
            formatted = fallback_if_active_value(formatted, each_active_occurrence=True)
        assignments.setdefault(name, formatted)

    identifier_root = str(
        site.get("identifiers", {}).get("document_root") or ""
    )
    for name, role in tree.system_targets:
        if role == "generated_identifier":
            assignments.setdefault(name, {
                "__generated_identifier__": True,
                "root": identifier_root,
                "record_key": record.get("key"),
                "document_version": document_version,
            })

    document = tree.document
    _register_compiled_namespaces(tree.namespaces)
    physical_values = {
        location: (system_values[role], target)
        for location, role, target in tree.physical_roles
        if system_values.get(role) is not None
    }
    complete_value_companions(tree, assignments)
    titles, narratives = execute_narratives(record, narrative, assignments, explicit_assignment_names, narrative_language(site))
    assignments.update(titles)
    assignments.update(narratives)
    complete_linked_narratives(
        narrative, assignments, explicit_assignment_names, record.get("key"), document_version,
    )
    active_locations = _active_target_locations(tree, assignments)
    for location in physical_values:
        active_locations.update(
            location[:depth] for depth in range(1, len(location) + 1)
        )
    _activate_fallback_elements(tree, assignments, active_locations)
    null_flavor = plan.required_null_flavor
    roots: list[ET.Element] = []
    assertion_contexts: list[tuple[ET.Element, Location]] | None = [] if validation_evidence is not None else None
    roots.extend(
        _render_node(
            document, None, assignments, target_defaults, active_locations, tree, (0,),
            null_flavor, problems, assertion_contexts, (), physical_values,
        )
    )
    if len(roots) != 1:
        raise ValueError(f"compiled CDA model rendered {len(roots)} root elements, expected one")
    if previous_document is not None:
        current_set_id = system_values["document_set_identifier"]
        if not isinstance(current_set_id, Mapping):
            raise ValueError("current CDA setId is incomplete")
        _inject_document_replacement(
            roots[0], tree, previous_document,
            current_set_id, document_version,
        )
    if validation_evidence is not None:
        # Diagnostic evidence is not used by execution or persisted in sidecars.
        # Record XML preorder positions and compiled node locations, not rules.
        elements = {id(element): index for index, element in enumerate(roots[0].iter())}
        validation_evidence["cda_evidence"] = {
            "assignments": assignment_evidence(assignments),
            "defaults": target_defaults,
            "contexts": [
                {"element": elements[id(element)], "location": list(location)}
                for element, location in assertion_contexts or []
            ],
        }
    ET.indent(roots[0], space="  ")
    return ET.tostring(roots[0], encoding="utf-8", xml_declaration=True), problems

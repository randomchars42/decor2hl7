"""Physical candidate inventory, context and ownership claims."""

from __future__ import annotations
from collections import defaultdict
from typing import Any, Mapping
from ..cda_semantics import target_type_match
from ..contracts import cda_target_name, mapping_rules
from ..cooccurrence import constrained_datatype_components, cooccurrence_problem_message, unavoidable_targets_problems


# Document plumbing is not dataset payload. Role, not frequency, determines
# this exclusion: ubiquitous hl7:value remains a candidate.
_CDA_CANDIDATE_INFRASTRUCTURE = {
    "hl7:realmCode", "hl7:typeId", "hl7:templateId", "hl7:languageCode",
    "hl7:setId", "hl7:versionNumber", "hl7:confidentialityCode",
    "hl7:priorityCode", "hl7:reference", "hl7:statusCode", "@nullFlavor",
    "@classCode", "@moodCode", "@typeCode", "@determinerCode",
    "@contextControlCode",
}


_CDA_TARGET_CANDIDATE_POLICY = "cda-target-candidates-v2"


def _is_descendant_target(
    target: Mapping[str, Any], context_node: Mapping[str, Any],
) -> bool:
    context_locations = [str(value) for value in context_node.get("locations", [])]
    target_locations = [str(value) for value in target.get("locations", [])]
    if len(context_locations) == 1 and len(target_locations) == 1:
        root = context_locations[0]
        return target_locations[0].startswith(root + ".")
    root_path = str(context_node.get("path") or "").rstrip("/")
    target_path = str(target.get("path") or "")
    return bool(root_path and target_path.startswith(root_path + "/"))


def _is_same_or_descendant_target(
    target: Mapping[str, Any], context_node: Mapping[str, Any],
) -> bool:
    """Return whether two compiled nodes belong to one selected occurrence."""
    context_locations = [str(value) for value in context_node.get("locations", [])]
    target_locations = [str(value) for value in target.get("locations", [])]
    if len(context_locations) == 1 and len(target_locations) == 1:
        root, location = context_locations[0], target_locations[0]
        return location == root or location.startswith(root + ".")
    root_path = str(context_node.get("path") or "").rstrip("/")
    target_path = str(target.get("path") or "").rstrip("/")
    return bool(
        root_path
        and (target_path == root_path or target_path.startswith(root_path + "/"))
    )


def _candidate_source_roles(target: Mapping[str, Any]) -> set[str]:
    """Return the exact compiler-source roles behind one target."""
    return {
        role.strip()
        for item in target.get("provenance", [])
        if isinstance(item, Mapping)
        for role in str(item.get("source") or "").split("+")
        if role.strip()
    }


def _candidate_target_role(target: Mapping[str, Any]) -> str:
    role = str(target.get("element_name") or "")
    if role:
        return role
    return str(target.get("path") or "").rsplit("/", 1)[-1]


def _location_order(value: Any) -> tuple[int, ...]:
    try:
        return tuple(int(part) for part in str(value or "").split(".") if part)
    except ValueError:
        return ()


def _cda_target_candidate_pool(
    cda: Mapping[str, Any],
) -> dict[str, Mapping[str, Any]]:
    """Return reviewable payload leaves without treating them as evidence.

    Unlike the coverage-headline filter, this inventory retains CDA/RIM
    structural children such as ``associatedEntity/id``. Scalar datatype
    descendants are payload candidates; other datatype plumbing and fixed
    document infrastructure remain excluded.
    """
    result: dict[str, Mapping[str, Any]] = {}
    targets = cda.get("targets", {})
    constrained_components = constrained_datatype_components(cda)
    for name, target in targets.items() if isinstance(targets, Mapping) else ():
        if not isinstance(target, Mapping):
            continue
        source_roles = _candidate_source_roles(target)
        datatype_payload = bool(
            target.get("datatype_derived")
            and target.get("kind") == "element"
            and isinstance(target.get("value_representation"), Mapping)
            and target.get("value_representation", {}).get("kind")
            and str(name) in constrained_components
        )
        payload_source = (
            not target.get("datatype_derived")
            or ("cda-rim" in source_roles and "datatype" not in source_roles)
            or datatype_payload
        )
        if (
            target.get("writable")
            and len(target.get("locations", [])) == 1
            and not target.get("prohibited")
            and not target.get("fixed")
            and not target.get("conditional_fixed")
            and target.get("system_value") is None
            and payload_source
            and _candidate_target_role(target)
            not in _CDA_CANDIDATE_INFRASTRUCTURE
        ):
            result[str(name)] = target
    return result


def _template_occurrence(
    cda: Mapping[str, Any], target: Mapping[str, Any],
) -> tuple[str, str]:
    """Identify the nearest concrete contained-template occurrence."""
    template_id = str(target.get("template_id") or "")
    locations = [str(value) for value in target.get("locations", [])]
    document = cda.get("document", [])
    if len(locations) != 1 or not isinstance(document, list):
        return template_id, ""
    items: list[Any] = document
    current: Mapping[str, Any] | None = None
    occurrence = ""
    prefix: list[str] = []
    for token in locations[0].split("."):
        try:
            index = int(token)
            if index >= 100000:
                attributes = current.get("attributes", []) if current else []
                node = attributes[index - 100000]
            else:
                node = items[index]
        except (IndexError, TypeError, ValueError):
            break
        if not isinstance(node, Mapping):
            break
        current = node
        prefix.append(token)
        if (
            node.get("kind") == "template"
            and str(node.get("template_id") or "") == template_id
        ):
            occurrence = ".".join(prefix)
        children = node.get("children", [])
        items = children if isinstance(children, list) else []
    return template_id, occurrence or "document"


def _possible_target_inventory(
    field: Mapping[str, Any],
    context: Mapping[str, Any] | None,
    cda: Mapping[str, Any],
    claimed_by: Mapping[str, list[str]],
    occurrence_claims: Mapping[tuple[str, str], list[tuple[str, str]]],
) -> dict[str, Any] | None:
    """List type-compatible descendants for a human mapping decision."""
    if not isinstance(context, Mapping):
        return None
    context_node = context.get("node", {})
    if (
        not isinstance(context_node, Mapping)
        or len(context_node.get("locations", [])) != 1
    ):
        return None
    model_type = str(field.get("type") or "")
    if not model_type:
        return None
    pool = _cda_target_candidate_pool(cda)
    unavoidable = unavoidable_targets_problems(cda, list(pool))
    items: list[dict[str, Any]] = []
    for name, target in pool.items():
        if (
            not _is_descendant_target(target, context_node)
            or not target_type_match(model_type, target)
        ):
            continue
        occurrence = _template_occurrence(cda, target)
        exact_claims = sorted(set(claimed_by.get(name, [])))
        instance_claims: dict[str, set[str]] = defaultdict(set)
        for claimed_target, field_path in occurrence_claims.get(occurrence, []):
            if claimed_target != name:
                instance_claims[claimed_target].add(field_path)
        value_set_bindings = target.get("value_set_bindings", [])
        source_repeat_depth = len(field.get("repeat_chain", []))
        target_repeats = [
            str(value) for value in target.get("repeat_ancestors", [])
        ]
        conformance_conflicts = [
            {
                **problem,
                "message": cooccurrence_problem_message(problem),
            }
            for problem in unavoidable.get(name, [])
        ]
        items.append({
            "target": name,
            "template": {
                "id": str(target.get("template_id") or ""),
                "effective_date": str(
                    target.get("template_effective_date") or ""
                ),
                "name": str(target.get("template_name") or ""),
                "display_name": str(
                    target.get("template_display_name") or ""
                ),
                "description": str(
                    target.get("template_description") or ""
                ),
                "location": occurrence[1],
            },
            "path": str(target.get("path") or ""),
            "datatype": str(target.get("datatype") or ""),
            "cardinality": {
                "min": target.get("min"), "max": target.get("max"),
            },
            "conformance": str(target.get("conformance") or ""),
            "description": str(target.get("description") or ""),
            "bound_value_sets": list(value_set_bindings),
            "non_null_requires": [
                str(value) for value in target.get("non_null_requires", [])
            ],
            "repeat_ancestors": target_repeats,
            "requires_occurrence_rule": (
                source_repeat_depth != len(target_repeats)
            ),
            "claimed_by": exact_claims,
            "already_claimed": bool(exact_claims),
            "conformance_conflicts": conformance_conflicts,
            "containing_instance_claimed_by": [
                {"target": claimed_target, "fields": sorted(paths)}
                for claimed_target, paths in sorted(instance_claims.items())
            ],
            "available": not exact_claims and not conformance_conflicts,
        })
    items.sort(key=lambda item: (
        _location_order(item["template"].get("location")),
        str(item["template"].get("display_name") or ""),
        str(item["template"].get("id") or ""),
        str(item.get("path") or ""),
        str(item.get("target") or ""),
    ))
    if not items:
        return None
    return {
        "policy": _CDA_TARGET_CANDIDATE_POLICY,
        "context_target": str(context.get("target") or ""),
        "document_pool_size": len(pool),
        "items": items,
    }


def _mapping_target_claims(
    fields: Mapping[str, Any], cda: Mapping[str, Any],
) -> tuple[
    dict[str, list[str]],
    dict[tuple[str, str], list[tuple[str, str]]],
]:
    """Index direct and structured field selections by physical CDA target."""
    claimed_by: dict[str, list[str]] = defaultdict(list)
    occurrence_claims: dict[
        tuple[str, str], list[tuple[str, str]]
    ] = defaultdict(list)
    targets = cda.get("targets", {})
    for field_path, selection in fields.items():
        for rule in mapping_rules(selection):
            target_name = cda_target_name(rule)
            target = (
                targets.get(target_name, {})
                if isinstance(targets, Mapping) else {}
            )
            if not target_name or not isinstance(target, Mapping) or not target:
                continue
            claimed_by[target_name].append(str(field_path))
            occurrence_claims[_template_occurrence(cda, target)].append(
                (target_name, str(field_path))
            )
    return dict(claimed_by), dict(occurrence_claims)

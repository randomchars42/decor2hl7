"""Direct, terminology and formal-path candidate generation."""

from __future__ import annotations
import re
from collections import defaultdict
from typing import Any, Iterable, Mapping
from .text import normalize_match_text as _norm
from ...lib.domain import accepted_values
from ..cda_semantics import base_datatype, direct_compatibility, payload_match, required_value_set_ids, transformed_compatibility, type_match
from ...lib.value_representation import ValueRepresentationKind
from .evidence import FORMAL_ORIGIN_REVERSE_EDGES, RELATIONSHIP_EDGE_PREFIX, _concept_evidence_paths, _edge_confidence
from .inventory import _is_descendant_target, _is_same_or_descendant_target


CONFIDENCE = {"CONTEXT": 0, "WEAK": 1, "MEDIUM": 2, "STRONG": 3}


GENERIC_SHORTNAMES = {
    "zeitpunkt", "zeitraum", "code", "wert", "name", "identifikation",
    "untersuchungsregion", "definitorischer_link", "agens", "status",
    "gultigkeit", "version", "typ", "art",
}


def _names_agree(left: str | None, right: str | None) -> bool:
    a, b = _norm(left or ""), _norm(right or "")
    if not a or not b:
        return False
    return a == b or (min(len(a), len(b)) >= 10 and (a.startswith(b[:10]) or b.startswith(a[:10])))


def _xpath_shape(value: str) -> str:
    value = re.sub(r"\[[^\]]*\]", "", value or "")
    value = value.replace("cda:", "hl7:").strip("/")
    return re.sub(r"/+", "/", value)


def _implementation_candidates(
    field: Mapping[str, Any],
    implementations: Mapping[str, list[dict[str, str]]],
    cda: Mapping[str, Any],
) -> list[dict[str, Any]]:
    concept_id = str(field.get("concept") or "")
    rows = implementations.get(concept_id, [])
    if not rows:
        return []
    targets = _renderable_targets(cda)
    result: list[dict[str, Any]] = []
    for row in rows:
        full = _xpath_shape(row.get("xpath") or "")
        base = _xpath_shape(row.get("template_xpath") or "")
        relative = full
        if base and (full == base or full.startswith(base + "/")):
            relative = full[len(base):].strip("/")
        tid = row.get("template_id") or ""
        effective = row.get("effective_date") or ""
        matches: list[tuple[str, Mapping[str, Any], bool]] = []
        for name, target in targets.items():
            if tid and str(target.get("template_id") or "") != tid:
                continue
            target_path = _xpath_shape(str(target.get("path") or ""))
            if (
                target_path not in {relative, full}
                and not full.endswith("/" + target_path)
            ):
                continue
            shifted = bool(effective and str(target.get("template_effective_date") or "") != effective)
            matches.append((name, target, shifted))
        exact = [item for item in matches if not item[2]]
        chosen = exact or matches
        for name, target, shifted in chosen:
            compatible, reasons = direct_compatibility(field, target, explicit_path=True)
            result.append(_candidate(
                name, target,
                [f"XPATH{'_VERSION' if shifted else ''}({tid or 'document'})"],
                "MEDIUM" if shifted else "STRONG",
                112 if shifted else 125,
                kind="XPATH",
                actionable=compatible,
                warnings=(reasons if not compatible else []),
            ))
    return result


def _renderable_targets(cda: Mapping[str, Any]) -> dict[str, Mapping[str, Any]]:
    return {
        str(name): target
        for name, target in cda.get("targets", {}).items()
        if target.get("renderable", True)
        and not target.get("prohibited")
        and len(target.get("locations", [])) == 1
    }


def _target_indexes(
    cda: Mapping[str, Any],
) -> tuple[
    dict[str, list[tuple[str, Mapping[str, Any]]]],
    dict[tuple[str, str], list[tuple[str, Mapping[str, Any]]]],
    dict[str, list[tuple[str, Mapping[str, Any]]]],
]:
    by_vs: dict[str, list[tuple[str, Mapping[str, Any]]]] = defaultdict(list)
    by_code: dict[tuple[str, str], list[tuple[str, Mapping[str, Any]]]] = defaultdict(list)
    by_template: dict[str, list[tuple[str, Mapping[str, Any]]]] = defaultdict(list)
    for name, target in _renderable_targets(cda).items():
        by_template[str(target.get("template_id") or "")].append((name, target))
        for oid in required_value_set_ids(target):
            by_vs[str(oid)].append((name, target))
        for code in target.get("codes", []):
            if code.get("code") and code.get("code_system"):
                by_code[(str(code["code"]), str(code["code_system"]))].append((name, target))
    return by_vs, by_code, by_template


def _type_match(model_type: str, cda_type: str | None) -> bool:
    return type_match(model_type, cda_type)


def _is_payload(model_type: str, target: Mapping[str, Any]) -> bool:
    return payload_match(model_type, target)


def _direct(
    field: Mapping[str, Any],
    target: Mapping[str, Any],
    *,
    cda: Mapping[str, Any] | None = None,
    occurrence_mapping: Mapping[str, Any] | None = None,
    transform: Mapping[str, Any] | None = None,
) -> tuple[bool, list[str]]:
    if not field.get("type"):
        return True, []
    compatible, reasons = (
        transformed_compatibility(field, target, transform)
        if transform else direct_compatibility(field, target)
    )
    if cda is not None and occurrence_mapping is not None:
        # Candidate selection must use the same occurrence contract as runtime
        # validation.  A for_each rule may bind one source repeat below a
        # shared target container, so raw repeat-depth equality is too strict.
        from ..bindings import for_each_target_positions

        if for_each_target_positions(
            field, target, cda, occurrence_mapping
        ) is not None:
            reasons = [
                reason for reason in reasons
                if not reason.startswith("dataset has ")
            ]
            compatible = not reasons
    return compatible, reasons


def _rim_slots(target: Mapping[str, Any]) -> set[tuple[str, str]]:
    """Return XSD structural slots recorded in a target's provenance."""
    target_path = _xpath_shape(str(target.get("path") or ""))
    return {
        (str(item.get("datatype") or ""), str(item.get("datatype_part") or ""))
        for item in target.get("provenance", [])
        if isinstance(item, Mapping)
        and item.get("datatype") and item.get("datatype_part")
        and "cda-rim" in str(item.get("source") or "")
        and _xpath_shape(str(item.get("path") or "")) == target_path
    }


def _association_reference_targets(
    association: Mapping[str, Any], cda: Mapping[str, Any],
) -> list[Mapping[str, Any]]:
    template_id = str(association.get("template_id") or "")
    element_id = str(association.get("element_id") or "")
    return [
        target for target in cda.get("targets", {}).values()
        if str(target.get("template_id") or "") == template_id
        and str(target.get("element_id") or "") == element_id
    ]


def _association_slots(
    association: Mapping[str, Any], cda: Mapping[str, Any],
) -> set[tuple[str, str]]:
    """Resolve an associated legacy element to one CDA/RIM base slot.

    Legacy profiles frequently use different element ids from the active
    profile.  Their XML path identifies possible compiled nodes; the actual
    projection key is the XSD-derived owning class + particle, never the leaf
    spelling alone.
    """
    references = _association_reference_targets(association, cda)
    slots = set().union(*(_rim_slots(target) for target in references)) if references else set()
    if slots:
        return slots
    reference_paths = {
        _xpath_shape(str(target.get("path") or ""))
        for target in references if target.get("path")
    }
    reference_types: set[str] = set()
    for target in references:
        if not target.get("datatype"):
            continue
        try:
            reference_types.add(base_datatype(target.get("datatype")))
        except KeyError:
            # Structural CDA/RIM classes are not HL7 V3 scalar datatypes and
            # cannot establish a scalar projection slot on their own.
            continue
    for target in cda.get("targets", {}).values():
        target_path = _xpath_shape(str(target.get("path") or ""))
        if not target_path or not any(
            target_path == path or target_path.endswith("/" + path)
            for path in reference_paths
        ):
            continue
        if reference_types and base_datatype(target.get("datatype")) not in reference_types:
            continue
        slots.update(_rim_slots(target))
    return slots


def _projected_association_targets(
    association: Mapping[str, Any],
    cda: Mapping[str, Any],
    context: Mapping[str, Any] | None,
) -> list[tuple[str, Mapping[str, Any]]]:
    slots = _association_slots(association, cda)
    # More than one structural slot means the legacy element cannot be
    # projected without guessing which CDA/RIM particle it represented.
    if len(slots) != 1:
        return []
    slot = next(iter(slots))
    context_node = context.get("node", {}) if isinstance(context, Mapping) else {}
    result = [
        (str(name), target)
        for name, target in _renderable_targets(cda).items()
        if slot in _rim_slots(target)
        and (
            not context_node
            or _is_descendant_target(target, context_node)
        )
    ]
    if len(result) == 1:
        return result
    if result and context_node:
        context_locations = [
            str(value) for value in context_node.get("locations", [])
        ]
        if len(context_locations) == 1:
            prefix_depth = len(context_locations[0].split("."))
            ranked = sorted(
                (
                    len(str(target.get("locations", [""])[0]).split("."))
                    - prefix_depth,
                    name,
                    target,
                )
                for name, target in result
            )
            if len(ranked) == 1 or ranked[0][0] < ranked[1][0]:
                return [(ranked[0][1], ranked[0][2])]
    return []


def _candidate(
    name: str,
    target: Mapping[str, Any],
    chain: list[str],
    confidence: str,
    score: int,
    *,
    kind: str,
    actionable: bool = True,
    mode: str = "value",
    via: str | None = None,
    via_name: str | None = None,
    warnings: list[str] | None = None,
    mapping: Any = None,
    suggested: bool = False,
) -> dict[str, Any]:
    result = {
        "target": name,
        "node": target,
        "chain": chain,
        "confidence": confidence,
        "score": score,
        "kind": kind,
        "actionable": actionable,
        "mode": mode,
        "via": via,
        "via_name": via_name,
        "warnings": warnings or [],
        "mapping": mapping,
    }
    if suggested:
        result["suggested"] = True
    return result


def _ta_candidates(
    field: Mapping[str, Any],
    graph: Mapping[str, set[tuple[str, str]]],
    associations: list[dict[str, Any]],
    concept_names: Mapping[str, str],
    cda: Mapping[str, Any],
    context: Mapping[str, Any] | None = None,
    occurrence_mapping: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    association_index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for association in associations:
        association_index[str(association.get("concept") or "")].append(
            association
        )
    concept_id = str(field.get("concept") or "")
    evidence_paths = _concept_evidence_paths(concept_id, graph)
    source_index = cda.get("source_index", {})
    targets = cda.get("targets", {})
    result: list[dict[str, Any]] = []
    for related, path in evidence_paths:
        for association in association_index.get(related, []):
            template_id = str(association.get("template_id") or "")
            effective = str(association.get("effective_date") or "")
            element_id = str(association.get("element_id") or "")
            names = list(source_index.get(f"{template_id}|ID:{element_id}", []))
            if not names:
                names = [
                    name for name, target in targets.items()
                    if str(target.get("template_id") or "") == template_id
                    and str(target.get("element_id") or "") == element_id
                ]
            direct = [
                (str(name), targets.get(name, {})) for name in names
                if targets.get(name, {}).get("renderable", True)
                and not targets.get(name, {}).get("prohibited")
                and len(targets.get(name, {}).get("locations", [])) == 1
            ]
            association_kind = str(association.get("kind") or "")
            context_node = (
                context.get("node", {})
                if isinstance(context, Mapping) else {}
            )
            outside_context: list[tuple[str, Mapping[str, Any]]] = []
            if (
                association_kind == "staticAssociation"
                and context_node
            ):
                outside_context = [
                    item for item in direct
                    if not _is_same_or_descendant_target(item[1], context_node)
                ]
                direct = [
                    item for item in direct
                    if _is_same_or_descendant_target(item[1], context_node)
                ]
            projected = False
            selected = direct
            if not selected:
                selected = _projected_association_targets(
                    association, cda, context
                )
                projected = bool(selected)
            for name, target in selected + outside_context:
                specialization = (
                    projected
                    or str(target.get("template_id") or "") != template_id
                )
                version_shift = (
                    not specialization and bool(effective)
                    and bool(target.get("template_effective_date"))
                    and str(target.get("template_effective_date")) != effective
                )
                confidence = _edge_confidence(path, version_shift or specialization)
                score = 100
                for edge, _ in path:
                    score -= (
                        25
                        if edge.startswith(RELATIONSHIP_EDGE_PREFIX)
                        else 12
                        if edge in FORMAL_ORIGIN_REVERSE_EDGES
                        else 3
                    )
                if version_shift:
                    score -= 8
                if specialization:
                    score -= 6
                chain = [edge for edge, _ in path]
                if association_kind == "staticAssociation":
                    chain.append("STATIC_ASSOC")
                else:
                    chain.append(
                        "TA_SPEC" if specialization else
                        "TA_VERSION" if version_shift else "TA"
                    )
                if projected:
                    slot = next(iter(_rim_slots(target)))
                    chain.append(f"CDA_RIM_SLOT({slot[0]}.{slot[1]})")
                transform = None
                systems = [
                    str(value) for value in association.get("code_systems", [])
                    if value
                ]
                if (
                    str(field.get("type") or "") == "code"
                    and not accepted_values(field)
                    and len(set(systems)) == 1
                ):
                    transform = {
                        "type": "code_system",
                        "code_system": systems[0],
                    }
                    chain.append(f"OPEN_CODE_SYSTEM({systems[0]})")
                actionable, direct_warnings = _direct(
                    field, target, cda=cda,
                    occurrence_mapping=occurrence_mapping,
                    transform=transform,
                )
                warnings: list[str] = list(direct_warnings)
                occurrence_mismatch = (name, target) in outside_context
                if occurrence_mismatch:
                    actionable = False
                    warnings.insert(
                        0,
                        "static association resolves outside the selected "
                        "CDA occurrence; explicit occurrence evidence required",
                    )
                if not actionable:
                    warning = "requires transform or a different CDA payload"
                    if warning not in warnings and not occurrence_mismatch:
                        warnings.insert(0, warning)
                relationship_path = any(
                    edge.startswith(RELATIONSHIP_EDGE_PREFIX)
                    for edge, _ in path
                )
                relationship_name_drift = bool(
                    relationship_path
                    and not _names_agree(
                        str(field.get("name") or ""),
                        concept_names.get(related),
                    )
                )
                if relationship_path:
                    # DECOR.xsd defines object relationships as implicit,
                    # unchecked hints. Their type remains useful provenance,
                    # but a relationship path cannot prove an executable
                    # dataset-to-template association.
                    actionable = False
                    warnings.append(
                        "ART-DECOR relationship is review evidence, not "
                        "formal concept inheritance"
                    )
                if relationship_name_drift:
                    score -= 20
                    warnings.append("relationship name drift")
                mapping = (
                    {"target": name, "transform": transform}
                    if transform is not None else None
                )
                candidate = _candidate(
                    name,
                    target,
                    chain,
                    confidence,
                    score,
                    kind=(
                        "STATIC_ASSOC_SLOT" if projected else
                        "STATIC_ASSOC" if association_kind == "staticAssociation"
                        else "TA"
                    ),
                    actionable=actionable,
                    via=related,
                    via_name=concept_names.get(related),
                    warnings=warnings,
                    mapping=mapping,
                )
                if relationship_path:
                    candidate["semantic_blocked"] = (
                        "relationship_requires_review"
                    )
                if occurrence_mismatch:
                    candidate["occurrence_mismatch"] = True
                result.append(candidate)
    return result


def _template_name_index(cda: Mapping[str, Any]) -> dict[str, set[str]]:
    index: dict[str, set[str]] = defaultdict(set)
    for target in _renderable_targets(cda).values():
        tid = str(target.get("template_id") or "")
        for value in (target.get("template_name"), target.get("template_display_name")):
            key = _norm(str(value or ""))
            if tid and len(key) >= 6:
                index[key].add(tid)
    return index


def _mapping_indexes(cda: Mapping[str, Any]) -> tuple[
    dict[str, list[tuple[str, Mapping[str, Any]]]],
    dict[tuple[str, str], list[tuple[str, Mapping[str, Any]]]],
    dict[str, list[tuple[str, Mapping[str, Any]]]],
    dict[str, set[str]],
]:
    by_vs, by_code, by_template = _target_indexes(cda)
    return by_vs, by_code, by_template, _template_name_index(cda)


def _principal_target(
    template_id: str,
    field: Mapping[str, Any],
    by_template: Mapping[str, list[tuple[str, Mapping[str, Any]]]],
) -> tuple[str, Mapping[str, Any]] | None:
    candidates = by_template.get(template_id, [])
    if not candidates:
        return None
    model_type = str(field.get("type") or "")
    if not model_type:
        # Dataset groups describe placement/occurrence structure.  A CDA/RIM
        # container may now carry its structural class as ``datatype`` after
        # model expansion, so datatype presence no longer distinguishes a
        # container from a scalar value.  Use the compiled representation
        # instead: explicit, non-writable elements with children are structural
        # candidates; generated datatype descendants and writable endpoints are
        # not.  The template root is the shallowest such candidate.
        containers = [
            item for item in candidates
            if item[1].get("kind") == "element"
            and item[1].get("renderable")
            and not item[1].get("writable")
            and not item[1].get("datatype_derived")
            and item[1].get("has_children")
        ]
        return min(
            containers,
            key=lambda item: len(str(item[1].get("path") or "")),
        ) if containers else None
    typed = [
        item for item in candidates
        if _is_payload(model_type, item[1]) and _type_match(model_type, item[1].get("datatype"))
    ]
    explicit = [item for item in typed if not item[1].get("datatype_derived")]
    if explicit:
        required = [
            item for item in explicit
            if item[1].get("mandatory") or int(item[1].get("min") or 0) >= 1
        ]
        # Template-name evidence locates a template.  When requiredness singles
        # out one compatible payload, prefer it to an optional narrative or
        # auxiliary leaf.  Preserve the established nearest-target behavior if
        # requiredness does not resolve the choice.
        if required:
            required_depth = min(
                str(item[1].get("path") or "").count("/")
                for item in required
            )
            nearest_required = [
                item for item in required
                if str(item[1].get("path") or "").count("/")
                == required_depth
            ]
            if len(nearest_required) == 1:
                return nearest_required[0]
        return min(explicit, key=lambda item: len(str(item[1].get("path") or "")))
    # A wildcard structural class exposes many type-compatible RIM children.
    # Datatype compatibility alone cannot decide that an unconstrained
    # realmCode, statusCode, or another generated slot carries this field.
    if len(typed) == 1:
        return typed[0]
    return None


def _name_candidates(
    path: str,
    field: Mapping[str, Any],
    cda: Mapping[str, Any],
    by_template: Mapping[str, list[tuple[str, Mapping[str, Any]]]],
    name_index: Mapping[str, set[str]],
) -> list[dict[str, Any]]:
    short = str(field.get("short_name") or path.rsplit(".", 1)[-1])
    if short.casefold() in GENERIC_SHORTNAMES:
        return []
    key = _norm(short)
    if len(key) < 6:
        return []
    tids: set[str] = set()
    for candidate, owners in name_index.items():
        if key == candidate:
            tids.update(owners)
        elif (
            min(len(key), len(candidate)) >= 7
            and abs(len(key) - len(candidate)) <= 8
            and (candidate.startswith(key) or key.startswith(candidate))
        ):
            tids.update(owners)
    result: list[dict[str, Any]] = []
    for tid in sorted(tids):
        selected = _principal_target(tid, field, by_template)
        if selected is None:
            continue
        name, target = selected
        result.append(_candidate(
            name,
            target,
            ["NAME"],
            "MEDIUM",
            85,
            kind="NAME",
            via=str(field.get("concept") or ""),
            via_name=str(field.get("name") or ""),
        ))
    return result


def _description_candidates(
    field: Mapping[str, Any], cda: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Weak bridge from dataset name to an ART-DECOR element description.

    This is intentionally lower-ranked than formal TA/NAME evidence.  It is
    useful when a newer specialized template retained the semantic description
    but no formal association was carried forward to its new template id.
    """
    wanted = _norm(str(field.get("name") or ""))
    model_type = str(field.get("type") or "")
    if len(wanted) < 6:
        return []
    matches: list[tuple[str, Mapping[str, Any]]] = []
    for name, target in _renderable_targets(cda).items():
        description = _norm(str(target.get("description") or ""))
        if not description or description != wanted:
            continue
        if model_type and (not _type_match(model_type, target.get("datatype")) or not _is_payload(model_type, target)):
            continue
        matches.append((name, target))

    # Description prose is not an identifier.  Only use it as executable
    # evidence when the exact description + datatype/payload constraints select
    # one unique current target.  Generic labels such as ``Zeitpunkt`` occur in
    # many unrelated observations and must remain contextual evidence instead.
    unique = {name: target for name, target in matches}
    if len(unique) != 1:
        return []
    name, target = next(iter(unique.items()))
    return [_candidate(
        name, target, ["DESC"], "WEAK", 65, kind="DESC",
        via=str(field.get("concept") or ""), via_name=str(field.get("name") or ""),
    )]


def _vocabulary_candidates(
    field: Mapping[str, Any],
    by_vs: Mapping[str, list[tuple[str, Mapping[str, Any]]]],
    by_code: Mapping[tuple[str, str], list[tuple[str, Mapping[str, Any]]]],
    by_template: Mapping[str, list[tuple[str, Mapping[str, Any]]]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    model_type = str(field.get("type") or "")
    formal = field.get("formal_terminology", {})
    source_binding_complete = not (
        isinstance(formal, Mapping)
        and str(formal.get("status") or "") == "unresolved"
    )
    value_sets = {str(value) for value in field.get("value_sets", [])}
    terms = {
        (str(code.get("code")), str(code.get("code_system")))
        for code in field.get("codes", [])
        if code.get("code") and code.get("code_system")
    }

    vs_hits: list[tuple[str, Mapping[str, Any], str]] = []
    for oid in sorted(value_sets):
        for name, target in by_vs.get(oid, []):
            vs_hits.append((name, target, oid))
            actionable, warnings = _direct(field, target)
            if not source_binding_complete:
                actionable = False
                warnings = [
                    *warnings,
                    "source ValueSet membership is unresolved; shared binding identity is review evidence only",
                ]
            result.append(_candidate(
                name, target, [f"VS({oid})"], "WEAK", 55, kind="VS",
                actionable=actionable, warnings=warnings,
            ))

    term_hits: list[tuple[str, Mapping[str, Any], tuple[str, str]]] = []
    term_by_template: dict[str, list[tuple[str, Mapping[str, Any], tuple[str, str]]]] = defaultdict(list)
    for term in sorted(terms):
        for name, target in by_code.get(term, []):
            row = (name, target, term)
            term_hits.append(row)
            term_by_template[str(target.get("template_id") or "")].append(row)

    # Code and value-set evidence in the same template is stronger than either
    # one alone even when they constrain different elements (e.g. code locates
    # the observation while the value set constrains its value).
    for name, target, oid in vs_hits:
        locators = term_by_template.get(str(target.get("template_id") or ""), [])
        if locators:
            labels = ",".join(sorted({term[0] for _, _, term in locators}))
            actionable, warnings = _direct(field, target)
            if not source_binding_complete:
                actionable = False
                warnings = [
                    *warnings,
                    "source ValueSet membership is unresolved; shared binding identity is review evidence only",
                ]
            result.append(_candidate(
                name,
                target,
                [f"TERM({labels})", f"VS({oid})"],
                "MEDIUM",
                80,
                kind="TERM+VS",
                actionable=actionable, warnings=warnings,
            ))

    # Terminology can locate a template; datatype + payload position can then
    # identify the value-bearing element.  This avoids writing a numeric value
    # into hl7:code merely because the observation's code matched.
    for template_id, locators in term_by_template.items():
        locator_names = {name for name, _, _ in locators}
        payloads = [
            (name, target) for name, target in by_template.get(template_id, [])
            if name not in locator_names
            and _type_match(model_type, target.get("datatype"))
            and _is_payload(model_type, target)
        ]
        explicit_payloads = [
            item for item in payloads if not item[1].get("datatype_derived")
        ]
        if explicit_payloads:
            payloads = explicit_payloads
        unique_payloads = {name: target for name, target in payloads}
        if len(unique_payloads) == 1:
            name, target = next(iter(unique_payloads.items()))
            labels = ",".join(sorted({term[0] for _, _, term in locators}))
            result.append(_candidate(
                name,
                target,
                [f"TERM({labels})", f"DT({model_type})"],
                "WEAK",
                60,
                kind="TERM+DT",
            ))

    for name, target, term in term_hits:
        if model_type == "code" and _type_match("code", target.get("datatype")) and _is_payload("code", target):
            result.append(_candidate(
                name, target, [f"TERM({term[0]})"], "WEAK", 50, kind="TERM"
            ))
        elif model_type == "boolean" and _type_match("boolean", target.get("datatype")):
            result.append(_candidate(
                name,
                target,
                [f"TERM({term[0]})"],
                "WEAK",
                50,
                kind="TERM",
                mode="presence",
                warnings=["boolean represented by coded target presence"],
            ))
        else:
            # Keep non-actionable terminology evidence in the report, but do
            # not let it become executable configuration on its own.
            result.append(_candidate(
                name,
                target,
                [f"TERM({term[0]})"],
                "WEAK",
                35,
                kind="TERM",
                actionable=False,
            ))
    return result


def _schematron_constraint_candidates(
    field: Mapping[str, Any],
    candidates: Iterable[Mapping[str, Any]],
    cda: Mapping[str, Any],
    occurrence_mapping: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Strengthen an existing bridge with generated structural evidence.

    A Schematron constraint is never a semantic bridge by itself.  It may only
    confirm that an already identified leaf is required or governed by an
    explicit ValueSet, and direct compatibility must still hold.
    """
    result: list[dict[str, Any]] = []
    formal = field.get("formal_terminology", {})
    source_terminology_unresolved = bool(
        isinstance(formal, Mapping)
        and str(formal.get("status") or "") == "unresolved"
    )
    for candidate in candidates:
        confidence = str(candidate.get("confidence") or "")
        if confidence not in {"WEAK", "MEDIUM"}:
            continue
        target = candidate.get("node", {})
        if not isinstance(target, Mapping):
            continue
        supporting = sorted({
            str(item.get("kind") or "")
            for item in target.get("schematron_constraints", [])
            if isinstance(item, Mapping)
            and item.get("kind") in {"required", "value_set"}
        })
        if not supporting:
            continue
        compatible, warnings = _direct(
            field, target, cda=cda, occurrence_mapping=occurrence_mapping,
            transform=(
                candidate.get("mapping", {}).get("transform")
                if isinstance(candidate.get("mapping"), Mapping) else None
            ),
        )
        strengthened = dict(candidate)
        strengthened.update({
            "chain": list(candidate.get("chain", [])) + [
                "SCHEMATRON_CONSTRAINT(" + ",".join(supporting) + ")"
            ],
            "confidence": "MEDIUM" if confidence == "WEAK" else "STRONG",
            "score": int(candidate.get("score") or 0) + 5,
            "kind": "SCHEMATRON_CONSTRAINT",
            "actionable": bool(
                not source_terminology_unresolved
                and not candidate.get("occurrence_mismatch")
                and not candidate.get("semantic_blocked")
                and (candidate.get("actionable") or compatible)
            ),
            "warnings": list(dict.fromkeys(
                list(candidate.get("warnings", []))
                + ([] if candidate.get("actionable") else warnings)
            )),
        })
        result.append(strengthened)
    return result


def _deduplicate(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    unique: dict[tuple[str, tuple[str, ...], str], dict[str, Any]] = {}
    for row in candidates:
        key = row["target"], tuple(row["chain"]), str(row.get("mode") or "value")
        old = unique.get(key)
        if old is None or (row["score"], CONFIDENCE[row["confidence"]], row["actionable"]) > (
            old["score"], CONFIDENCE[old["confidence"]], old["actionable"]
        ):
            unique[key] = row
    return sorted(
        unique.values(),
        key=lambda row: (row["actionable"], row["score"], CONFIDENCE[row["confidence"]]),
        reverse=True,
    )


def _words(value: str) -> set[str]:
    parts = re.findall(r"[A-Za-zÄÖÜäöüß]+", value or "")
    words: set[str] = set()
    for part in parts:
        norm = _norm(part)
        if len(norm) >= 5:
            words.add(norm)
            words.add(norm[:5])
    return words


def _template_semantic_words(field: Mapping[str, Any]) -> set[str]:
    values = [str(field.get("name") or ""), str(field.get("short_name") or "")]
    for code in field.get("codes", []):
        if isinstance(code, Mapping):
            values.append(str(code.get("display_name") or ""))
    return set().union(*(_words(value) for value in values)) if values else set()


def _template_ids_for_transform(
    field: Mapping[str, Any], candidates: list[dict[str, Any]], cda: Mapping[str, Any]
) -> list[tuple[str, str]]:
    # Existing formal/terminology evidence is the preferred template locator.
    ordered: list[tuple[str, str]] = []
    for candidate in candidates:
        if (
            candidate.get("occurrence_mismatch")
            or candidate.get("semantic_blocked")
            == "relationship_requires_review"
        ):
            continue
        target = candidate.get("node", {})
        tid = str(target.get("template_id") or "")
        if tid and all(item[0] != tid for item in ordered):
            ordered.append((tid, candidate.get("confidence") or "WEAK"))
    if ordered:
        return ordered

    # If no bridge exists, allow a unique semantic template-name match using
    # the field name plus published terminology display names.  This recovers
    # cases such as Tetanusschutz ↔ Immunisierung Clostridium tetani without
    # hard-coding clinical OIDs.
    field_words = _template_semantic_words(field)
    scores: dict[str, tuple[int, str]] = {}
    for target in cda.get("targets", {}).values():
        if not target.get("renderable") or len(target.get("locations", [])) != 1:
            continue
        if not str(target.get("path") or "").endswith("/@negationInd"):
            continue
        tid = str(target.get("template_id") or "")
        label = f"{target.get('template_name') or ''} {target.get('template_display_name') or ''}"
        overlap = len(field_words & _words(label))
        if overlap:
            scores[tid] = max(scores.get(tid, (0, "")), (overlap, label))
    if not scores:
        return []
    best = max(score for score, _ in scores.values())
    winners = [tid for tid, (score, _) in scores.items() if score == best]
    return [(winners[0], "MEDIUM")] if best >= 2 and len(winners) == 1 else []


def _option_class(label: str) -> str:
    text = _norm(label)
    raw = (label or "").casefold()
    if any(token in raw for token in ("unbekannt", "nicht erhebbar", "unknown", "nicht bekannt", "unklar")):
        return "unknown"
    if re.search(r"\b(nicht|kein|keine|keinen|ohne|not|no)\b", raw):
        return "negative"
    return "positive"


def _semantic_transform_candidates(
    field: Mapping[str, Any], candidates: list[dict[str, Any]], cda: Mapping[str, Any]
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    targets = cda.get("targets", {})
    template_ids = _template_ids_for_transform(field, candidates, cda)

    # 1) Coded state represented by CDA negationInd (+ optional nullFlavor).
    options = list(accepted_values(field))
    if options:
        classes = {label: _option_class(str(label)) for label in options}
        polar_states = [
            kind for kind in classes.values() if kind in {"positive", "negative"}
        ]
        # negationInd represents the polarity of one statement.  It cannot
        # carry a multi-valued clinical domain merely because one of its labels
        # happens to contain "not", "none", or "without".  Admit only a
        # binary positive/negative state (plus an optional unknown state).
        if sorted(polar_states) == ["negative", "positive"]:
            for tid, confidence in template_ids:
                negations = [
                    (name, target) for name, target in targets.items()
                    if target.get("renderable") and len(target.get("locations", [])) == 1
                    and str(target.get("template_id") or "") == tid
                    and str(target.get("path") or "").endswith("/@negationInd")
                ]
                explicit_negations = [
                    item for item in negations if not item[1].get("datatype_derived")
                ]
                if explicit_negations:
                    negations = explicit_negations
                if len(negations) != 1:
                    continue
                neg_name, neg_target = negations[0]
                enum_map = {
                    label: (False if kind in {"positive", "unknown"} else True)
                    for label, kind in classes.items()
                }
                rules: list[dict[str, Any]] = [{
                    "target": neg_name,
                    "transform": {"type": "enum", "map": enum_map},
                }]
                unknown = [label for label, kind in classes.items() if kind == "unknown"]
                if unknown:
                    nulls = [
                        (name, target) for name, target in targets.items()
                        if target.get("renderable") and len(target.get("locations", [])) == 1
                        and str(target.get("template_id") or "") == tid
                        and str(target.get("path") or "").endswith("/@nullFlavor")
                    ]
                    explicit_nulls = [
                        item for item in nulls if not item[1].get("datatype_derived")
                    ]
                    if explicit_nulls:
                        nulls = explicit_nulls
                    if len(nulls) == 1:
                        null_map = {label: ("NI" if label in unknown else None) for label in options}
                        rules.append({"target": nulls[0][0], "transform": {"type": "enum", "map": null_map}})
                result.append(_candidate(
                    neg_name, neg_target,
                    ["SEMANTIC_STATE", "TRANSFORM(enum→negationInd)"],
                    # A positive/negative source enumeration plus one formally
                    # located explicit negationInd is stronger payload evidence
                    # than a template-name match to an unrelated generated
                    # coded slot such as statusCode.
                    confidence, 98 if confidence == "MEDIUM" else 72,
                    kind="TRANSFORM", actionable=True, mapping=rules,
                    warnings=["generated from dataset state labels and CDA negation semantics"],
                ))
                break

    # 1b) A boolean dataset field can represent presence/absence of a uniquely
    # located coded act.  The target template supplies the clinical code; CDA
    # negationInd supplies the boolean representation.
    if str(field.get("type") or "") == "boolean":
        from ..bindings import presence_target_complete

        found_negation = False
        for tid, confidence in template_ids:
            negations = [
                (name, target) for name, target in targets.items()
                if target.get("writable") and len(target.get("locations", [])) == 1
                and str(target.get("template_id") or "") == tid
                and str(target.get("path") or "").endswith("/@negationInd")
            ]
            explicit_negations = [
                item for item in negations if not item[1].get("datatype_derived")
            ]
            if explicit_negations:
                negations = explicit_negations
            if len(negations) != 1:
                continue
            name, target = negations[0]
            transform = {"type": "not"}
            compatible, reasons = transformed_compatibility(
                field, target, transform,
            )
            if compatible:
                result.append(_candidate(
                    name, target,
                    ["SEMANTIC_ACT", "TRANSFORM(boolean→negationInd)"],
                    confidence, 97 if confidence == "MEDIUM" else 73,
                    kind="BOOLEAN_PRESENCE", actionable=True,
                    mapping={"target": name, "transform": transform},
                    warnings=[
                        "coded act presence represented by inverse CDA negationInd"
                    ],
                ))
                found_negation = True
                break

        # Some optional statements express a boolean solely through their
        # occurrence: when present, every clinical payload is fixed by the
        # template.  A direct source terminology association may locate that
        # template even though it deliberately exposes no writable value.
        # Keep this as an explicit presence assignment to the structural root;
        # it is not a scalar CDA value target.
        if not found_negation:
            exact_terms = {
                (str(code.get("code") or ""), str(code.get("code_system") or ""))
                for code in field.get("codes", [])
                if isinstance(code, Mapping)
                and str(code.get("equivalence") or "equal") == "equal"
                and code.get("code") and code.get("code_system")
            }
            for tid, _ in template_ids:
                fixed_terms = {
                    (str(code.get("code") or ""), str(code.get("code_system") or ""))
                    for target in targets.values()
                    if str(target.get("template_id") or "") == tid
                    for code in target.get("codes", [])
                    if isinstance(code, Mapping)
                    and code.get("code") and code.get("code_system")
                }
                roots = [
                    (name, target) for name, target in targets.items()
                    if str(target.get("template_id") or "") == tid
                    and target.get("kind") == "element"
                    and target.get("renderable")
                    and target.get("has_children")
                    and len(target.get("locations", [])) == 1
                    and "/" not in str(target.get("path") or "")
                ]
                if not exact_terms & fixed_terms or len(roots) != 1:
                    continue
                name, target = roots[0]
                if not presence_target_complete(cda, target):
                    continue
                result.append(_candidate(
                    name, target,
                    ["TERM(EXACT)", "ARTDECOR_FIXED_STATEMENT", "PRESENCE(boolean)"],
                    "MEDIUM", 96, kind="CONDITIONAL_PRESENCE",
                    actionable=True,
                    mapping={"target": name, "mode": "presence"},
                    warnings=[
                        "boolean true emits the optional fixed statement; false omits it"
                    ],
                ))
                break

    # 2) Coded ordinal represented as PQ/INT/REAL score.
    ordinal_map = {
        str(label): info.get("ordinal")
        for label, info in accepted_values(field).items()
        if isinstance(info, Mapping) and info.get("ordinal") is not None
    }
    if len(ordinal_map) >= 2:
        for tid, locator_confidence in template_ids:
            formally_located = {
                str(candidate.get("target") or ""): candidate.get("node", {})
                for candidate in candidates
                if str(candidate.get("node", {}).get("template_id") or "") == tid
                and candidate.get("node", {}).get("writable")
                and candidate.get("node", {}).get("value_representation", {}).get("kind")
                == ValueRepresentationKind.QUANTITY.value
            }
            numeric = list(formally_located.items()) or [
                (name, target) for name, target in targets.items()
                if target.get("writable") and len(target.get("locations", [])) == 1
                and str(target.get("template_id") or "") == tid
                and target.get("value_representation", {}).get("kind")
                == ValueRepresentationKind.QUANTITY.value
            ]
            explicit_numeric = [
                item for item in numeric if not item[1].get("datatype_derived")
            ]
            if explicit_numeric:
                numeric = explicit_numeric
            if len(numeric) != 1:
                continue
            name, target = numeric[0]
            ordinal_transform: dict[str, Any] = {
                "type": "ordinal", "map": ordinal_map,
            }
            rule = {"target": name, "transform": ordinal_transform}
            compatible, reasons = transformed_compatibility(
                field, target, ordinal_transform
            )
            if compatible:
                result.append(_candidate(
                    name, target,
                    ["TERM/TEMPLATE", "TRANSFORM(ordinal→score)"],
                    "MEDIUM" if locator_confidence in {"MEDIUM", "STRONG"} else "WEAK",
                    76, kind="TRANSFORM", actionable=True, mapping=rule,
                    warnings=[
                        "ordinal score derived from leading option ranks or "
                        "explicit rank/score wording"
                    ]
                ))
                break
    return result

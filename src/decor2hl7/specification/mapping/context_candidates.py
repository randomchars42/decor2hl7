"""Contextual candidates and candidate collection."""

from __future__ import annotations
import re
import unicodedata
from pathlib import Path
from typing import Any, Mapping
from .text import normalize_match_text as _norm
from ...lib.terminology import NULL_FLAVORS_WITH_ORIGINAL_TEXT
from .structural import members_for_target as _members_for_target, for_each_rules as _for_each_rules, value_set_members as _value_set_members
from .evidence import _formal_origin_label_index, _formal_origin_labels, _graph_and_associations, _implementation_paths
from .inventory import _cda_target_candidate_pool, _is_descendant_target
from .candidates import _candidate, _deduplicate, _description_candidates, _direct, _implementation_candidates, _mapping_indexes, _name_candidates, _schematron_constraint_candidates, _semantic_transform_candidates, _ta_candidates, _vocabulary_candidates


def _candidates(
    path: str,
    field: Mapping[str, Any],
    graph: Mapping[str, set[tuple[str, str]]],
    associations: list[dict[str, Any]],
    concept_names: Mapping[str, str],
    implementations: Mapping[str, list[dict[str, str]]],
    cda: Mapping[str, Any],
    indexes: tuple[
        dict[str, list[tuple[str, Mapping[str, Any]]]],
        dict[tuple[str, str], list[tuple[str, Mapping[str, Any]]]],
        dict[str, list[tuple[str, Mapping[str, Any]]]],
        dict[str, set[str]],
    ],
    context: Mapping[str, Any] | None = None,
    occurrence_mapping: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    by_vs, by_code, by_template, name_index = indexes
    result = _implementation_candidates(field, implementations, cda)
    result.extend(_ta_candidates(
        field, graph, associations, concept_names, cda,
        context, occurrence_mapping,
    ))
    result.extend(_name_candidates(path, field, cda, by_template, name_index))
    result.extend(_description_candidates(field, cda))
    result.extend(_vocabulary_candidates(field, by_vs, by_code, by_template))
    result.extend(_schematron_constraint_candidates(
        field, list(result), cda, occurrence_mapping,
    ))
    result.extend(_semantic_transform_candidates(field, list(result), cda))
    result.extend(_unbridged_writable_candidates(
        field, context, cda, occurrence_mapping,
    ))
    return _deduplicate(result)


def _unbridged_writable_candidates(
    field: Mapping[str, Any],
    context: Mapping[str, Any] | None,
    cda: Mapping[str, Any],
    occurrence_mapping: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Resolve one explicit ART-DECOR leaf role below a mapped container.

    A unique exact short-name/leaf match is not global lexical guessing: the
    enclosing dataset group has already selected the target template and the
    target leaf is an explicit ART-DECOR constraint.  Datatype-derived leaves
    remain excluded because names such as ``value`` recur throughout the CDA
    datatype graph.
    """
    context_node = context.get("node", {}) if isinstance(context, Mapping) else {}
    if not isinstance(context_node, Mapping) or not context_node:
        return []
    source_name = _norm(str(field.get("short_name") or ""))
    if not source_name:
        return []
    source_words = _semantic_words(str(field.get("name") or ""))
    matches: list[tuple[str, Mapping[str, Any]]] = []
    for name, target in cda.get("targets", {}).items():
        if (
            not target.get("writable")
            or target.get("prohibited")
            or len(target.get("locations", [])) != 1
            or target.get("datatype_derived")
            or not _is_descendant_target(target, context_node)
        ):
            continue
        leaf = str(target.get("path") or target.get("element_name") or "").rsplit("/", 1)[-1]
        leaf = leaf.lstrip("@").split(":", 1)[-1]
        description_words = _semantic_words(str(target.get("description") or ""))
        if (
            source_name != _norm(leaf)
            and not (
                target.get("polymorphic")
                and source_words and source_words <= description_words
            )
        ):
            continue
        compatible, _ = _context_direct(
            field, target, context_node, cda, occurrence_mapping,
        )
        if compatible:
            matches.append((str(name), target))
    if len(matches) != 1:
        return []
    name, target = matches[0]
    return [_candidate(
        name, target,
        _context_chain(context) + [f"ARTDECOR_ROLE({source_name})"],
        "MEDIUM", 74,
        kind="ARTDECOR_ROLE", actionable=True,
        warnings=[
            "selected by a unique explicit ART-DECOR leaf role inside the mapped container"
        ],
    )]


def _context_description_candidates(
    field: Mapping[str, Any],
    context: Mapping[str, Any] | None,
    cda: Mapping[str, Any],
    occurrence_mapping: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Project an exact ART-DECOR description through its CDA descendants."""
    context_node = context.get("node", {}) if isinstance(context, Mapping) else {}
    if not isinstance(context_node, Mapping) or not context_node:
        return []
    labels = {
        _norm(str(field.get(key) or ""))
        for key in ("name", "description") if field.get(key)
    }
    labels.discard("")
    if not labels:
        return []

    targets = cda.get("targets", {})
    selected: dict[str, tuple[Mapping[str, Any], str, bool]] = {}
    for anchor_name, anchor in targets.items():
        description = _norm(str(anchor.get("description") or ""))
        if (
            not description or description not in labels
            or anchor.get("prohibited")
            or len(anchor.get("locations", [])) != 1
            or not _is_descendant_target(anchor, context_node)
        ):
            continue
        compatible, _ = _context_direct(
            field, anchor, context_node, cda, occurrence_mapping,
        )
        if anchor.get("writable") and compatible:
            selected[str(anchor_name)] = (anchor, str(anchor_name), False)
            continue

        descendants: list[tuple[int, str, Mapping[str, Any]]] = []
        anchor_path = str(anchor.get("path") or "").rstrip("/")
        for name, target in targets.items():
            target_path = str(target.get("path") or "")
            if (
                not anchor_path or not target_path.startswith(anchor_path + "/")
                or not target.get("writable") or target.get("prohibited")
                or target.get("datatype_derived")
                or len(target.get("locations", [])) != 1
                or not _is_descendant_target(target, context_node)
            ):
                continue
            compatible, _ = _context_direct(
                field, target, context_node, cda, occurrence_mapping,
            )
            if compatible:
                descendants.append((target_path.count("/"), str(name), target))
        if not descendants:
            continue
        deepest = max(depth for depth, _, _ in descendants)
        leaves = [(name, target) for depth, name, target in descendants if depth == deepest]
        if len(leaves) == 1:
            name, target = leaves[0]
            selected[name] = (target, str(anchor_name), True)

    if len(selected) != 1:
        return []
    name, (target, anchor_name, projected) = next(iter(selected.items()))
    return [_candidate(
        name, target,
        _context_chain(context) + [
            f"ARTDECOR_DESC({anchor_name})",
            *( ["CDA_DESCENDANT"] if projected else [] ),
        ],
        "MEDIUM", 90 if projected else 93,
        kind="ARTDECOR_DESCENDANT" if projected else "ARTDECOR_DESC",
        actionable=True,
        warnings=[
            "selected by an exact source/ART-DECOR description inside the mapped container"
        ],
    )]


def _section_narrative_candidates(
    field: Mapping[str, Any],
    context: Mapping[str, Any] | None,
    cda: Mapping[str, Any],
    occurrence_mapping: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Use the one compiled section narrative for a contextual text field."""
    if str(field.get("type") or "") != "text":
        return []
    context_node = context.get("node", {}) if isinstance(context, Mapping) else {}
    if (
        not isinstance(context_node, Mapping)
        or str(context_node.get("path") or "").rsplit("/", 1)[-1].partition("[")[0]
        not in {"hl7:section", "section"}
    ):
        return []
    matches: list[tuple[str, Mapping[str, Any]]] = []
    for name, target in cda.get("targets", {}).items():
        if (
            target.get("content_role") != "section_narrative"
            or not target.get("writable") or target.get("prohibited")
            or len(target.get("locations", [])) != 1
            or not _is_descendant_target(target, context_node)
        ):
            continue
        compatible, _ = _context_direct(
            field, target, context_node, cda, occurrence_mapping,
        )
        if compatible:
            matches.append((str(name), target))
    if len(matches) != 1:
        return []
    name, target = matches[0]
    return [_candidate(
        name, target,
        _context_chain(context) + ["CDA_ROLE(section_narrative)"],
        "MEDIUM", 82, kind="SECTION_NARRATIVE", actionable=True,
        warnings=["selected from the compiled CDA section narrative role"],
    )]


def _context_for_node(
    node: Mapping[str, Any],
    groups: Mapping[str, Mapping[str, Any]],
    group_results: Mapping[str, dict[str, Any]],
) -> dict[str, Any] | None:
    parent = node.get("parent")
    while parent:
        parent_result = group_results.get(str(parent))
        if parent_result:
            selected = parent_result.get("primary") or parent_result.get("context")
            if selected:
                concept = str(
                    groups.get(str(parent), {}).get("concept")
                    or str(parent).rsplit(".", 1)[-1]
                )
                return {
                    "chain": [f"CTX[{concept.rsplit('.', 1)[-1]}]"],
                    "confidence": "CONTEXT",
                    "target": selected["target"],
                    "node": selected.get("node", {}),
                }
        parent = groups.get(str(parent), {}).get("parent")
    return None


def _context_chain(context: Mapping[str, Any] | None) -> list[Any]:
    return list(context.get("chain", [])) if context is not None else []


def _semantic_words(value: str) -> set[str]:
    value = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", value)
    normalized = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return {
        word.casefold() for word in re.findall(r"[A-Za-z0-9]+", normalized)
        if len(word) >= 3
    }


def _context_direct(
    field: Mapping[str, Any],
    target: Mapping[str, Any],
    context_node: Mapping[str, Any],
    cda: Mapping[str, Any],
    occurrence_mapping: Mapping[str, Any] | None,
) -> tuple[bool, list[str]]:
    """Check payload compatibility with one contextual singleton branch.

    A repeated dataset group can be located at a repeatable CDA container
    before its generated ``for_each`` rule exists.  A descendant may add
    optional repeat levels; one source value then activates one singleton
    branch within the already matched contextual occurrence.
    """
    compatible, warnings = _direct(
        field, target, cda=cda, occurrence_mapping=occurrence_mapping,
    )
    repeat_warnings = [
        warning for warning in warnings if warning.startswith("dataset has ")
    ]
    if compatible or len(repeat_warnings) != len(warnings):
        return compatible, warnings
    source_depth = len(field.get("repeat_chain", []))
    context_repeats = list(context_node.get("repeat_ancestors", []))
    target_repeats = list(target.get("repeat_ancestors", []))
    if (
        source_depth == len(context_repeats)
        and target_repeats[:len(context_repeats)] == context_repeats
    ):
        return True, []
    return compatible, warnings


def _choice_branch_candidates(
    field: Mapping[str, Any],
    context: Mapping[str, Any] | None,
    cda: Mapping[str, Any],
    occurrence_mapping: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Select a scalar endpoint from one ART-DECOR choice particle.

    Predicates distinguish alternative representations of the same CDA/RIM
    particle.  Prefer a directly compatible atomic branch; otherwise follow
    the selected complex datatype and require one unique compatible child.
    """
    context_node = context.get("node", {}) if isinstance(context, Mapping) else {}
    if not isinstance(context_node, Mapping) or not context_node:
        return []
    targets = cda.get("targets", {})
    anchors = [
        (str(name), target)
        for name, target in targets.items()
        if (
            target.get("kind") == "element"
            and not target.get("datatype_derived")
            and "[" in str(target.get("path") or "").rsplit("/", 1)[-1]
            and len(target.get("locations", [])) == 1
            and not target.get("prohibited")
            and _is_descendant_target(target, context_node)
        )
    ]
    direct: list[tuple[str, Mapping[str, Any]]] = []
    for name, target in anchors:
        compatible, _ = _context_direct(
            field, target, context_node, cda, occurrence_mapping,
        )
        if compatible and not target.get("has_children"):
            direct.append((name, target))
    if len(direct) == 1:
        name, target = direct[0]
        return [_candidate(
            name, target,
            _context_chain(context) + ["ARTDECOR_CHOICE(atomic)"],
            "STRONG", 95, kind="ARTDECOR_CHOICE", actionable=True,
        )]

    descendants: dict[str, Mapping[str, Any]] = {}
    for _, anchor in anchors:
        anchor_path = str(anchor.get("path") or "").rstrip("/")
        for name, target in targets.items():
            target_path = str(target.get("path") or "")
            if (
                not anchor_path or not target_path.startswith(anchor_path + "/")
                or not target.get("writable") or target.get("prohibited")
                or len(target.get("locations", [])) != 1
            ):
                continue
            compatible, _ = _context_direct(
                field, target, context_node, cda, occurrence_mapping,
            )
            if compatible:
                descendants[str(name)] = target
    if not descendants:
        return []
    nearest_depth = min(
        str(target.get("path") or "").count("/")
        for target in descendants.values()
    )
    nearest = [
        (name, target) for name, target in descendants.items()
        if str(target.get("path") or "").count("/") == nearest_depth
    ]
    if len(nearest) != 1:
        return []
    name, target = nearest[0]
    return [_candidate(
        name, target,
        _context_chain(context) + [
            "ARTDECOR_CHOICE(complex)", "HL7_DATATYPE_DESCENDANT",
        ],
        "STRONG", 94, kind="ARTDECOR_CHOICE", actionable=True,
    )]


def _repeat_scope_candidates(
    field: Mapping[str, Any],
    context: Mapping[str, Any] | None,
    cda: Mapping[str, Any],
    occurrence_mapping: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Resolve a direct group field at its compiled CDA occurrence boundary.

    A ``for_each`` rule establishes one target occurrence for a repeated source
    group.  For a field directly owned by that group, the nearest unique
    compatible writable descendant represents the occurrence-level value,
    rather than a deeper child-statement value.  This is especially useful for
    organizer timestamps and remains independent of clinical class names.
    """
    repeat_chain = [str(value) for value in field.get("repeat_chain", [])]
    if not repeat_chain or str(field.get("parent") or "") != repeat_chain[-1]:
        return []
    structures = (
        occurrence_mapping.get("structures", {})
        if isinstance(occurrence_mapping, Mapping) else {}
    )
    for_each = next((
        rule for rule in structures.values()
        if isinstance(rule, Mapping)
        and rule.get("type") == "for_each"
        and str(rule.get("source_group") or "") == repeat_chain[-1]
    ), None)
    if not isinstance(for_each, Mapping):
        return []
    anchor_name = str(for_each.get("target_repeat") or "")
    anchor = cda.get("targets", {}).get(anchor_name, {})
    anchor_locations = list(anchor.get("locations", []))
    context_node = context.get("node", {}) if isinstance(context, Mapping) else {}
    if len(anchor_locations) != 1 or not isinstance(context_node, Mapping):
        return []
    anchor_parts = str(anchor_locations[0]).split(".")
    matches: list[tuple[int, str, Mapping[str, Any]]] = []
    # Reuse the ordinary payload-leaf boundary. Without it, removing an
    # unrelated semantic bridge can expose a nearest document-plumbing leaf
    # such as ``realmCode`` and turn that infrastructure into a false mapping.
    for name, target in _cda_target_candidate_pool(cda).items():
        locations = list(target.get("locations", []))
        if (
            not target.get("writable") or target.get("prohibited")
            or len(locations) != 1
            or not str(locations[0]).startswith(str(anchor_locations[0]) + ".")
            or not _is_descendant_target(target, context_node)
        ):
            continue
        compatible, _ = _context_direct(
            field, target, context_node, cda, occurrence_mapping,
        )
        if compatible:
            distance = len(str(locations[0]).split(".")) - len(anchor_parts)
            matches.append((distance, str(name), target))
    if not matches:
        return []
    nearest = min(distance for distance, _, _ in matches)
    winners = [(name, target) for distance, name, target in matches if distance == nearest]
    if len(winners) != 1:
        return []
    name, target = winners[0]
    return [_candidate(
        name, target,
        _context_chain(context) + [
            f"FOR_EACH({repeat_chain[-1]})", "NEAREST_WRITABLE_DESCENDANT",
        ],
        "STRONG", 94, kind="REPEAT_SCOPE", actionable=True,
        warnings=[
            "selected at the occurrence boundary established by the generated for_each rule"
        ],
    )]


def _context_descendant_candidates(
    field: Mapping[str, Any],
    context: Mapping[str, Any] | None,
    cda: Mapping[str, Any],
    labels: Mapping[str, set[str]],
    neighbours: Mapping[str, set[str]],
    occurrence_mapping: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Resolve one writable descendant inside a formally mapped container."""
    context_node = context.get("node", {}) if isinstance(context, Mapping) else {}
    if not isinstance(context_node, Mapping) or not context_node:
        return []
    concept_id = str(field.get("concept") or "")
    evidence = _formal_origin_labels(concept_id, labels, neighbours)
    evidence.append((concept_id, 0, " ".join(
        str(field.get(key) or "") for key in ("name", "short_name", "description")
    )))
    candidates: list[
        tuple[int, int, int, str, Mapping[str, Any], str]
    ] = []
    for name, target in cda.get("targets", {}).items():
        if (
            not target.get("writable")
            or target.get("prohibited")
            or len(target.get("locations", [])) != 1
            or not _is_descendant_target(target, context_node)
        ):
            continue
        compatible, _ = _context_direct(
            field, target, context_node, cda, occurrence_mapping,
        )
        if not compatible:
            continue
        leaf = str(target.get("path") or "").rsplit("/", 1)[-1].lstrip("@")
        leaf = leaf.split(":", 1)[-1]
        target_words = _semantic_words(leaf)
        if not target_words or max(map(len, target_words)) < 5:
            continue
        matches = [
            (len(target_words & _semantic_words(label)), depth, label)
            for _, depth, label in evidence
            if target_words <= _semantic_words(label)
        ]
        if not matches:
            continue
        overlap, depth, label = max(matches, key=lambda row: (row[0], -row[1]))
        target_depth = str(target.get("path") or "").count("/")
        candidates.append((
            overlap, -depth, -target_depth, str(name), target, label,
        ))
    candidates.sort(key=lambda row: (row[0], row[1], row[2]), reverse=True)
    if not candidates:
        return []
    best = candidates[0][:3]
    if sum(row[:3] == best for row in candidates) != 1:
        return []
    _, negative_depth, _, name, target, label = candidates[0]
    return [_candidate(
        name, target,
        _context_chain(context) + [
            f"FORMAL_ORIGIN_LABEL({label})", "CDA_DESCENDANT",
        ],
        "STRONG" if negative_depth == 0 else "MEDIUM",
        92 + negative_depth * 4,
        kind="CONTEXT_DESCENDANT",
        actionable=True,
        via=concept_id,
        via_name=label,
    )]


def _open_coded_domain_candidates(
    field: Mapping[str, Any],
    context: Mapping[str, Any] | None,
    cda: Mapping[str, Any],
    value_sets: Mapping[Any, list[dict[str, Any]]],
    occurrence_mapping: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Resolve an explicitly open source code into one safe CDA code slot.

    This is deliberately structural and terminology-driven.  It applies only
    below a formally selected container and only when exactly one compatible
    descendant binds an explicit ``OTH`` exception and exposes the datatype's
    ``coded_original_text`` companion.  No template, class, field, or ValueSet
    identifier is embedded in the rule.
    """
    coded_domain = field.get("coded_domain", {})
    if (
        str(field.get("type") or "") != "code"
        or not isinstance(coded_domain, Mapping)
        or coded_domain.get("status") != "unconstrained"
    ):
        return []
    context_node = context.get("node", {}) if isinstance(context, Mapping) else {}
    if not isinstance(context_node, Mapping) or not context_node:
        return []

    matches: list[
        tuple[
            str, Mapping[str, Any], dict[str, str], list[dict[str, Any]],
            dict[str, Any], str,
        ]
    ] = []
    targets = cda.get("targets", {})
    for name, target in targets.items():
        if (
            not target.get("writable")
            or target.get("prohibited")
            or len(target.get("locations", [])) != 1
            or not _is_descendant_target(target, context_node)
        ):
            continue
        members, binding = _members_for_target(target, value_sets)
        if not members or binding is None:
            continue
        legal_null_flavors = {
            str(value) for value in target.get("null_flavor_exceptions", [])
            if str(value) in NULL_FLAVORS_WITH_ORIGINAL_TEXT
        }
        other = [
            member for member in members
            if str(member.get("kind") or "") == "exception"
            and str(member.get("code") or "") in legal_null_flavors
        ]
        allowed = [
            {
                key: str(member.get(key) or "")
                for key in ("code", "codeSystem", "displayName")
                if member.get(key) not in (None, "")
            }
            for member in members
            if member not in other
        ]
        if len(other) != 1:
            continue
        null_flavor = str(other[0].get("code") or "")
        parent_location = str(target["locations"][0])
        original_text = [
            (str(child_name), child)
            for child_name, child in targets.items()
            if child.get("writable")
            and child.get("content_role") == "coded_original_text"
            and len(child.get("locations", [])) == 1
            and str(child["locations"][0]).startswith(parent_location + ".")
            and str(child.get("path") or "").rsplit("/", 1)[0]
            == str(target.get("path") or "")
        ]
        if len(original_text) != 1:
            continue
        transform = {
            "type": "coded_fallback",
            "allowed": allowed,
            "null_flavor": null_flavor,
            "value_set": dict(binding),
        }
        compatible, _ = _direct(
            field, target, cda=cda,
            occurrence_mapping=occurrence_mapping, transform=transform,
        )
        if compatible:
            matches.append((
                str(name), target, binding, allowed, transform,
                original_text[0][0],
            ))
    if len(matches) != 1:
        return []
    name, target, binding, _, transform, original_text_name = matches[0]
    domain_id = str(coded_domain.get("id") or "owned-inline-list")
    effective = str(binding.get("effective_date") or "latest")
    return [_candidate(
        name, target,
        _context_chain(context) + [
            f"OPEN_CODED_DOMAIN({domain_id})",
            f"VS({binding['id']}@{effective}:{null_flavor})",
            f"CODED_ORIGINAL_TEXT({original_text_name})",
            "UNIQUE_DESCENDANT",
        ],
        "STRONG", 97, kind="OPEN_CODED_DOMAIN", actionable=True,
        mapping={"target": name, "transform": transform},
        warnings=[
            "unrecognized source codes use the target ValueSet's explicit "
            f"{null_flavor} null-flavor exception and preserve their wording "
            "in originalText"
        ],
    )]


def _context(
    path: str,
    model: Mapping[str, Any],
    group_results: Mapping[str, dict[str, Any]],
) -> dict[str, Any] | None:
    return _context_for_node(
        model["fields"][path], model.get("groups", {}), group_results
    )


def _mapping_candidates(
    model: Mapping[str, Any], cda: Mapping[str, Any], xml_paths: list[Path],
) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str | tuple[str, str], list[dict[str, Any]]]]:
    graph, associations, concept_names = _graph_and_associations(xml_paths)
    semantic_labels, formal_origin_neighbours = _formal_origin_label_index(xml_paths)
    implementations = _implementation_paths(xml_paths)
    indexes = _mapping_indexes(cda)
    details: dict[str, dict[str, Any]] = {}
    group_results: dict[str, dict[str, Any]] = {}
    groups = model.get("groups", {})
    model_fields = model.get("fields", {})

    # Groups are not written to cda-mapping.json, but they are real dataset
    # datapoints and provide structural evidence/context for their descendants.
    # Resolve parents first so a historical static association cannot silently
    # move a child group into a sibling CDA occurrence.
    for group_path in sorted(
        groups, key=lambda value: (value.count("."), value),
    ):
        group = groups[group_path]
        inherited_context = _context_for_node(
            group, groups, group_results,
        )
        group_candidates = _candidates(
            group_path, group, graph, associations, concept_names,
            implementations, cda, indexes, inherited_context,
        )
        actionable = [row for row in group_candidates if row["actionable"]]
        # Dataset groups are navigation/occurrence concepts, not scalar values.
        # A unique structural TA is therefore an executable placement context
        # even though the container itself is correctly non-writable.
        placement = actionable[0] if actionable else next((
            row for row in group_candidates
            if row.get("node", {}).get("renderable")
            and len(row.get("node", {}).get("locations", [])) == 1
            and not row.get("occurrence_mismatch")
        ), None)
        group_results[group_path] = {
            "selected": placement["target"] if placement else None,
            "primary": placement,
            "alternatives": [row for row in group_candidates if row is not placement][:8],
            "context": inherited_context if placement is None else None,
        }

    preliminary_structures = _for_each_rules(
        model, cda, {}, group_results
    )
    occurrence_mapping = {"structures": preliminary_structures}
    value_set_members = _value_set_members(xml_paths)

    fields: dict[str, Any] = {}
    for path, field in model_fields.items():
        inherited_context = _context(path, model, group_results)
        candidates = _candidates(
            path, field, graph, associations, concept_names,
            implementations, cda, indexes,
            inherited_context, occurrence_mapping,
        )
        candidates = _deduplicate(candidates + _context_descendant_candidates(
            field, inherited_context, cda, semantic_labels,
            formal_origin_neighbours, occurrence_mapping,
        ) + _context_description_candidates(
            field, inherited_context, cda, occurrence_mapping,
        ) + _choice_branch_candidates(
            field, inherited_context, cda, occurrence_mapping,
        ) + _repeat_scope_candidates(
            field, inherited_context, cda, occurrence_mapping,
        ) + _section_narrative_candidates(
            field, inherited_context, cda, occurrence_mapping,
        ) + _open_coded_domain_candidates(
            field, inherited_context, cda, value_set_members,
            occurrence_mapping,
        ))
        actionable = [row for row in candidates if row["actionable"]]
        primary = actionable[0] if actionable else None
        fields[path] = (primary.get("mapping") if primary and primary.get("mapping") is not None else primary["target"] if primary else None)
        details[path] = {
            "selected": fields[path],
            "primary": primary,
            "alternatives": [row for row in candidates if row is not primary][:8],
            "context": inherited_context if primary is None else None,
        }

    return fields, details, group_results, value_set_members

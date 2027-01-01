"""Select executable proposals and block unsupported mappings."""

from __future__ import annotations
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping
from .decisions import association_request
from .text import normalize_match_text as _norm
from ...lib.domain import accepted_values, logical_values
from ..cda_semantics import required_value_set_ids, transformed_compatibility
from ..contracts import cda_target_name, mapping_rules
from ..compile.datatypes import classify_datatype
from ..terminology import finite_mapping_binding_errors
from ..bindings import non_null_requirement_satisfied
from .structural import boolean_example_discriminator_rules as _boolean_example_discriminator_rules, coalesce_rule as _coalesce_rule, members_for_target as _members_for_target, repeat_by_discriminator_rule as _repeat_by_discriminator_rule, for_each_rules as _for_each_rules
from .inventory import _mapping_target_claims, _possible_target_inventory
from .candidates import CONFIDENCE, _candidate, _is_payload, _words
from .context_candidates import _context, _context_chain, _repeat_scope_candidates


def _unresolved_reason(
    candidates: Iterable[Mapping[str, Any]],
    context: Mapping[str, Any] | None,
) -> str:
    rows = list(candidates)
    nodes = [row.get("node", {}) for row in rows]
    warnings = [
        str(warning)
        for row in rows
        for warning in row.get("warnings", [])
    ]
    if any(len(node.get("locations", [])) != 1 for node in nodes):
        return "ambiguous_value_target"
    if any("incompatible" in warning or warning.startswith("datatype ") for warning in warnings):
        return "incompatible_value_type"
    contextual = context.get("node", {}) if isinstance(context, Mapping) else {}
    if contextual and not contextual.get("writable"):
        if contextual.get("datatype") and contextual.get("has_children"):
            return (
                "structural_container_available"
                if classify_datatype(contextual.get("datatype")) == "structural"
                else "datatype_component_available"
            )
        return "structural_only"
    if nodes and all(not node.get("writable") for node in nodes):
        return "structural_only"
    return "no_semantic_evidence"


def _request_key(kind: str, identity: Mapping[str, Any]) -> str:
    oid = str(
        identity.get("id")
        or identity.get("ref")
        or identity.get("code_system")
        or identity.get("template_id")
        or ""
    )
    effective = str(
        identity.get("effective_date")
        or identity.get("flexibility")
        or identity.get("template_effective_date")
        or ""
    )
    if effective.strip().casefold() == "dynamic":
        effective = ""
    return f"{kind}:{oid}" + (f"@{effective}" if effective else "")


def _gap_classification(
    path: str,
    detail: Mapping[str, Any],
    field: Mapping[str, Any],
    unresolved_templates: list[Mapping[str, Any]],
    cda: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Describe the first gate that prevents a complete field decision.

    A selected field is complete unless its formal terminology is explicitly
    unresolved.  ``unbound`` and logical-only domains are not terminology
    failures for scalar fields that do not claim a formal binding.
    """
    formal = field.get("formal_terminology", {})
    if isinstance(formal, Mapping) and formal.get("status") == "unresolved":
        reopening = [
            _request_key("valueset", item)
            for item in formal.get("missing_value_sets", [])
            if isinstance(item, Mapping)
        ] + [
            _request_key(
                "valueset" if item.get("ref") else "codesystem", item
            )
            for item in formal.get("unresolved_includes", [])
            if isinstance(item, Mapping)
        ]
        return {
            "gate": "terminology",
            "kind": "closure",
            "reopens_with": list(dict.fromkeys(key for key in reopening if key)),
        }

    if detail.get("selected") is not None:
        return None

    blocked = str(detail.get("runtime_blocked") or "")
    primary = detail.get("primary", {})
    primary_target = (
        str(primary.get("target") or "")
        if isinstance(primary, Mapping) else ""
    )
    if blocked.startswith(("SHARED(", "WEAKER_SHARED_TARGET(")):
        fields = [
            str(item) for item in detail.get("shared_target_fields", []) if item
        ]
        weaker = re.fullmatch(r"WEAKER_SHARED_TARGET\((.+)\)", blocked)
        if weaker:
            fields.extend([path, weaker.group(1)])
        reopening = sorted(set(fields))
        if primary_target:
            reopening.append(primary_target)
        return {
            "gate": "semantic", "kind": "shared_target",
            "reopens_with": reopening,
        }
    if blocked == "REQUIRED_BINDING":
        target = (cda or {}).get("targets", {}).get(primary_target, {})
        return {
            "gate": "semantic", "kind": "lossy_domain",
            "reopens_with": [
                _request_key("valueset", binding)
                for binding in target.get("value_set_bindings", [])
            ] + [association_request(path)],
        }
    if blocked.startswith("REQUIRED_COMPANION("):
        return {
            "gate": "semantic", "kind": "missing_companion",
            "reopens_with": [
                str(item) for item in detail.get("required_companions", [])
            ],
        }

    context = detail.get("context", {})
    context_node = (
        context.get("node", {}) if isinstance(context, Mapping) else {}
    )
    context_template = (
        str(context_node.get("template_id") or "")
        if isinstance(context_node, Mapping) else ""
    )
    unresolved = [
        item for item in unresolved_templates
        if str(item.get("template") or "") == context_template
    ]
    if unresolved:
        return {
            "gate": "physical", "kind": "closure",
            "reopens_with": [
                _request_key("template", {
                    "id": item.get("template"),
                    "effective_date": item.get("flexibility"),
                })
                for item in unresolved
            ],
        }

    reason = str(detail.get("unresolved_reason") or "")
    candidates = [
        item for item in [detail.get("primary"), *detail.get("alternatives", [])]
        if isinstance(item, Mapping)
    ]
    candidate_targets = list(dict.fromkeys(
        str(item.get("target") or "") for item in candidates
        if item.get("target")
    ))
    context_target = (
        str(context.get("target") or "") if isinstance(context, Mapping) else ""
    )
    possible_targets = detail.get("possible_targets", {})
    possible_items = (
        possible_targets.get("items", [])
        if isinstance(possible_targets, Mapping) else []
    )

    if reason == "structural_only":
        # DEC-021 requires an exact stranded template as well as an open
        # context.  Openness alone never implies that an attachment exists.
        unlocated_templates = list(dict.fromkeys(
            _request_key("template", node)
            for item in candidates
            for node in [item.get("node", {})]
            if isinstance(node, Mapping)
            and node.get("template_id")
            and not node.get("locations")
        ))
        if (
            isinstance(context_node, Mapping)
            and context_node.get("is_closed") is False
            and unlocated_templates
        ):
            return {
                "gate": "physical", "kind": "containment",
                "reopens_with": unlocated_templates,
            }
        if possible_items:
            return {
                "gate": "semantic", "kind": "no_association",
                "reopens_with": [association_request(path)],
            }
        return {
            "gate": "physical", "kind": "no_writable_leaf",
            "reopens_with": [context_target] if context_target else [],
        }
    if reason == "ambiguous_value_target":
        return {
            "gate": "physical", "kind": "ambiguous_target",
            "reopens_with": candidate_targets,
        }
    if reason in {"datatype_component_available", "structural_container_available"}:
        if reason == "structural_container_available" and possible_items:
            return {
                "gate": "semantic", "kind": "no_association",
                "reopens_with": [association_request(path)],
            }
        components: list[str] = []
        if cda is not None and isinstance(context_node, Mapping):
            rows: list[tuple[str, Mapping[str, Any], int]] = []
            context_locations = [
                str(value) for value in context_node.get("locations", [])
            ]
            if len(context_locations) == 1:
                root = context_locations[0]
                rows = [
                    (
                        str(name), target,
                        len(locations[0].split(".")) - len(root.split(".")),
                    )
                    for name, target in cda.get("targets", {}).items()
                    for locations in [[str(value) for value in target.get("locations", [])]]
                    if target.get("writable")
                    and len(locations) == 1
                    and locations[0].startswith(root + ".")
                    and (
                        reason == "structural_container_available"
                        or len(locations[0].split(".")) == len(root.split(".")) + 1
                    )
                ]
            else:
                root_path = str(context_node.get("path") or "").rstrip("/")
                rows = [
                    (
                        str(name), target,
                        str(target.get("path") or "").count("/")
                        - root_path.count("/"),
                    )
                    for name, target in cda.get("targets", {}).items()
                    if target.get("writable")
                    and str(target.get("path") or "").startswith(root_path + "/")
                    and (
                        reason == "structural_container_available"
                        or str(target.get("path") or "").count("/")
                        == root_path.count("/") + 1
                    )
                ]
            if reason == "structural_container_available":
                rows.sort(key=lambda row: (
                    not _is_payload(str(field.get("type") or ""), row[1]),
                    bool(row[1].get("datatype_derived")), row[2], row[0],
                ))
                rows = rows[:20]
            else:
                rows.sort(key=lambda row: (row[2], row[0]))
            components = [name for name, _, _ in rows]
        return {
            "gate": "physical",
            "kind": (
                "structural_container"
                if reason == "structural_container_available"
                else "datatype_component"
            ),
            "reopens_with": list(dict.fromkeys(
                ([context_target] if context_target else []) + components
            )),
        }
    if reason == "incompatible_value_type":
        target_types = sorted({
            str(value)
            for item in candidates
            for value in item.get("node", {}).get("logical_types", [])
            if isinstance(item.get("node"), Mapping) and value
        })
        return {
            "gate": "semantic", "kind": "lossy_domain",
            "reopens_with": [
                f"source_type:{field.get('type') or 'unknown'}",
                *(f"target_type:{value}" for value in target_types),
            ],
        }
    if reason == "no_semantic_evidence" and context_target:
        return {
            "gate": "semantic", "kind": "no_association",
            "reopens_with": [context_target],
        }
    if not context_target and not candidate_targets:
        return {
            "gate": "blocked_upstream", "kind": "no_candidate",
            "reopens_with": [],
        }
    return {
        "gate": "semantic", "kind": "no_association",
        "reopens_with": [context_target] if context_target else candidate_targets,
    }


def _selected_physical_targets(value: Any) -> set[str]:
    return {
        cda_target_name(rule) for rule in mapping_rules(value)
        if cda_target_name(rule)
    }


def _block_unsatisfied_non_null_requirements(
    fields: dict[str, Any],
    details: dict[str, dict[str, Any]],
    cda: Mapping[str, Any],
) -> None:
    """Keep a compound value non-executable until its companion is selected."""
    targets = cda.get("targets", {})
    while True:
        selected = {
            name for value in fields.values()
            for name in _selected_physical_targets(value)
        }
        blocked: list[tuple[str, list[str]]] = []
        for path, value in fields.items():
            if value is None:
                continue
            missing = sorted({
                str(required)
                for name in _selected_physical_targets(value)
                for required in targets.get(name, {}).get(
                    "non_null_requires", []
                )
                if not non_null_requirement_satisfied(cda, str(required), selected)
            })
            if missing:
                blocked.append((path, missing))
        if not blocked:
            return
        for path, missing in blocked:
            fields[path] = None
            details[path]["selected"] = None
            details[path]["runtime_blocked"] = (
                "REQUIRED_COMPANION(" + ",".join(missing) + ")"
            )
            details[path]["required_companions"] = missing


def _certainty_mapping(
    path: str,
    field: Mapping[str, Any],
    cda: Mapping[str, Any],
    value_sets: Mapping[
        str | tuple[str, str], list[dict[str, Any]]
    ],
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Recognize a V/A/Z/G diagnosis-certainty field and its CDA qualifier."""
    aliases: dict[str, str] = {}
    for label, info in accepted_values(field).items():
        detail = info if isinstance(info, Mapping) else {}
        aliases_for_label = [str(label)] + [
            str(value) for value in detail.get("synonyms", [])
        ]
        code = next((
            value.upper() for value in aliases_for_label
            if value.upper() in {"V", "A", "Z", "G"}
        ), None)
        if code:
            for value in aliases_for_label:
                aliases[value] = code
    if set(aliases.values()) != {"V", "A", "Z", "G"}:
        return None

    candidates: list[
        tuple[str, Mapping[str, Any], str, dict[str, dict[str, str]]]
    ] = []
    for name, target in cda.get("targets", {}).items():
        if not target.get("renderable") or len(target.get("locations", [])) != 1:
            continue
        for oid in required_value_set_ids(target):
            members = value_sets.get(str(oid), [])
            by_code = {
                str(member.get("code") or "").upper(): dict(member)
                for member in members
            }
            if {"V", "A", "Z", "G"} <= set(by_code):
                candidates.append((str(name), target, str(oid), by_code))
    if len(candidates) != 1:
        return None
    target_name, target, value_set_oid, selected_members = candidates[0]
    repeat_ancestors = target.get("repeat_ancestors", [])
    template_words = _words(
        " ".join(str(field.get(key) or "") for key in ("name", "description", "implementation"))
    ) | {"diagnos", "diagnose"}

    def sibling(suffix: str) -> str | None:
        rows: list[tuple[int, str, bool]] = []
        for name, candidate in cda.get("targets", {}).items():
            if not candidate.get("renderable") or candidate.get("repeat_ancestors", []) != repeat_ancestors:
                continue
            if not str(candidate.get("path") or "").endswith(suffix):
                continue
            label = f"{candidate.get('template_name') or ''} {candidate.get('template_display_name') or ''} {name}"
            rows.append((
                len(template_words & _words(label)), str(name),
                not candidate.get("datatype_derived"),
            ))
        explicit = [row for row in rows if row[2]]
        rows = explicit or rows
        rows.sort(reverse=True)
        return rows[0][1] if rows and (len(rows) == 1 or rows[0][0] > rows[1][0]) else None

    enum_map = {
        alias: selected_members[code] for alias, code in aliases.items()
    }
    rules: list[dict[str, Any]] = [{
        "target": target_name,
        "transform": {"type": "enum", "select": "raw", "map": enum_map},
    }]
    negation = sibling("/@negationInd")
    if negation:
        rules.append({
            "target": negation,
            "transform": {
                "type": "enum", "select": "raw",
                "map": {alias: True for alias, code in aliases.items() if code == "A"},
            },
        })
    target_defaults: dict[str, dict[str, Any]] = {}
    low = sibling("/hl7:effectiveTime/hl7:low")
    low_target = cda.get("targets", {}).get(low, {}) if low else {}
    low_required = bool(low_target.get("mandatory")) or int(low_target.get("min") or 0) >= 1
    low_nullable = (
        not low_target.get("mandatory")
        and str(low_target.get("conformance") or "").upper() != "M"
    )
    if low and low_required and low_nullable and not low_target.get("has_children"):
        target_defaults[low] = {
            "nullFlavor": "UNK",
            "reason": (
                "The transaction contains no diagnosis-onset datapoint; the "
                "required onset therefore exists with an unknown value."
            ),
        }
    primary = _candidate(
        target_name, target,
        ["LOGICAL(V/A/Z/G)", f"VS({value_set_oid})", "TRANSFORM(certainty)"],
        "MEDIUM", 105, kind="TRANSFORM", actionable=True, mapping=rules,
        warnings=["diagnosis certainty is normalized into the formal CDA qualifier vocabulary"],
    )
    return {"mapping": rules, "primary": primary}, {
        "aliases": aliases,
        "target_defaults": target_defaults,
        "site_requirements": {},
    }


def _bound_enum_mapping(
    field: Mapping[str, Any],
    cda: Mapping[str, Any],
    value_sets: Mapping[Any, list[dict[str, Any]]],
    preferred_target: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """Map a complete source enumeration to one bound CDA ValueSet.

    Prefer the owner's exact concept-member terminology associations, narrowed
    by the target's required ValueSet. Otherwise every formal source label (or
    a declared synonym) must identify exactly one target member. Exactly one
    writable CDA target must satisfy the complete enumeration. Partial lexical
    similarities are deliberately insufficient.
    """
    source = accepted_values(field)
    logical_source = logical_values(field)
    if max(len(source), len(logical_source)) < 2:
        return None
    matches: list[
        tuple[str, Mapping[str, Any], str, str, dict[str, Any], str]
    ] = []
    for name, target in cda.get("targets", {}).items():
        if (
            not target.get("writable")
            or len(target.get("locations", [])) != 1
            or len(required_value_set_ids(target)) != 1
        ):
            continue
        members, binding = _members_for_target(target, value_sets)
        if not members or binding is None:
            continue
        oid = binding["id"]

        # The source option may have several exact formal codifications. The
        # target binding is allowed to disambiguate only when exactly one of
        # those code/system pairs is an actual member of its required set.
        exact_table: dict[str, Any] = {}
        exact_members: list[dict[str, Any]] = []
        if len(logical_source) >= 2:
            target_by_pair: dict[
                tuple[str, str], list[dict[str, Any]]
            ] = defaultdict(list)
            for member in members:
                pair = (
                    str(member.get("code") or ""),
                    str(member.get("codeSystem") or ""),
                )
                if pair[0] and pair[1]:
                    target_by_pair[pair].append(dict(member))
            for label, detail in logical_source.items():
                info = detail if isinstance(detail, Mapping) else {}
                associations = info.get("terminology_associations", [])
                associations = (
                    associations if isinstance(associations, list) else []
                )
                association_matches = {
                    (
                        str(member.get("code") or ""),
                        str(member.get("codeSystem") or ""),
                    ): member
                    for association in associations
                    if isinstance(association, Mapping)
                    for member in target_by_pair.get((
                        str(association.get("code") or ""),
                        str(association.get("code_system") or ""),
                    ), [])
                }
                if len(association_matches) != 1:
                    exact_table = {}
                    exact_members = []
                    break
                member = next(iter(association_matches.values()))
                exact_members.append(member)
                for alias in [str(label)] + [
                    str(value) for value in info.get("synonyms", [])
                ]:
                    exact_table[alias] = member
            if exact_table and len({
                (
                    str(item.get("code") or ""),
                    str(item.get("codeSystem") or ""),
                )
                for item in exact_members
            }) == len(logical_source):
                transform = {
                    "type": "enum", "select": "canonical", "map": exact_table,
                }
                compatible, _ = transformed_compatibility(
                    field, target, transform,
                )
                if compatible:
                    versions = {
                        str(item.get("valueSetEffectiveDate") or "")
                        for item in exact_members
                    }
                    matches.append((
                        str(name), target, oid,
                        versions.pop() if len(versions) == 1 else "",
                        transform, "EXACT_CONCEPT_ASSOCIATION",
                    ))
                    continue

        if len(source) < 2:
            # The generic lexical rule is defined over the executable formal
            # source enumeration. Logical-only options cannot prove an exact
            # ValueSet mapping, and an empty table is never a transform.
            continue
        table: dict[str, Any] = {}
        selected_members: list[dict[str, Any]] = []
        for label, detail in source.items():
            info = detail if isinstance(detail, Mapping) else {}
            aliases = [str(label)] + [
                str(value) for value in info.get("synonyms", [])
            ]
            normalized = {_norm(value) for value in aliases if _norm(value)}
            ranked: list[tuple[int, dict[str, Any]]] = []
            for member in members:
                member_code = _norm(str(member.get("code") or ""))
                member_labels = {
                    _norm(str(member.get("displayName") or "")),
                    *{
                        _norm(str(item.get("displayName") or ""))
                        for item in member.get("designations", [])
                        if isinstance(item, Mapping)
                    },
                }
                score = 2 if member_code in normalized else (
                    1 if normalized & member_labels else 0
                )
                if score:
                    ranked.append((score, dict(member)))
            best = max((score for score, _ in ranked), default=0)
            lexical_matches = [
                member for score, member in ranked if score == best
            ]
            if len(lexical_matches) != 1:
                break
            selected_members.append(lexical_matches[0])
            for alias in aliases:
                table[alias] = lexical_matches[0]
        else:
            if len({str(item.get("code") or "") for item in selected_members}) != len(source):
                continue
            transform = {"type": "enum", "select": "canonical", "map": table}
            compatible, _ = transformed_compatibility(field, target, transform)
            if compatible:
                versions = {
                    str(item.get("valueSetEffectiveDate") or "")
                    for item in selected_members
                }
                matches.append((
                    str(name), target, oid,
                    versions.pop() if len(versions) == 1 else "",
                    transform, "EXACT_ENUM",
                ))
    preferred = [row for row in matches if row[0] == preferred_target]
    if len(preferred) == 1:
        matches = preferred
    if len(matches) != 1:
        return None
    name, target, oid, effective, transform, evidence = matches[0]
    selection = _candidate(
        name, target,
        [f"VS({oid}@{effective or 'latest'})", evidence],
        "STRONG", 96, kind="VALUE_SET_ENUM", actionable=True,
        mapping={"target": name, "transform": transform},
    )
    return {"mapping": selection["mapping"], "primary": selection}, {
        "kind": "bound_value_set_enum",
        "value_set": {"id": oid, "effective_date": effective},
        "evidence_level": evidence,
    }


def _mapping_admissibility(
    model: Mapping[str, Any], cda: Mapping[str, Any], xml_paths: list[Path],
    fields: dict[str, Any], details: dict[str, dict[str, Any]],
    group_results: dict[str, dict[str, Any]], value_set_members: dict[str | tuple[str, str], list[dict[str, Any]]],
) -> dict[str, Any]:
    groups, model_fields = model.get("groups", {}), model.get("fields", {})
    target_defaults: dict[str, dict[str, str]] = {}
    for path, field in model_fields.items():
        old_primary = details[path].get("primary")
        semantic = (
            _certainty_mapping(path, field, cda, value_set_members)
            or _bound_enum_mapping(
                field, cda, value_set_members,
                str(old_primary.get("target") or "")
                if isinstance(old_primary, Mapping) else None,
            )
        )
        if semantic is None:
            continue
        selection, metadata = semantic
        if old_primary is not None:
            details[path]["alternatives"] = [old_primary] + list(details[path].get("alternatives", []))
        details[path]["primary"] = selection["primary"]
        details[path]["selected"] = selection["mapping"]
        details[path]["semantic_transform"] = metadata
        fields[path] = selection["mapping"]
        for target_name, default in metadata.get("target_defaults", {}).items():
            existing = target_defaults.get(str(target_name))
            if existing is not None and existing != default:
                raise ValueError(
                    f"conflicting generated defaults for CDA target {target_name!r}"
                )
            target_defaults[str(target_name)] = dict(default)

    for path in model_fields:
        if details[path]["primary"] is None:
            details[path]["unresolved_reason"] = _unresolved_reason(
                details[path].get("alternatives", []),
                details[path].get("context"),
            )

    all_details: dict[str, dict[str, Any]] = {**group_results, **details}
    all_nodes: dict[str, Mapping[str, Any]] = {**groups, **model_fields}

    claims: dict[str, list[str]] = defaultdict(list)
    field_claims: dict[str, list[str]] = defaultdict(list)
    for path, detail in all_details.items():
        primary = detail.get("primary")
        if primary:
            primary_rules = mapping_rules(primary.get("mapping"))
            primary_targets = [
                str(rule["target"]) for rule in primary_rules
                if rule.get("mode") not in {"fallback", "fallback_if_active", "if_active"}
            ] or [primary["target"]]
            for target_name in primary_targets:
                claims[target_name].append(path)
                if path in model_fields:
                    field_claims[target_name].append(path)

    structures: dict[str, dict[str, Any]] = _for_each_rules(model, cda, {}, group_results)

    # Shared targets become executable only when their occurrence semantics are
    # explicit.  ``repeat_by_discriminator`` requires a terminology-backed
    # discriminator; singleton coalescing uses the conservative equal-or-error
    # policy.
    for target_name, paths in field_claims.items():
        if len(paths) <= 1:
            continue
        resolved = _repeat_by_discriminator_rule(
            paths, target_name, model, cda, value_set_members
        )
        if resolved is None:
            resolved = _coalesce_rule(paths, target_name, model, cda)
        if resolved is not None:
            rule_name, rule = resolved
            structures[rule_name] = rule
            branches = {
                str(branch.get("source")): branch
                for branch in rule.get("branches", []) if isinstance(branch, Mapping)
            }
            for path in paths:
                branch = branches.get(path, {})
                fields[path] = {
                    "target": str(branch.get("target") or target_name),
                    "cda_target": str(branch.get("cda_target") or target_name),
                    "structure": rule_name,
                    **({"branch": branch["branch"]} if branch.get("branch") else {}),
                }
                details[path]["selected"] = fields[path]
                details[path]["structural_rule"] = rule_name
            continue

        ranked = sorted(
            paths,
            key=lambda path: (
                CONFIDENCE.get(str(details[path].get("primary", {}).get("confidence") or "CONTEXT"), 0),
                int(details[path].get("primary", {}).get("score") or 0),
            ),
            reverse=True,
        )
        winner = ranked[0]
        winner_rank = (
            CONFIDENCE.get(str(details[winner].get("primary", {}).get("confidence") or "CONTEXT"), 0),
            int(details[winner].get("primary", {}).get("score") or 0),
        )
        runner_rank = (
            CONFIDENCE.get(str(details[ranked[1]].get("primary", {}).get("confidence") or "CONTEXT"), 0),
            int(details[ranked[1]].get("primary", {}).get("score") or 0),
        )
        if winner_rank[0] > runner_rank[0] and winner_rank[0] >= CONFIDENCE["MEDIUM"]:
            for path in paths:
                if path == winner:
                    continue
                fields[path] = None
                details[path]["selected"] = None
                details[path]["runtime_blocked"] = f"WEAKER_SHARED_TARGET({winner})"
                details[path]["shared_target_fields"] = list(paths)
            details[winner]["shared_target_winner"] = True
            continue
        for path in paths:
            fields[path] = None
            details[path]["selected"] = None
            details[path]["runtime_blocked"] = f"SHARED({len(paths)})"
            details[path]["shared_target_fields"] = list(paths)

    structures.update(_for_each_rules(model, cda, fields, group_results))

    # Neutral examples may specify how category booleans materialize repeated
    # coded statements even when the source concept's own terminology denotes
    # a disorder rather than the target discriminator.  Keep this after shared
    # target resolution: the rule must see the final direct discriminator
    # mapping so it can declare an exact-occurrence coalesce when appropriate.
    example_rules = _boolean_example_discriminator_rules(
        model,
        cda,
        xml_paths,
        {
            path: _context(path, model, group_results)
            for path in model_fields
        },
        fields,
        value_set_members,
    )
    for rule_name, generated in example_rules.items():
        rule = generated["rule"]
        selections = generated["selections"]
        structures[rule_name] = rule
        for path, selection in selections.items():
            mapping = selection["mapping"]
            member = selection["member"]
            template = selection["template"]
            binding = selection["binding"]
            primary = _candidate(
                str(mapping["target"]),
                cda.get("targets", {}).get(str(mapping["cda_target"]), {}),
                [
                    *_context_chain(_context(path, model, group_results)),
                    (
                        "ART_DECOR_EXAMPLE("
                        f"{template['id']}@{template['effective_date']})"
                    ),
                    (
                        "BOOLEAN_NEGATION("
                        f"example={str(selection['example_negation']).lower()})"
                    ),
                    (
                        f"VS({binding['id']}@"
                        f"{binding.get('effective_date') or 'latest'})"
                    ),
                    (
                        "DISCRIMINATOR("
                        f"{member.get('code')}@{member.get('codeSystem')})"
                    ),
                ],
                "STRONG",
                98,
                kind="ART_DECOR_EXAMPLE_BOOLEAN_DISCRIMINATOR",
                actionable=True,
                mapping=mapping,
                warnings=[
                    "the source boolean is represented as inverse CDA negation; "
                    "the target discriminator comes from the exact neutral example"
                ],
            )
            old_primary = details[path].get("primary")
            if old_primary is not None:
                details[path]["alternatives"] = [old_primary] + list(
                    details[path].get("alternatives", [])
                )
            fields[path] = mapping
            details[path]["selected"] = mapping
            details[path]["primary"] = primary
            details[path]["structural_rule"] = rule_name
            details[path]["semantic_transform"] = {
                "kind": "boolean_example_discriminator",
                "template": dict(template),
                "example_caption": selection["caption"],
                "example_negation": selection["example_negation"],
                "discriminator": {
                    "target": rule["discriminator"]["target"],
                    "member": dict(member),
                    "value_set": dict(binding),
                },
                "evidence_level": "STRONG",
            }
            details[path]["context"] = None
            details[path].pop("unresolved_reason", None)

    # Some occurrence boundaries can only be derived after the first scalar
    # pass has mapped sibling values (the vital-sign organizer is one example).
    # Revisit still-unmapped direct group fields against those final for_each
    # rules; this is intentionally a bounded second pass, not iterative lexical
    # propagation.
    final_occurrence_mapping = {"structures": structures}
    for path, field in model_fields.items():
        if fields.get(path) is not None:
            continue
        inherited_context = details[path].get("context")
        candidates = _repeat_scope_candidates(
            field, inherited_context, cda, final_occurrence_mapping,
        )
        if len(candidates) != 1:
            continue
        primary = candidates[0]
        fields[path] = primary["target"]
        details[path]["selected"] = primary["target"]
        details[path]["primary"] = primary
        details[path]["alternatives"] = [
            row for row in details[path].get("alternatives", [])
            if row.get("target") != primary["target"]
        ][:8]
        details[path]["context"] = None
        details[path].pop("unresolved_reason", None)

    for path, selection in list(fields.items()):
        if any(
            finite_mapping_binding_errors(
                model_fields[path],
                cda.get("targets", {}).get(cda_target_name(rule), {}),
                rule.get("transform"), cda.get("terminology_constraints", {}),
            )
            for rule in mapping_rules(selection)
        ):
            fields[path] = None
            details[path]["selected"] = None
            details[path]["runtime_blocked"] = "REQUIRED_BINDING"

    _block_unsatisfied_non_null_requirements(fields, details, cda)

    # Build the human-review inventory from the final executable selections.
    # A claim is not removed from the inventory: keeping it visible, with its
    # claimant, prevents a reviewer from silently reusing one physical leaf.
    claimed_by, occurrence_claims = _mapping_target_claims(fields, cda)
    for path, detail in details.items():
        inventory = None
        if detail.get("selected") is None:
            inventory = _possible_target_inventory(
                model_fields.get(path, {}), detail.get("context"), cda,
                claimed_by, occurrence_claims,
            )
        if inventory is not None:
            detail["possible_targets"] = inventory
        else:
            detail.pop("possible_targets", None)

    # Classify the final decision state only after shared-target, occurrence,
    # and compound-datatype passes have had a chance to change executability.
    unresolved_templates = list(cda.get("unresolved_templates", []))
    for path, detail in all_details.items():
        if detail.get("selected") is None and not detail.get("unresolved_reason"):
            detail["unresolved_reason"] = _unresolved_reason(
                detail.get("alternatives", []), detail.get("context")
            )
        gap = _gap_classification(
            path, detail, all_nodes.get(path, {}), unresolved_templates, cda
        )
        if gap is not None:
            detail["gap"] = gap
        else:
            detail.pop("gap", None)

    proposal: dict[str, Any] = {
        "version": 10,
        "model": {
            "dataset_id": model.get("meta", {}).get("dataset_id"),
            "transaction_id": model.get("meta", {}).get("transaction_id"),
            "effective_date": model.get("meta", {}).get("transaction_effective_date"),
        },
        "target": {
            "format": "cda",
            "template": cda.get("document_template", {}).get("name"),
        },
        "fields": fields,
        "field_reviews": {},
        "narratives": {},
        "structures": structures,
        "defaults": {
            "required_unmapped": {"nullFlavor": "NI"},
        },
        "target_defaults": target_defaults,
    }

    return proposal

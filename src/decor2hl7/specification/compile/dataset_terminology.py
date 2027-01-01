"""Compile frozen terminology, coded domains and logical options."""

from __future__ import annotations
from collections import Counter
from typing import Any, Iterable, Mapping, cast
import xml.etree.ElementTree as ET
import re
from ..retrieval.xml import child_text, clean, local
from ..retrieval.expansion import normalized_value_sets


NULLFLAVOR_CS = "2.16.840.1.113883.5.1008"


TYPE_NAMES = {
    "string": "text",
    "text": "text",
    "identifier": "identifier",
    "datetime": "datetime",
    "date": "date",
    "boolean": "boolean",
    "code": "code",
    "quantity": "quantity",
    "decimal": "decimal",
    "integer": "integer",
    "count": "integer",
    "ordinal": "ordinal",
    "duration": "duration",
}


LEADING_OPTION_RANK = re.compile(
    r"^\s*([0-9]+)(?![0-9-])(?:\s*(?:punkte?|score))?\b",
    re.I,
)


EXPLICIT_OPTION_RANK = re.compile(
    r"\b(?:rank(?:in)?|rang|score)\s*[:=#-]?\s*([0-9]+)\b"
    r"|\b([0-9]+)\s*(?:punkte?|score)\b",
    re.I,
)


def _number(raw: str | None) -> int | float | None:
    if raw in (None, ""):
        return None
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return int(value) if value.is_integer() else value


def _option_ordinal(label: str, synonyms: Iterable[str]) -> int | None:
    """Return rank evidence without treating unqualified synonyms as ranks."""
    leading = LEADING_OPTION_RANK.match(label)
    if leading:
        return int(leading.group(1))
    for text in [label, *synonyms]:
        explicit = EXPLICIT_OPTION_RANK.search(text)
        if explicit:
            return int(next(
                group for group in explicit.groups() if group is not None
            ))
    return None


def _dominant_code_system(entry: Mapping[str, Any]) -> str | None:
    counts: Counter[str] = Counter(
        cast(str, item["code_system"])
        for code, item in entry.get("codes", {}).items()
        if item.get("code_system") and item.get("code_system") != NULLFLAVOR_CS
        and code not in entry.get("exceptions", [])
    )
    if counts:
        return counts.most_common(1)[0][0]
    for system in entry.get("code_systems", []):
        if system != NULLFLAVOR_CS:
            return str(system)
    return None


def _value_set_key(oid: str, effective: str | None) -> str:
    return f"{oid}@{effective or ''}"


def _parse_value_sets(root: ET.Element) -> dict[str, dict[str, Any]]:
    """Parse value-set revisions without merging different effective dates."""
    if local(root.tag) == "valueSetExpansionSet":
        return {
            key: entry
            for definition in normalized_value_sets(root)
            for key, entry in _parse_value_sets(definition).items()
        }
    out: dict[str, dict[str, Any]] = {}
    for node in root.iter():
        if local(node.tag) != "valueSet" or not node.get("id"):
            continue
        oid = node.get("id") or ""
        effective = node.get("effectiveDate") or ""
        key = _value_set_key(oid, effective)
        entry = out.setdefault(key, {
            "id": oid, "effective_date": effective,
            "name": clean(node.get("displayName") or node.get("name")),
            "code_systems": [], "codes": {}, "labels": {}, "exceptions": [],
            "includes": [], "unresolved_includes": [],
        })
        for child in node:
            if local(child.tag) == "sourceCodeSystem" and child.get("id"):
                source_system = child.get("id") or ""
                if source_system not in entry["code_systems"]:
                    entry["code_systems"].append(source_system)
        for child in node.iter():
            kind = local(child.tag)
            if kind == "include":
                include = {
                    "ref": child.get("ref") or "",
                    "effective_date": child.get("effectiveDate") or child.get("flexibility") or "",
                    "code": child.get("code") or "",
                    "code_system": child.get("codeSystem") or "",
                    "op": child.get("op") or "",
                }
                if any(include.values()) and include not in entry["includes"]:
                    entry["includes"].append(include)
                continue
            if kind not in {"concept", "exception"}:
                continue
            if str(child.get("type") or "").upper() == "A":
                continue
            code = child.get("code")
            code_system = child.get("codeSystem")
            if not code or not code_system:
                continue
            label = child_text(child, "name") or clean(child.get("displayName"))
            entry["codes"][code] = {
                "label": label, "code_system": code_system,
                "display_name": child.get("displayName") or label,
            }
            if label:
                entry["labels"].setdefault(label, code)
            if kind == "exception":
                entry["exceptions"].append(code)
    for entry in out.values():
        entry["code_system"] = _dominant_code_system(entry)
    return out


def _merge_value_set_entry(current: Mapping[str, Any], entry: Mapping[str, Any]) -> dict[str, Any]:
    """Merge two definitions of the same value-set revision only."""
    merged = dict(current)
    merged["codes"] = {**dict(current.get("codes", {})), **dict(entry.get("codes", {}))}
    merged["labels"] = {**dict(current.get("labels", {})), **dict(entry.get("labels", {}))}
    merged["exceptions"] = list(dict.fromkeys(
        list(current.get("exceptions", [])) + list(entry.get("exceptions", []))
    ))
    merged["code_systems"] = list(dict.fromkeys(
        list(current.get("code_systems", [])) + list(entry.get("code_systems", []))
    ))
    includes = [dict(item) for item in current.get("includes", [])]
    for include in entry.get("includes", []):
        if include not in includes:
            includes.append(dict(include))
    merged["includes"] = includes
    for name in ("name", "code_system"):
        if entry.get(name):
            merged[name] = entry.get(name)
    return merged


def _parse_code_systems(root: ET.Element) -> dict[str, dict[str, Any]]:
    """Parse local DECOR code systems used to expand composed value sets."""
    out: dict[str, dict[str, Any]] = {}
    for node in root.iter():
        if local(node.tag) != "codeSystem" or not node.get("id"):
            continue
        oid = node.get("id") or ""
        effective = node.get("effectiveDate") or ""
        key = _value_set_key(oid, effective)
        entry = out.setdefault(key, {
            "id": oid, "effective_date": effective, "codes": {},
        })
        for concept in node.iter():
            if local(concept.tag) != "codedConcept" or not concept.get("code"):
                continue
            code = concept.get("code") or ""
            preferred = ""
            fallback = ""
            for designation in concept:
                if local(designation.tag) != "designation" or not designation.get("displayName"):
                    continue
                label = designation.get("displayName") or ""
                if not fallback:
                    fallback = label
                if designation.get("language") == "de-DE" and designation.get("type") == "preferred":
                    preferred = label
                    break
                if not preferred and designation.get("type") == "preferred":
                    preferred = label
            parents = [
                child.get("code") or "" for child in concept
                if local(child.tag) == "parent" and child.get("code")
            ]
            entry["codes"][code] = {
                "label": preferred or fallback or code,
                "display_name": preferred or fallback or code,
                "parents": list(dict.fromkeys(parents)),
            }
    return out


def _resolve_revision(
    oid: str, effective: str, revisions: Mapping[str, Mapping[str, Any]]
) -> Mapping[str, Any]:
    exact = revisions.get(_value_set_key(oid, effective)) if effective else None
    if exact is not None:
        return exact
    rows = [value for value in revisions.values() if str(value.get("id") or "") == oid]
    if not rows:
        return {}
    if effective:
        return {}
    rows.sort(key=lambda value: str(value.get("effective_date") or ""))
    return rows[-1]


def _descendants(code_system: Mapping[str, Any], anchor: str, include_anchor: bool) -> set[str]:
    codes = code_system.get("codes", {})
    selected: set[str] = {anchor} if include_anchor and anchor in codes else set()
    frontier = {anchor}
    while frontier:
        next_frontier: set[str] = set()
        for code, item in codes.items():
            if code in selected:
                continue
            if any(parent in frontier for parent in item.get("parents", [])):
                selected.add(str(code))
                next_frontier.add(str(code))
        frontier = next_frontier
    if not include_anchor:
        selected.discard(anchor)
    return selected


def _expand_value_sets(
    value_sets: dict[str, dict[str, Any]], code_systems: Mapping[str, Mapping[str, Any]]
) -> None:
    """Expand local value-set includes without consulting live terminology.

    Supported DECOR compositions are value-set ``include/@ref`` and local
    code-system includes using direct code, ``is-a`` or ``descendent-of``.
    Unresolvable external/composed inclusions stay explicit in the model.
    """
    visiting: set[str] = set()
    done: set[str] = set()

    def add_code(entry: dict[str, Any], code: str, system: str, item: Mapping[str, Any]) -> None:
        label = str(item.get("label") or item.get("display_name") or code)
        entry["codes"].setdefault(code, {
            "label": label, "code_system": system,
            "display_name": item.get("display_name") or label,
        })
        if label:
            entry["labels"].setdefault(label, code)
        if system and system not in entry["code_systems"]:
            entry["code_systems"].append(system)

    def expand(key: str) -> None:
        if key in done or key in visiting or key not in value_sets:
            return
        visiting.add(key)
        entry = value_sets[key]
        unresolved: list[dict[str, str]] = []
        for include in entry.get("includes", []):
            ref = str(include.get("ref") or "")
            if ref:
                referred = _resolve_revision(
                    ref, str(include.get("effective_date") or ""), value_sets
                )
                if not referred:
                    unresolved.append(dict(include))
                    continue
                referred_key = _value_set_key(
                    str(referred.get("id") or ""), str(referred.get("effective_date") or "")
                )
                expand(referred_key)
                for code, item in referred.get("codes", {}).items():
                    add_code(entry, str(code), str(item.get("code_system") or ""), item)
                continue

            code = str(include.get("code") or "")
            system = str(include.get("code_system") or "")
            if not code or not system:
                unresolved.append(dict(include))
                continue
            code_system = _resolve_revision(
                system, str(include.get("effective_date") or ""), code_systems
            )
            if not code_system:
                unresolved.append(dict(include))
                continue
            op = str(include.get("op") or "").casefold()
            if op in {"descendent-of", "descendant-of"}:
                selected = _descendants(code_system, code, False)
            elif op in {"is-a", "isa"}:
                selected = _descendants(code_system, code, True)
            elif op in {"", "equal", "="}:
                selected = {code} if code in code_system.get("codes", {}) else set()
            else:
                unresolved.append(dict(include))
                continue
            if not selected:
                unresolved.append(dict(include))
                continue
            for selected_code in selected:
                item = code_system.get("codes", {}).get(selected_code, {})
                add_code(entry, selected_code, system, item)
        entry["unresolved_includes"] = unresolved
        entry["code_system"] = _dominant_code_system(entry)
        visiting.remove(key)
        done.add(key)

    for key in list(value_sets):
        expand(key)


def _value_domain(domain: ET.Element, node: dict[str, Any]) -> None:
    for child in domain:
        kind = local(child.tag)
        if kind == "property":
            for source, target in (
                ("unit", "unit"),
                ("minInclude", "min_value"),
                ("maxInclude", "max_value"),
                ("minLength", "min_length"),
                ("maxLength", "max_length"),
            ):
                if child.get(source) is not None:
                    if target == "unit":
                        unit = str(child.get(source) or "").strip()
                        units = node.setdefault("units", [])
                        if unit and unit not in units:
                            units.append(unit)
                        if len(units) == 1:
                            node["unit"] = units[0]
                        else:
                            # Several property rows describe an admitted unit
                            # set.  Treating the final row as one fixed unit
                            # silently rejects every other published member.
                            node.pop("unit", None)
                    else:
                        node[target] = _number(child.get(source))
            if child.get("timeStampPrecision"):
                node["precision"] = child.get("timeStampPrecision")
        elif kind == "conceptList":
            options: list[str] = []
            details: dict[str, dict[str, Any]] = {}
            source_members = [
                item for item in child
                if local(item.tag) in {"concept", "exception"}
            ]
            members = [
                item for item in source_members
                if str(item.get("type") or "").upper() != "A"
            ]
            abstract_members = [
                {
                    "id": str(item.get("id") or ""),
                    "label": child_text(item, "name"),
                    "level": str(item.get("level") or ""),
                }
                for item in source_members
                if str(item.get("type") or "").upper() == "A"
            ]
            references = [
                {
                    "kind": local(item.tag),
                    "ref": item.get("ref") or "",
                    "code": item.get("code") or "",
                    "code_system": item.get("codeSystem") or "",
                    "effective_date": (
                        item.get("effectiveDate")
                        or item.get("flexibility")
                        or ""
                    ),
                }
                for item in child
                if local(item.tag) in {"include", "valueSet"}
            ]
            unrecognized = sorted({
                local(item.tag) for item in child
                if local(item.tag) not in {
                    "concept", "exception", "include", "valueSet",
                }
            })
            # A conceptList is owned by its dataset concept.  Preserve that
            # identity even when it intentionally has no members: an empty
            # owned list is an explicit open coded domain, not a missing
            # standalone ValueSet artifact.
            coded_domain = {
                "kind": "inline_concept_list",
                "id": child.get("id") or "",
                "status": (
                    "enumerated" if members else
                    "referenced" if references else
                    "unresolved" if unrecognized else
                    "unconstrained"
                ),
                "member_count": len(members),
                "references": references,
                "unrecognized_children": unrecognized,
            }
            if abstract_members:
                coded_domain.update({
                    "source_member_count": len(source_members),
                    "abstract_member_count": len(abstract_members),
                    "abstract_members": abstract_members,
                })
            node["coded_domain"] = coded_domain
            for item in child:
                if local(item.tag) not in {"concept", "exception"}:
                    continue
                # ART-DECOR type A is a hierarchy heading, not an instance
                # code that a user or mapping may select.
                if str(item.get("type") or "").upper() == "A":
                    continue
                label = child_text(item, "name")
                if not label:
                    continue
                options.append(label)
                synonyms = [
                    "".join(part.itertext()).strip()
                    for part in list(item) if local(part.tag) == "synonym"
                ]
                info: dict[str, Any] = {
                    "synonyms": [value for value in synonyms if value],
                }
                if item.get("id"):
                    # ``terminologyAssociation/@conceptId`` identifies the
                    # concrete concept-list member, not its mutable label.
                    # Retain that owner identity so formal codification can be
                    # joined without a label or suffix heuristic.
                    info["concept_id"] = str(item.get("id"))
                if (
                    local(item.tag) == "exception"
                    or str(item.get("exception") or "").casefold() == "true"
                ):
                    info["exception"] = True
                # A bare number is ordinal evidence only at the start of the
                # option's label. Unqualified synonyms are commonly codes or
                # taxonomy numbers. An explicit rank/score phrase remains
                # admissible in either the label or a synonym.
                ordinal = _option_ordinal(label, info["synonyms"])
                if ordinal is not None:
                    info["ordinal"] = ordinal
                details[label] = info
            # A score transform must be injective.  Some ordinary coded lists
            # start their labels with numbers (triage bands are a common
            # example); duplicate extracted values prove that those numbers do
            # not form an ordinal scale for this option list.
            ordinals = [
                info["ordinal"] for info in details.values()
                if info.get("ordinal") is not None
            ]
            if len(ordinals) != len(set(ordinals)):
                for info in details.values():
                    info.pop("ordinal", None)
            node["options"] = options
            if details:
                node["option_details"] = details


def _resolve_value_set(oid: str, effective: str, value_sets: Mapping[str, Mapping[str, Any]]) -> Mapping[str, Any]:
    # ``dynamic`` is a request policy, not an effective-date identity.  The
    # compiled terminology index contains only frozen revisions, so resolve a
    # dynamic request exactly like an undated request and retain the newest
    # available frozen revision.
    frozen = "" if effective.strip().casefold() == "dynamic" else effective
    exact = value_sets.get(_value_set_key(oid, frozen)) if frozen else None
    if exact is not None:
        return exact
    rows = [value for value in value_sets.values() if str(value.get("id") or "") == oid]
    if not rows or frozen:
        return {}
    rows.sort(key=lambda value: str(value.get("effective_date") or ""))
    return rows[-1]


def _formal_value_set_refs(
    field: Mapping[str, Any], value_sets: Mapping[str, Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Return the effective bindings used by formal members and status.

    ART-DECOR analysis can expose both an embedded dated definition and a
    dynamic terminology association for the same OID.  Those are two views of
    one binding, not permission to union revisions.  The dynamic association
    therefore wins for that OID and is frozen to the newest compiled revision;
    explicit-only bindings remain exact and never fall back.
    """
    raw = list(field.get("value_set_refs", [])) or [
        {"id": oid, "effective_date": ""} for oid in field.get("value_sets", [])
    ]
    dynamic_oids = {
        str(ref.get("id") or "")
        for ref in raw
        if str(ref.get("effective_date") or "").strip().casefold() == "dynamic"
    }
    result: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for ref in raw:
        oid = str(ref.get("id") or "")
        effective = str(ref.get("effective_date") or "")
        if oid in dynamic_oids and effective.strip().casefold() != "dynamic":
            continue
        value_set = _resolve_value_set(oid, effective, value_sets)
        frozen = str(value_set.get("effective_date") or effective)
        key = (oid, frozen)
        if key in seen:
            continue
        seen.add(key)
        result.append({"id": oid, "effective_date": frozen})
    return result


def _formal_values(
    field: Mapping[str, Any], value_sets: Mapping[str, Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    values: dict[str, dict[str, Any]] = {}
    refs = _formal_value_set_refs(field, value_sets)
    for ref in refs:
        oid = str(ref.get("id") or "")
        effective = str(ref.get("effective_date") or "")
        value_set = _resolve_value_set(oid, effective, value_sets)
        for code, item in value_set.get("codes", {}).items():
            label = str(item.get("label") or item.get("display_name") or code)
            key = label if label not in values or values[label].get("code") == code else str(code)
            values[key] = {
                "code": code, "code_system": item.get("code_system"),
                "display_name": item.get("display_name") or label, "value_set": oid,
                "value_set_effective_date": value_set.get("effective_date"),
            }
    return values


def _formal_domain_status(
    field: Mapping[str, Any], value_sets: Mapping[str, Mapping[str, Any]],
) -> dict[str, Any]:
    refs = _formal_value_set_refs(field, value_sets)
    missing: list[dict[str, str]] = []
    unresolved: list[dict[str, str]] = []
    for ref in refs:
        oid = str(ref.get("id") or "")
        effective = str(ref.get("effective_date") or "")
        value_set = _resolve_value_set(oid, effective, value_sets)
        if not value_set or not value_set.get("codes"):
            missing.append({"id": oid, "effective_date": effective})
        if value_set:
            unresolved.extend(
                dict(include) for include in value_set.get("unresolved_includes", [])
            )
    coded_domain = field.get("coded_domain", {})
    inline_status = (
        str(coded_domain.get("status") or "")
        if isinstance(coded_domain, Mapping) else ""
    )
    if refs:
        status = "unresolved" if missing or unresolved else "bound"
        complete = not missing and not unresolved
    elif inline_status == "unconstrained":
        status = "unconstrained"
        complete = True
    elif inline_status == "enumerated":
        status = "logical"
        complete = False
    elif inline_status in {"referenced", "unresolved"}:
        status = "unresolved"
        complete = False
    else:
        status = "unbound"
        complete = False
    return {
        "bound": bool(refs),
        "status": status,
        "complete": complete,
        "missing_value_sets": missing,
        "unresolved_includes": unresolved,
    }


def _logical_values(field: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    values: dict[str, dict[str, Any]] = {}
    option_details = (
        field.get("option_details", {})
        if isinstance(field.get("option_details"), Mapping) else {}
    )
    for label in field.get("options", []):
        info = {"display_name": label}
        detail = option_details.get(str(label), {}) if isinstance(option_details, Mapping) else {}
        if isinstance(detail, Mapping):
            for key in ("concept_id", "exception"):
                if detail.get(key) is not None:
                    info[key] = detail.get(key)
            if detail.get("synonyms"):
                info["synonyms"] = list(detail.get("synonyms", []))
            if detail.get("ordinal") is not None:
                info["ordinal"] = detail.get("ordinal")
        values.setdefault(str(label), info)
    return values


def _associate_logical_options_with_formal_members(
    field: Mapping[str, Any],
    logical_values: dict[str, dict[str, Any]],
    formal_values: Mapping[str, Mapping[str, Any]],
    formal_status: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Join owner-defined concept-list members to their formal codifications.

    The ART-DECOR join key is the exact concept identity carried by
    ``conceptList/concept/@id`` and ``terminologyAssociation/@conceptId``.
    Labels, identifier suffixes, relationship neighbours, and code-only
    matches are deliberately insufficient.  The associated code/system pair
    must also be one exact member of the selected complete formal binding.
    """
    if not formal_status.get("bound") or not formal_status.get("complete"):
        return []

    formal_by_pair: dict[tuple[str, str], set[str]] = {}
    for canonical, raw_info in formal_values.items():
        info = raw_info if isinstance(raw_info, Mapping) else {}
        code = str(info.get("code") or "")
        system = str(info.get("code_system") or "")
        if code and system:
            formal_by_pair.setdefault((code, system), set()).add(str(canonical))

    associations_by_concept: dict[str, list[Mapping[str, Any]]] = {}
    for association in field.get("terminology_associations", []):
        if not isinstance(association, Mapping):
            continue
        concept_id = str(association.get("source_concept_id") or "")
        if concept_id:
            associations_by_concept.setdefault(concept_id, []).append(association)

    diagnostics: list[dict[str, Any]] = []
    for label, option in logical_values.items():
        concept_id = str(option.get("concept_id") or "")
        if not concept_id:
            continue
        rows = associations_by_concept.get(concept_id, [])
        declared_pairs = {
            (
                str(row.get("code") or ""),
                str(row.get("code_system") or ""),
            )
            for row in rows
            if row.get("code") or row.get("code_system")
        }
        admitted = {
            canonical
            for pair in declared_pairs
            if pair[0] and pair[1]
            for canonical in formal_by_pair.get(pair, set())
        }
        associated_members = [
            {
                "canonical": canonical,
                "concept_id": concept_id,
                "code": str(formal_values[canonical].get("code") or ""),
                "code_system": str(
                    formal_values[canonical].get("code_system") or ""
                ),
                **(
                    {
                        "display_name": str(
                            formal_values[canonical].get("display_name")
                        )
                    }
                    if formal_values[canonical].get("display_name") else {}
                ),
                **(
                    {
                        "value_set": str(
                            formal_values[canonical].get("value_set")
                        )
                    }
                    if formal_values[canonical].get("value_set") else {}
                ),
                **(
                    {
                        "value_set_effective_date": str(
                            formal_values[canonical].get(
                                "value_set_effective_date"
                            )
                        )
                    }
                    if formal_values[canonical].get(
                        "value_set_effective_date"
                    ) else {}
                ),
            }
            for canonical in sorted(admitted)
        ]
        if associated_members:
            # Preserve every exact admitted association. A source-side alias
            # requires one member, while a later CDA target binding may
            # legitimately disambiguate several members by ValueSet.
            option["terminology_associations"] = associated_members
        if len(admitted) == 1:
            option["terminology_association"] = dict(associated_members[0])
            continue
        if declared_pairs:
            diagnostics.append({
                "kind": (
                    "ambiguous-formal-member"
                    if len(admitted) > 1 else "outside-formal-domain"
                ),
                "label": label,
                "concept_id": concept_id,
                "declared": [
                    {"code": code, "code_system": system}
                    for code, system in sorted(declared_pairs)
                ],
                "admitted_canonical_values": sorted(admitted),
            })
    return diagnostics

"""Parse dataset concepts and apply exact owner composition rules."""

from __future__ import annotations
from typing import Any, Iterable, Mapping
import xml.etree.ElementTree as ET
from ..retrieval.xml import child_text, clean, local
from .dataset_terminology import TYPE_NAMES, _value_domain


OBJECT_RELATIONSHIP_MEANINGS = {
    "REPL": "replacement",
    "SPEC": "specialization",
    "GEN": "generalization",
    "COPY": "design-copy",
    "ADAPT": "adaptation",
    "EQUIV": "design-equivalence",
    "VERSION": "version",
    "BACKWD": "backward-compatible",
    "DRIV": "model-derived",
}


def _association_scope(
    source_concept: str | None,
    selected_concept: str | None,
    original_concepts: Iterable[str] = (),
) -> str:
    """Classify a direct association without discarding its provenance."""
    source = str(source_concept or "")
    selected = str(selected_concept or "")
    if source and source == selected:
        return "selected-concept"
    # ART-DECOR keeps the original conceptId on associations copied through
    # formal inherit/contains compilation. Require that explicit original:
    # suffix similarity also occurs for option concepts and is not evidence.
    if source and source in {
        str(value) for value in original_concepts if value
    }:
        return "original-concept"
    return "related-concept"


def _reference_metadata(node: ET.Element, *, contains: bool) -> dict[str, str]:
    """Preserve the owner-defined inherit/contains reference attributes."""
    result = {
        "ref": node.get("ref") or "",
        (
            "flexibility" if contains else "effective_date"
        ): (
            node.get("flexibility") if contains
            else node.get("effectiveDate")
        ) or "",
        "prefix": node.get("prefix") or "",
        "dataset_id": node.get("datasetId") or "",
        "dataset_effective_date": node.get("datasetEffectiveDate") or "",
        "original_id": node.get("originalId") or "",
        "original_effective_date": node.get("originalEffectiveDate") or "",
        "original_prefix": node.get("originalPrefix") or "",
        # ``i*`` is the terminology used by the ART-DECOR compiled response
        # for the resolved referenced concept.
        "i_type": node.get("iType") or "",
        "i_effective_date": node.get("iEffectiveDate") or "",
        "i_status_code": node.get("iStatusCode") or "",
    }
    return {key: value for key, value in result.items() if value}


def _relationship_metadata(node: ET.Element) -> dict[str, str]:
    """Retain an ART-DECOR relationship as provenance, never as inheritance."""
    relationship_type = node.get("type") or "REL"
    result = {
        "type": relationship_type,
        "owner_meaning": OBJECT_RELATIONSHIP_MEANINGS.get(
            relationship_type, "relationship"
        ),
        # DECOR.xsd ObjectRelationships: implicit, unchecked reader hints.
        "execution": "hint-only",
        "ref": node.get("ref") or "",
        "flexibility": node.get("flexibility") or "",
        "prefix": node.get("prefix") or "",
        "dataset_id": node.get("datasetId") or "",
        "dataset_effective_date": node.get("datasetEffectiveDate") or "",
        "i_type": node.get("iType") or "",
        "i_effective_date": node.get("iEffectiveDate") or "",
        "i_status_code": node.get("iStatusCode") or "",
    }
    return {key: value for key, value in result.items() if value}


def _formal_original_ids(node: Mapping[str, Any]) -> list[str]:
    """Return only ids from formal inherit/contains original resolution."""
    values: list[str] = []
    for kind in ("inherit", "contains"):
        reference = node.get(kind)
        if not isinstance(reference, Mapping):
            continue
        values.extend((
            str(reference.get("ref") or ""),
            str(reference.get("original_id") or ""),
        ))
    return list(dict.fromkeys(value for value in values if value))


def _concept_node(concept: ET.Element, path: str, parent: str | None) -> dict[str, Any]:
    minimum = concept.get("minimumMultiplicity") or "0"
    maximum = concept.get("maximumMultiplicity") or "1"
    result: dict[str, Any] = {
        "path": path,
        "parent": parent,
        "name": child_text(concept, "name"),
        "description": child_text(concept, "desc"),
        "comment": child_text(concept, "comment"),
        "concept": concept.get("id"),
        "short_name": concept.get("shortName"),
        "kind": concept.get("type") or "item",
        "min": int(minimum) if minimum.isdigit() else 0,
        "max": None if maximum == "*" else (int(maximum) if maximum.isdigit() else 1),
        "repeating": maximum == "*",
        "required": concept.get("isMandatory") == "true" or (minimum.isdigit() and int(minimum) >= 1),
        "type": None,
        "value_sets": [],
        "value_set_refs": [],
        "codes": [],
        "contains": None,
        "inherit": None,
        "relationships": [],
        "terminology_associations": [],
        "effective_date": concept.get("effectiveDate") or "",
    }
    for child in concept:
        kind = local(child.tag)
        if kind == "implementation":
            result["implementation"] = clean(child.get("markdown"))
        if kind == "valueDomain":
            raw_type = child.get("type") or ""
            result["type"] = TYPE_NAMES.get(raw_type, raw_type or None)
            _value_domain(child, result)
        elif kind == "valueSet" and child.get("id"):
            oid = child.get("id") or ""
            result["value_sets"].append(oid)
            result["value_set_refs"].append({
                "id": oid,
                "effective_date": child.get("effectiveDate") or child.get("flexibility") or "",
            })
        elif kind == "contains" and child.get("ref"):
            result["contains"] = _reference_metadata(child, contains=True)
        elif kind == "inherit" and child.get("ref"):
            result["inherit"] = _reference_metadata(child, contains=False)
        elif kind == "relationship" and child.get("ref"):
            result["relationships"].append(_relationship_metadata(child))
        elif kind == "terminologyAssociation":
            association = {
                "source_concept_id": child.get("conceptId") or concept.get("id"),
                "selected_concept_id": concept.get("id"),
                "code": child.get("code"),
                "code_system": child.get("codeSystem"),
                "display_name": child.get("displayName"),
                "value_set": child.get("valueSet"),
                "effective_date": child.get("effectiveDate"),
                "flexibility": child.get("flexibility"),
                "equivalence": child.get("equivalence"),
                "form": "analysis",
                "direct": True,
                "scope": "unclassified",
            }
            result["terminology_associations"].append(association)
            if child.get("valueSet"):
                oid = child.get("valueSet") or ""
                result["value_sets"].append(oid)
                result["value_set_refs"].append({
                    "id": oid,
                    "effective_date": child.get("flexibility") or "",
                })
    for association in result["terminology_associations"]:
        scope = _association_scope(
            association.get("source_concept_id"),
            concept.get("id"),
            _formal_original_ids(result),
        )
        association["scope"] = scope
        if association.get("code") and scope in {"selected-concept", "original-concept"}:
            result["codes"].append({
                "code": association.get("code"),
                "code_system": association.get("code_system"),
                "display_name": association.get("display_name"),
                "equivalence": association.get("equivalence"),
                "source_concept_id": association.get("source_concept_id"),
                "scope": scope,
                "applies_to_selected_concept": True,
                "form": "analysis",
            })
    result["value_sets"] = list(dict.fromkeys(result["value_sets"]))
    seen_refs: set[tuple[str, str]] = set()
    refs: list[dict[str, str]] = []
    for ref in result["value_set_refs"]:
        key = (str(ref.get("id") or ""), str(ref.get("effective_date") or ""))
        if key not in seen_refs:
            seen_refs.add(key)
            refs.append({"id": key[0], "effective_date": key[1]})
    result["value_set_refs"] = refs
    return result


def _source_selections(root: ET.Element) -> dict[str, dict[str, Any]]:
    """Parse the authoritative transaction selection and its direct evidence."""
    selections: dict[str, dict[str, Any]] = {}
    for concept in root.iter():
        if local(concept.tag) != "concept" or not concept.get("ref"):
            continue
        reference = concept.get("ref") or ""
        row = selections.setdefault(reference, {
            "minimum": concept.get("minimumMultiplicity"),
            "maximum": concept.get("maximumMultiplicity"),
            "conformance": concept.get("conformance"),
            "associations": [],
        })
        for child in concept:
            if local(child.tag) != "terminologyAssociation":
                continue
            row["associations"].append({
                "source_concept_id": child.get("conceptId") or reference,
                "selected_concept_id": reference,
                "code": child.get("code"),
                "code_system": child.get("codeSystem"),
                "display_name": child.get("displayName"),
                "value_set": child.get("valueSet"),
                "effective_date": child.get("effectiveDate"),
                "flexibility": child.get("flexibility"),
                "equivalence": child.get("equivalence"),
                "form": "source",
                "direct": True,
            "scope": _association_scope(child.get("conceptId"), reference),
            })
    return selections


def _apply_source_selections(
    nodes: dict[str, dict[str, Any]], selections: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    by_concept = {
        str(node.get("concept") or ""): node
        for node in nodes.values() if node.get("concept")
    }
    unresolved: list[str] = []
    for concept_id, selection in selections.items():
        node = by_concept.get(concept_id)
        if node is None:
            unresolved.append(concept_id)
            continue
        minimum = str(selection.get("minimum") or "")
        maximum = str(selection.get("maximum") or "")
        if minimum.isdigit():
            node["min"] = int(minimum)
            node["required"] = int(minimum) >= 1
        if maximum:
            node["max"] = None if maximum == "*" else (
                int(maximum) if maximum.isdigit() else node.get("max")
            )
            node["repeating"] = maximum == "*"
        associations = list(selection.get("associations", []))
        for association in associations:
            applied = dict(association)
            applied["scope"] = _association_scope(
                applied.get("source_concept_id"),
                node.get("concept"),
                _formal_original_ids(node),
            )
            if applied not in node["terminology_associations"]:
                node["terminology_associations"].append(applied)
            value_set = str(applied.get("value_set") or "")
            if value_set:
                node["value_sets"].append(value_set)
                node["value_set_refs"].append({
                    "id": value_set,
                    "effective_date": str(applied.get("flexibility") or ""),
                })
            code = str(applied.get("code") or "")
            scope = str(applied.get("scope") or "related-concept")
            if code and scope in {"selected-concept", "original-concept"}:
                candidate = {
                    "code": code,
                    "code_system": applied.get("code_system"),
                    "display_name": applied.get("display_name"),
                    "equivalence": applied.get("equivalence"),
                    "source_concept_id": applied.get("source_concept_id"),
                    "scope": scope,
                    "applies_to_selected_concept": True,
                    "form": "source",
                }
                if candidate not in node["codes"]:
                    node["codes"].append(candidate)
        node["value_sets"] = list(dict.fromkeys(node["value_sets"]))
        seen_refs: set[tuple[str, str]] = set()
        unique_refs: list[dict[str, str]] = []
        for ref in node["value_set_refs"]:
            key = (
                str(ref.get("id") or ""),
                str(ref.get("effective_date") or ""),
            )
            if key in seen_refs:
                continue
            seen_refs.add(key)
            unique_refs.append({"id": key[0], "effective_date": key[1]})
        node["value_set_refs"] = unique_refs
    return unresolved


def _parse_nodes(root: ET.Element) -> dict[str, dict[str, Any]]:
    nodes: dict[str, dict[str, Any]] = {}

    def visit(parent: ET.Element, prefix: list[str]) -> None:
        for child in parent:
            if local(child.tag) != "concept" or not child.get("shortName"):
                continue
            parts = prefix + [child.get("shortName") or ""]
            path = ".".join(parts)
            nodes[path] = _concept_node(child, path, ".".join(prefix) or None)
            visit(child, parts)

    visit(root, [])
    return nodes


def _concept_catalog(
    node_sets: Iterable[dict[str, dict[str, Any]]],
) -> dict[str, list[tuple[dict[str, dict[str, Any]], str, dict[str, Any]]]]:
    catalog: dict[
        str, list[tuple[dict[str, dict[str, Any]], str, dict[str, Any]]]
    ] = {}
    for nodes in node_sets:
        for path, node in nodes.items():
            concept = str(node.get("concept") or "")
            if concept:
                catalog.setdefault(concept, []).append((nodes, path, node))
    return catalog


def _select_concept(
    catalog: Mapping[
        str, list[tuple[dict[str, dict[str, Any]], str, dict[str, Any]]]
    ],
    concept_id: str,
    effective_date: str = "",
) -> tuple[dict[str, dict[str, Any]], str, dict[str, Any]] | None:
    rows = list(catalog.get(concept_id, []))
    if effective_date:
        rows = [
            row for row in rows
            if str(row[2].get("effective_date") or "") == effective_date
        ]
    elif len(rows) > 1:
        newest = max(str(row[2].get("effective_date") or "") for row in rows)
        rows = [
            row for row in rows
            if str(row[2].get("effective_date") or "") == newest
        ]
    # An ambiguous concept revision must not be chosen by input order.
    return rows[0] if len(rows) == 1 else None


def _compiled_terminal_original_spec_locator(
    host: Mapping[str, Any],
) -> tuple[str, str] | None:
    """Recognize ART-DECOR's compiled terminal-original SPEC locator.

    ``getFullConcept`` emits this relationship only after it has followed a
    formal inherit/contains chain. Matching the complete contains context keeps
    an ordinary SPEC relationship from becoming a structural reference.
    """
    contains = host.get("contains")
    if not isinstance(contains, Mapping):
        return None
    original_effective = str(contains.get("i_effective_date") or "")
    dataset_id = str(contains.get("dataset_id") or "")
    if not original_effective or not dataset_id:
        return None
    matches: set[tuple[str, str]] = set()
    for relationship in host.get("relationships", []):
        if not isinstance(relationship, Mapping):
            continue
        if str(relationship.get("type") or "") != "SPEC":
            continue
        reference = str(relationship.get("ref") or "")
        flexibility = str(relationship.get("flexibility") or "")
        if not reference or flexibility != original_effective:
            continue
        if str(relationship.get("dataset_id") or "") != dataset_id:
            continue
        for key in ("dataset_effective_date", "prefix", "i_type"):
            expected = str(contains.get(key) or "")
            actual = str(relationship.get(key) or "")
            if expected and actual != expected:
                break
        else:
            related_effective = str(
                relationship.get("i_effective_date") or ""
            )
            if related_effective and related_effective != original_effective:
                continue
            matches.add((reference, flexibility))
    return next(iter(matches)) if len(matches) == 1 else None


def _dereference_contains_descendants(
    base: dict[str, dict[str, Any]],
    extra_sets: Iterable[dict[str, dict[str, Any]]],
) -> int:
    """Attach only a formally contained concept's stored descendants."""
    extras = list(extra_sets)
    catalog = _concept_catalog(extras)
    additions: dict[str, dict[str, Any]] = {}
    for host_path, host in list(base.items()):
        contains = host.get("contains")
        if not isinstance(contains, Mapping):
            continue
        literal = (
            str(contains.get("ref") or ""),
            str(contains.get("flexibility") or ""),
            "contains",
        )
        original = (
            str(contains.get("original_id") or ""),
            str(contains.get("original_effective_date") or ""),
            "originalId",
        )
        terminal = _compiled_terminal_original_spec_locator(host)
        candidates = [literal]
        if original[0]:
            candidates.append(original)
        if terminal is not None:
            candidates.append((*terminal, "terminal-original-SPEC"))
        selected = next(
            (
                (*resolved, resolution)
                for concept_id, effective, resolution in candidates
                if concept_id
                for resolved in [_select_concept(catalog, concept_id, effective)]
                if resolved is not None
            ),
            None,
        )
        if selected is None:
            continue
        source_nodes, source, source_node, resolution = selected
        prefix = source + "."
        host_added = 0
        for old_path, old in source_nodes.items():
            if not old_path.startswith(prefix):
                continue
            suffix = old_path[len(prefix):]
            new_path = host_path + "." + suffix
            if new_path in base or new_path in additions:
                continue
            copied = dict(old)
            copied["path"] = new_path
            parent = old.get("parent")
            copied["parent"] = host_path if parent == source else host_path + "." + str(parent)[len(prefix):]
            copied["merged_from"] = old.get("concept")
            additions[new_path] = copied
            host_added += 1
        if host_added:
            host["contains_resolved_to"] = source_node.get("concept")
            host["contains_resolution"] = resolution
    base.update(additions)
    return len(additions)


def _apply_terminal_original_semantics(
    base: dict[str, dict[str, Any]], extra_sets: Iterable[dict[str, dict[str, Any]]]
) -> int:
    """Apply semantic properties from the one formal terminal original.

    This mirrors ART-DECOR ``getFullConcept``: the transaction/use concept
    retains identity, short name, and usage cardinality, while the terminal
    original supplies name, description, datatype/value domain, and semantic
    associations. ART-DECOR relationships (SPEC, ADAPT, EQUIV, COPY, VERSION,
    and others) never participate.
    """
    extras = list(extra_sets)
    catalog = _concept_catalog([base, *extras])

    scalar_keys = (
        "name", "description", "type", "unit", "precision", "min_value",
        "max_value", "min_length", "max_length",
    )
    list_keys = (
        "value_sets", "value_set_refs", "codes", "options", "units",
        "terminology_associations",
    )
    changed = 0
    done: set[tuple[str, str]] = set()

    def terminal_original(
        node: dict[str, Any], visiting: set[tuple[str, str]],
    ) -> dict[str, Any] | None:
        identity = (
            str(node.get("concept") or ""),
            str(node.get("effective_date") or ""),
        )
        if identity in visiting:
            return None
        reference = node.get("inherit") or node.get("contains")
        if not isinstance(reference, Mapping):
            return None
        branch = set(visiting)
        branch.add(identity)
        ref = str(reference.get("ref") or "")
        effective = str(
            reference.get("effective_date")
            or reference.get("flexibility")
            or ""
        )
        selected = _select_concept(catalog, ref, effective) if ref else None
        if selected is not None:
            direct = selected[2]
            return terminal_original(direct, branch) or direct
        original_id = str(reference.get("original_id") or "")
        original_effective = str(
            reference.get("original_effective_date") or ""
        )
        selected = (
            _select_concept(catalog, original_id, original_effective)
            if original_id else None
        )
        return selected[2] if selected is not None else None

    def enrich(node: dict[str, Any]) -> bool:
        nonlocal changed
        identity = (
            str(node.get("concept") or ""),
            str(node.get("effective_date") or ""),
        )
        if identity in done:
            return False
        source = terminal_original(node, set())
        copied_any = False
        if source is not None and source is not node:
            copied = False
            for key in scalar_keys:
                if (
                    source.get(key) not in (None, "")
                    and node.get(key) != source.get(key)
                ):
                    node[key] = source.get(key)
                    copied = True
            for key in list_keys:
                if node.get(key) != source.get(key):
                    node[key] = [
                        dict(item) if isinstance(item, Mapping) else item
                        for item in source.get(key, [])
                    ]
                    copied = True
            if node.get("option_details") != source.get("option_details"):
                node["option_details"] = {
                    str(key): dict(value) if isinstance(value, Mapping) else value
                    for key, value in source.get("option_details", {}).items()
                }
                copied = True
            node["original_concept"] = source.get("concept")
            copied_any = copied
        done.add(identity)
        if copied_any:
            changed += 1
        return copied_any

    for rows in catalog.values():
        for _, _, node in rows:
            enrich(node)
    return changed


def _apply_owner_dataset_composition_rules(
    selected_nodes: dict[str, dict[str, Any]],
    referenced_node_sets: Iterable[dict[str, dict[str, Any]]],
) -> dict[str, int]:
    """Apply the owner mechanisms in their explicit compilation order.

    1. Resolve the terminal original through formal ``inherit``/``contains``
       only and copy its semantic properties.
    2. Dereference the current stored descendants named by ``contains`` until
       the selected model is closed.
    3. Leave every ObjectRelationships record (ADAPT, SPEC, EQUIV, COPY,
       VERSION, and the other enum values) as an unchecked reader hint.

    Referenced node sets are parsed before this function, so their own formal
    origins are resolved in step 1 before any descendants are copied in step 2.
    """
    referenced = list(referenced_node_sets)
    enriched = _apply_terminal_original_semantics(selected_nodes, referenced)
    contained = 0
    rounds = 0
    while True:
        added = _dereference_contains_descendants(selected_nodes, referenced)
        if not added:
            break
        contained += added
        rounds += 1
    return {
        "terminal_original_concepts": enriched,
        "contains_descendants": contained,
        "contains_rounds": rounds,
    }


def _repeat_chain_for(path: str, nodes: Mapping[str, Mapping[str, Any]]) -> list[str]:
    chain: list[str] = []
    current = nodes[path].get("parent")
    while current:
        node = nodes[str(current)]
        if node.get("repeating"):
            chain.append(str(current))
        current = node.get("parent")
    chain.reverse()
    return chain

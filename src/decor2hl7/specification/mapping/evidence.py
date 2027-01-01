"""Owner XML evidence and provenance paths."""

from __future__ import annotations
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from pathlib import Path
from typing import Any, Iterable, Mapping
from ..retrieval.xml import child_text, local, parse_file


FORMAL_ORIGIN_EDGES = {"inherit", "contains", "originalId"}


FORMAL_ORIGIN_REVERSE_EDGES = {
    "inherit^-1", "contains^-1", "originalId^-1",
}


RELATIONSHIP_EDGE_PREFIX = "relationship:"


def _all_xml(xml_paths: Iterable[Path]) -> Iterable[ET.Element]:
    for path in sorted(set(xml_paths)):
        try:
            root, _ = parse_file(path)
        except ET.ParseError:
            continue
        yield root


def _graph_and_associations(
    xml_paths: Iterable[Path],
) -> tuple[
    dict[str, set[tuple[str, str]]],
    list[dict[str, Any]],
    dict[str, str],
]:
    graph: dict[str, set[tuple[str, str]]] = defaultdict(set)
    associations: list[dict[str, Any]] = []
    names: dict[str, str] = {}
    for root in _all_xml(xml_paths):
        parents = {child: parent for parent in root.iter() for child in parent}
        element_code_systems: dict[tuple[str, str, str], set[str]] = defaultdict(set)
        for element in root.iter():
            if local(element.tag) != "element" or not element.get("id"):
                continue
            owner = parents.get(element)
            while owner is not None and (
                local(owner.tag) != "template" or not owner.get("id")
            ):
                owner = parents.get(owner)
            if owner is None:
                continue
            key = (
                str(owner.get("id") or ""),
                str(owner.get("effectiveDate") or ""),
                str(element.get("id") or ""),
            )
            element_code_systems[key].update(
                str(child.get("codeSystem") or "")
                for child in list(element)
                if local(child.tag) == "vocabulary" and child.get("codeSystem")
            )

        def add_association(
            concept: str, template_id: str, effective: str,
            element_id: str, kind: str,
        ) -> None:
            systems = set(element_code_systems.get(
                (template_id, effective, element_id), set()
            ))
            if not systems:
                for (tid, _, eid), values in element_code_systems.items():
                    if tid == template_id and eid == element_id:
                        systems.update(values)
            row = {
                "concept": concept,
                "template_id": template_id,
                "effective_date": effective,
                "element_id": element_id,
                "kind": kind,
                "code_systems": sorted(systems),
            }
            if row not in associations:
                associations.append(row)

        for node in root.iter():
            if local(node.tag) == "concept" and node.get("id"):
                source = node.get("id") or ""
                name = child_text(node, "name")
                if name:
                    names.setdefault(source, name)
                for child in list(node):
                    kind = local(child.tag)
                    if kind == "inherit" and child.get("ref"):
                        graph[source].add(("inherit", child.get("ref") or ""))
                        if child.get("originalId"):
                            graph[source].add(("originalId", child.get("originalId") or ""))
                    elif kind == "relationship" and child.get("ref"):
                        graph[source].add((
                            RELATIONSHIP_EDGE_PREFIX
                            + (child.get("type") or "unspecified"),
                            child.get("ref") or "",
                        ))
                    elif kind == "contains" and child.get("ref"):
                        graph[source].add(("contains", child.get("ref") or ""))
                        if child.get("originalId"):
                            graph[source].add((
                                "originalId", child.get("originalId") or "",
                            ))
            elif local(node.tag) == "templateAssociation" and node.get("templateId"):
                template_id = node.get("templateId") or ""
                effective = node.get("effectiveDate") or ""
                for child in list(node):
                    if local(child.tag) == "concept" and child.get("ref") and child.get("elementId"):
                        add_association(
                            child.get("ref") or "", template_id, effective,
                            child.get("elementId") or "", "templateAssociation",
                        )
            elif local(node.tag) == "origconcept" and node.get("ref") and node.get("elementId"):
                add_association(
                    node.get("ref") or "",
                    node.get("templateId") or "",
                    node.get("templateEffectiveDate") or "",
                    node.get("elementId") or "",
                    "staticAssociation",
                )
    reverse: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for source, edges in graph.items():
        for kind, target in edges:
            if kind in FORMAL_ORIGIN_EDGES:
                reverse[target].add((kind + "^-1", source))
    for source, edges in reverse.items():
        graph[source].update(edges)
    return graph, associations, names


def _formal_origin_label_index(
    xml_paths: Iterable[Path],
) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Build an undirected formal-origin label graph for contextual matching.

    This graph is intentionally separate from the directed formal-origin graph
    used to prove template associations.  Only ``inherit``, ``contains`` and
    their compiled ``originalId`` locators may contribute labels.  Generic
    relationships are review hints and cannot indirectly create an executable
    mapping through a lexical descendant rule.
    """
    labels: dict[str, set[str]] = defaultdict(set)
    neighbours: dict[str, set[str]] = defaultdict(set)
    for root in _all_xml(xml_paths):
        for node in root.iter():
            if local(node.tag) != "concept" or not node.get("id"):
                continue
            concept_id = node.get("id") or ""
            for child in list(node):
                kind = local(child.tag)
                if kind in {"name", "synonym", "desc"}:
                    value = " ".join("".join(child.itertext()).split())
                    if value:
                        labels[concept_id].add(value)
                reference = ""
                if kind == "inherit":
                    reference = child.get("ref") or ""
                    original = child.get("originalId") or ""
                    if original:
                        neighbours[concept_id].add(original)
                        neighbours[original].add(concept_id)
                elif kind == "contains":
                    reference = child.get("ref") or ""
                if reference:
                    neighbours[concept_id].add(reference)
                    neighbours[reference].add(concept_id)
    return labels, neighbours


def _implementation_paths(
    xml_paths: Iterable[Path],
) -> dict[str, list[dict[str, str]]]:
    """Collect explicit dataset ``implementation/@xpath`` declarations.

    These are rare but stronger than heuristic bridges: the dataset itself
    names the CDA path and usually supplies the owning ``templateLocation``.
    """
    result: dict[str, list[dict[str, str]]] = defaultdict(list)
    for root in _all_xml(xml_paths):
        for concept in root.iter():
            if local(concept.tag) != "concept" or not concept.get("id"):
                continue
            concept_id = concept.get("id") or ""
            for implementation in list(concept):
                if local(implementation.tag) != "implementation" or not implementation.get("xpath"):
                    continue
                template_id = ""
                effective = ""
                template_xpath = ""
                for child in list(implementation):
                    if local(child.tag) != "templateLocation":
                        continue
                    template_id = child.get("id") or ""
                    effective = child.get("effectiveDate") or ""
                    template_xpath = child.get("xpath") or ""
                    break
                row = {
                    "xpath": implementation.get("xpath") or "",
                    "hl7_type": implementation.get("hl7Type") or "",
                    "template_id": template_id,
                    "effective_date": effective,
                    "template_xpath": template_xpath,
                }
                if row not in result[concept_id]:
                    result[concept_id].append(row)
    return result


def _concept_evidence_paths(
    start: str, graph: Mapping[str, set[tuple[str, str]]], depth: int = 8
) -> list[tuple[str, list[tuple[str, str]]]]:
    result: list[tuple[str, list[tuple[str, str]]]] = [(start, [])]
    queue: deque[tuple[str, list[tuple[str, str]]]] = deque([(start, [])])
    best_depth = {start: 0}
    while queue:
        concept, path = queue.popleft()
        if len(path) >= depth:
            continue
        for edge in sorted(graph.get(concept, set())):
            kind, target = edge
            next_depth = len(path) + 1
            if best_depth.get(target, 999) < next_depth:
                continue
            best_depth[target] = next_depth
            next_path = path + [edge]
            result.append((target, next_path))
            queue.append((target, next_path))
    return result


def _edge_confidence(path: list[tuple[str, str]], version_shift: bool = False) -> str:
    kinds = [edge for edge, _ in path]
    if any(
        edge.startswith(RELATIONSHIP_EDGE_PREFIX)
        or edge not in FORMAL_ORIGIN_EDGES | FORMAL_ORIGIN_REVERSE_EDGES
        for edge in kinds
    ):
        return "WEAK"
    if version_shift or any(
        edge in FORMAL_ORIGIN_REVERSE_EDGES for edge in kinds
    ):
        return "MEDIUM"
    return "STRONG"


def _formal_origin_labels(
    concept_id: str,
    labels: Mapping[str, set[str]],
    neighbours: Mapping[str, set[str]],
    maximum_depth: int = 2,
) -> list[tuple[str, int, str]]:
    rows: list[tuple[str, int, str]] = []
    queue: deque[tuple[str, int]] = deque([(concept_id, 0)])
    seen = {concept_id}
    while queue:
        current, depth = queue.popleft()
        rows.extend((current, depth, label) for label in sorted(labels.get(current, set())))
        if depth >= maximum_depth:
            continue
        for related in sorted(neighbours.get(current, set())):
            if related not in seen:
                seen.add(related)
                queue.append((related, depth + 1))
    return rows

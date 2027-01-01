"""Artifact payload classification, exact identities and dependency inventory."""

from __future__ import annotations
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Iterable, Mapping
from .client import DEFAULT_API_BASE
from .xml import local, parse_text


def _safe(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", text).strip("_") or "resource"


def _identity(
    want: Mapping[str, object],
    *,
    project: str = "",
    effective_date: str = "",
    api_base: str = "",
) -> dict[str, str]:
    """Return the complete retrieval identity recorded with cached artifacts."""
    return {
        "type": str(want.get("kind") or ""),
        "id": str(want.get("id") or ""),
        "effective_date": effective_date
        or str(want.get("effective_date") or "dynamic"),
        "project": project or str(want.get("project") or ""),
        "api_base": api_base
        or str(want.get("api_base") or DEFAULT_API_BASE),
        **({"context_id": str(want["dataset"])} if want.get("dataset") else {}),
        **(
            {"context_effective_date": str(want["dataset_effective_date"])}
            if want.get("dataset_effective_date") else {}
        ),
    }


def _key(want: Mapping[str, object]) -> str:
    effective = str(want.get("effective_date") or "")
    suffix = f"@{effective}" if effective else ""
    key = f"{want['kind']}:{want['id']}{suffix}"
    dataset = str(want.get("dataset") or "")
    if dataset:
        dataset_date = str(want.get("dataset_effective_date") or "")
        key += f"|context={dataset}{('@' + dataset_date) if dataset_date else ''}"
    return key


def _filename(want: Mapping[str, object], form: str = "analysis") -> str:
    stamp = _safe(str(want.get("effective_date") or ""))
    name = _safe(str(want["id"]))
    if stamp:
        name += f"_{stamp}"
    directory = {
        "dataset": "datasets",
        "template": "templates",
        "valueset": "valuesets",
        "codesystem": "codesystems",
        "concept": "concepts",
    }[str(want["kind"])]
    suffix = "" if form == "analysis" else f".{form}"
    return f"{directory}/{name}{suffix}.xml"


def classify_payload(payload: bytes) -> tuple[str, str]:
    """Return ``ok``, ``empty`` or ``unparseable`` for a service response."""
    if not payload.strip():
        return "empty", "zero bytes"
    try:
        root, _ = parse_text(payload.decode("utf-8", "replace"))
    except (ET.ParseError, ValueError) as error:
        return "unparseable", str(error)
    if len(list(root)) == 0 and not (root.text or "").strip():
        return "empty", f"<{local(root.tag)}/> with no content"
    return "ok", ""


def _parse(path: Path) -> ET.Element | None:
    try:
        return parse_text(path.read_text(encoding="utf-8", errors="replace"))[0]
    except (ET.ParseError, OSError):
        return None


def _valueset_complete(
    node: ET.Element, document: ET.Element | None = None,
) -> bool:
    resources = document if document is not None else node
    members = any(
        local(child.tag) in {"concept", "exception"}
        and child.get("code")
        and child.get("codeSystem")
        for child in node.iter()
    )
    if not members:
        return False
    local_value_sets = {
        child.get("id") for child in resources.iter()
        if local(child.tag) == "valueSet" and child.get("id")
    }
    local_code_systems = {
        child.get("id") for child in resources.iter()
        if local(child.tag) == "codeSystem" and child.get("id")
    }
    for child in node.iter():
        if local(child.tag) != "include":
            continue
        if child.get("ref") and child.get("ref") not in local_value_sets:
            return False
        if (
            child.get("codeSystem")
            and child.get("codeSystem") not in local_code_systems
        ):
            return False
    return True


def _valueset_needs_expansion(payload: bytes) -> bool:
    try:
        root, _ = parse_text(payload.decode("utf-8", "replace"))
    except (ET.ParseError, ValueError):
        return False
    value_sets = [
        node for node in root.iter() if local(node.tag) == "valueSet"
    ]
    if not value_sets and local(root.tag) == "valueSet":
        value_sets = [root]
    return (
        any(local(node.tag) == "include" for node in root.iter())
        or not value_sets
        or any(not _valueset_complete(node, root) for node in value_sets)
    )


def _inventory(root: ET.Element | None) -> set[tuple[str, str, str]]:
    """Resources already embedded in an XML document (kind, id, effectiveDate)."""
    result: set[tuple[str, str, str]] = set()
    if root is None:
        return result
    tags = {
        "dataset": "dataset",
        "concept": "concept",
        "template": "template",
        "valueSet": "valueset",
        "codeSystem": "codesystem",
    }
    for node in root.iter():
        kind = tags.get(local(node.tag))
        ident = node.get("id")
        if not kind or not ident:
            continue
        if kind == "template" and not (node.get("name") or node.get("displayName") or node.get("effectiveDate")):
            continue
        if kind == "valueset" and not _valueset_complete(node, root):
            continue
        result.add((kind, ident, node.get("effectiveDate") or ""))
    return result


def _satisfied(
    want: Mapping[str, object], have: set[tuple[str, str, str]],
) -> bool:
    kind = str(want["kind"])
    ident = str(want["id"])
    effective = str(want.get("effective_date") or "")
    if effective:
        return (kind, ident, effective) in have
    # A frozen embedded revision cannot prove a dynamic/latest request. The
    # direct artifact response is needed to freeze the revision selected by
    # ART-DECOR; otherwise an arbitrary older embedded definition wins merely
    # because it appeared first in the containing analysis document.
    return (kind, ident, "") in have


def _matching_embedded(
    roots: Iterable[ET.Element | None],
    want: Mapping[str, object],
    *,
    not_after: str = "",
) -> list[ET.Element]:
    """Return the embedded resource revision that satisfies *want*.

    ``not_after`` is used for the live main-project snapshot: a live
    project may contain draft template revisions newer than the selected
    release, and those must never become part of a released build merely
    because they are locally available.  For a dynamic reference the newest
    eligible revision is returned.
    """
    tag_for = {
        "dataset": "dataset",
        "concept": "concept",
        "template": "template",
        "valueset": "valueSet",
        "codesystem": "codeSystem",
    }
    wanted_tag = tag_for.get(str(want.get("kind") or ""))
    if not wanted_tag:
        return []
    rows: list[ET.Element] = []
    effective = want.get("effective_date") or ""
    for root in roots:
        if root is None:
            continue
        for node in root.iter():
            if local(node.tag) != wanted_tag or node.get("id") != want.get("id"):
                continue
            node_effective = node.get("effectiveDate") or ""
            if effective and node_effective != effective:
                continue
            if not_after and node_effective and node_effective > not_after:
                continue
            if wanted_tag == "template" and not (node.get("name") or node.get("displayName") or node_effective):
                continue
            rows.append(node)
    if effective or len(rows) <= 1:
        return rows
    rows.sort(key=lambda node: node.get("effectiveDate") or "")
    return rows[-1:]


ARTIFACT_TAG_FOR_KIND = {
    "dataset": "dataset",
    "concept": "concept",
    "template": "template",
    "valueset": "valueSet",
    "codesystem": "codeSystem",
}


def _artifact_identity_nodes(
    root: ET.Element, want: Mapping[str, object]
) -> list[ET.Element]:
    """Return the nodes in a payload that declare the requested identity.

    A defining artifact carries its identity on `id`.  A code system that a
    project references rather than defines — an external terminology such as
    SNOMED CT or LOINC, but also a locally referenced table — is published as a
    reference declaration that carries the same identity on `ref` instead, in
    both the source and the analysis form.  Such a node identifies the artifact
    even though it enumerates no concepts, so a cached reference declaration is
    a genuine cache hit for its own identity.
    """
    wanted_tag = ARTIFACT_TAG_FOR_KIND.get(str(want.get("kind") or ""))
    wanted_id = str(want.get("id") or "")
    if not wanted_tag or not wanted_id:
        return []
    return [
        node for node in root.iter()
        if local(node.tag) == wanted_tag
        and wanted_id in {node.get("id"), node.get("ref")}
    ]


def _resolved_effective_date(payload: bytes, want: Mapping[str, object]) -> str:
    try:
        root, _ = parse_text(payload.decode("utf-8", "replace"))
    except (ET.ParseError, ValueError):
        return ""
    rows = [
        node.get("effectiveDate") or ""
        for node in _artifact_identity_nodes(root, want)
        if node.get("effectiveDate")
    ]
    if not rows and root.get("effectiveDate"):
        rows.append(root.get("effectiveDate") or "")
    return max(rows) if rows else ""


def _payload_matches_request(payload: bytes, want: Mapping[str, str]) -> bool:
    """Return whether cached XML contains the exact requested artifact.

    Deterministic filenames make an orphan cache discoverable after the
    manifest is deleted, but the filename alone is not evidence that the
    contents have the requested kind, identifier and (for static requests)
    revision.  A reference declaration proves kind and identifier; it can only
    satisfy a static request when it also carries the requested revision.
    """
    try:
        root, _ = parse_text(payload.decode("utf-8", "replace"))
    except (ET.ParseError, ValueError):
        return False
    wanted_date = want.get("effective_date") or ""
    return any(
        not wanted_date or node.get("effectiveDate") == wanted_date
        for node in _artifact_identity_nodes(root, want)
    )

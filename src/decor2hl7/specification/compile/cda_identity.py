"""CDA particle and exact ART-DECOR owner identities."""

from __future__ import annotations
import json
from typing import Any, Iterable, Mapping
import re
import unicodedata
import xml.etree.ElementTree as ET
from ...lib.xmlnames import KNOWN_PREFIXES


TemplateKey = tuple[str, str]


def _xml_true(value: str | None) -> bool:
    return str(value or "").strip().lower() in {"true", "1"}


def _key(template: ET.Element) -> TemplateKey:
    return template.get("id") or "", template.get("effectiveDate") or ""


def _ascii_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    value = re.sub(r"[^A-Za-z0-9_.-]+", "_", value).strip("_")
    return value or "Target"


def _segment(value: str) -> str:
    value = value.replace("hl7:", "").replace("cda:", "")
    return _ascii_name(value.lstrip("@"))


def _xml_key(value: str) -> str:
    """Namespace-prefix-insensitive ART-DECOR design name."""
    if value.startswith("@"):
        return "@" + value[1:].split(":", 1)[-1]
    head, sep, tail = value.partition("[")
    return head.split(":", 1)[-1] + (sep + tail if sep else "")


def _particle_key(value: str) -> str:
    """Return the CDA/XSD particle name behind an ART-DECOR selector.

    ART-DECOR may repeat one XML particle with predicates that select different
    semantic branches.  Those predicates remain part of the compiled template
    identity, but they do not change the particle's CDA/RIM datatype.
    """
    return _xml_key(value).partition("[")[0]


def _template_namespaces(template: ET.Element) -> dict[str, str]:
    raw = template.get("_decor2hl7_namespaces") or "{}"
    try:
        value = json.loads(raw)
    except json.JSONDecodeError:
        value = {}
    return {
        str(prefix): str(uri)
        for prefix, uri in value.items()
        if isinstance(prefix, str) and isinstance(uri, str)
    } if isinstance(value, Mapping) else {}


def _namespace_identity(
    design_name: str, template: ET.Element,
) -> tuple[str | None, str | None]:
    lexical = design_name.lstrip("@").split("[", 1)[0]
    prefix, separator, _ = lexical.partition(":")
    if not separator:
        return None, None
    uri = _template_namespaces(template).get(prefix) or KNOWN_PREFIXES.get(prefix)
    if not uri:
        raise ValueError(
            f"ART-DECOR design name {design_name!r} uses undeclared namespace "
            f"prefix {prefix!r} in template {template.get('id') or '<unknown>'}"
        )
    return prefix, uri


def _int(value: str | None) -> int | None:
    return int(value) if value and value.isdigit() else None


def _maximum(value: str | None) -> int | None | str:
    if value == "*":
        return "*"
    return _int(value)


def _source_key(source: Mapping[str, Any]) -> str:
    template = str(source.get("template_id") or "")
    effective = str(source.get("template_effective_date") or "")
    element_id = source.get("element_id")
    if element_id:
        # ART-DECOR element ids are not necessarily unique inside a template.
        # Expanded includes in particular can reuse the same id for distinct
        # sibling constraints.  The path is therefore part of physical source
        # identity; the id-only form remains available as a deliberately
        # tolerant semantic lookup below.
        return (
            f"{template}@{effective}|ID:{element_id}"
            f"|PATH:{source.get('path') or ''}"
        )
    return f"{template}@{effective}|PATH:{source.get('path') or ''}"


def _revisionless_source_key(source: Mapping[str, Any]) -> str:
    template = str(source.get("template_id") or "")
    element_id = source.get("element_id")
    if element_id:
        return f"{template}|ID:{element_id}|PATH:{source.get('path') or ''}"
    return f"{template}|PATH:{source.get('path') or ''}"


def _tolerant_source_key(source: Mapping[str, Any]) -> str:
    element_id = source.get("element_id")
    if not element_id:
        return ""
    return f"{source.get('template_id') or ''}|ID:{element_id}"


def _unique_sources(sources: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for source in sources:
        key = (
            str(source.get("template_id") or ""),
            str(source.get("template_effective_date") or ""),
            str(source.get("element_id") or ""),
            str(source.get("path") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        out.append(dict(source))
    return out


def _transparent_element_children(
    nodes: Iterable[dict[str, Any]],
) -> Iterable[dict[str, Any]]:
    """Yield XML children through non-XML template expansion wrappers.

    ``include`` and ``contains`` retain transparent nodes in the compiled tree
    so their template identity and occurrence metadata remain reviewable.  They
    do not create an XML level, however, so a CDA/RIM particle supplied by a
    referenced template is already a child of the surrounding XML element.
    """
    for node in nodes:
        if node.get("kind") == "element":
            yield node
        elif node.get("kind") in {"include", "template", "choice"}:
            yield from _transparent_element_children(
                list(node.get("children", []))
            )

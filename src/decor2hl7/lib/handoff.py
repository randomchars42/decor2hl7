"""Canonical handoff shapes, checked independently of workflow implementations.

These contracts describe declared data, not a second compilation or execution
engine. Indexes are derived from the hierarchy; legacy layouts are not readers.
"""
from __future__ import annotations

from typing import Any, Mapping
from pathlib import Path
from .io import load_json


INPUT_DEFINITION = "input-definition.json"
TEMPLATE = "template.json"
SITE = "site.json"
PORTABLE_FILES = (INPUT_DEFINITION, TEMPLATE)
SITE_REQUIREMENT_CHANNELS = frozenset({"values", "fallback_if_active"})
CONNECTIONS = "connections.json"
FIELD_MODES = frozenset({"assign", "presence", "fallback", "fallback_if_active", "if_active"})
STRUCTURE_TYPES = frozenset({"coalesce", "concatenate", "compose_coded", "repeat_by_discriminator"})


def object_at(value: Any, where: str) -> Mapping[str, Any]:
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise ValueError(f"{where}: expected object")
    return value


def shape(value: Any, where: str, required: str, optional: str = "") -> Mapping[str, Any]:
    row = object_at(value, where)
    needed, permitted = set(required.split()), set((required + " " + optional).split())
    if needed - row.keys() or row.keys() - permitted:
        raise ValueError(f"{where}: missing {sorted(needed - row.keys())}, unknown {sorted(row.keys() - permitted)}")
    return row


def array(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError(f"{where}: expected array")
    return value


def occurs(value: Any, where: str) -> tuple[int, int | None]:
    bounds = array(value, where)
    if len(bounds) != 2:
        raise ValueError(f"{where}: expected [minimum, maximum]")
    low, high = bounds
    if type(low) is not int or low < 0 or (high is not None and (type(high) is not int or high < low)):
        raise ValueError(f"{where}: invalid cardinality")
    return low, high


def reference(value: Any, choices: Mapping[str, Any] | set[str], where: str) -> None:
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{where}: unknown reference {value!r}")


def dataset_index(definition: Mapping[str, Any]) -> tuple[dict[str, Mapping[str, Any]], dict[str, tuple[str, ...]]]:
    """Index leaves/groups and derive repeat ancestry from one dataset hierarchy."""
    nodes: dict[str, Mapping[str, Any]] = {}
    repeats: dict[str, tuple[str, ...]] = {}
    domains = object_at(definition["domains"], "domains")

    def visit(children: Any, prefix: str, chain: tuple[str, ...]) -> None:
        for name, node in object_at(children, prefix or "dataset").items():
            if not name or "." in name:
                raise ValueError(f"invalid dataset segment {name!r}")
            path = f"{prefix}.{name}" if prefix else name
            row = object_at(node, path)
            if "children" in row:
                shape(row, path, "occurs children", "label required_value")
            else:
                shape(row, path, "occurs type", "label domain precision unit units min_value required_value")
                if "domain" in row:
                    reference(row["domain"], domains, path)
                if not isinstance(row["type"], str) or not row["type"]:
                    raise ValueError(f"{path}: missing datatype")
            _, maximum = occurs(row["occurs"], path)
            nodes[path] = row
            next_chain = (*chain, path) if "children" in row and (maximum is None or maximum > 1) else chain
            repeats[path] = next_chain
            if "children" in row:
                visit(row["children"], path, next_chain)

    visit(definition["dataset"], "", ())
    return nodes, repeats


def check_input_definition(value: Any) -> None:
    definition = shape(value, INPUT_DEFINITION, "specification dataset domains site_values identifier_roots")
    spec = shape(definition["specification"], "specification", "release transaction dataset_id")
    for key, fields in (("release", "key date"), ("transaction", "key id effective_date")):
        row = shape(spec[key], key, fields)
        if not all(isinstance(item, str) and item for item in row.values()):
            raise ValueError(f"{key}: incomplete identity")
    for key in ("release", "transaction"):
        if spec[key]["key"] in (".", "..") or any(char in spec[key]["key"] for char in ("/", "\\", ":")):
            raise ValueError(f"{key}: invalid identity key")
    dataset_index(definition)
    roots = array(definition["identifier_roots"], "identifier roots")
    if any(not isinstance(root, str) or not root for root in roots) or len(set(roots)) != len(roots):
        raise ValueError("invalid identifier roots")
    for name, domain in object_at(definition["domains"], "domains").items():
        object_at(domain, name)
    for name, slot in object_at(definition["site_values"], "site_values").items():
        row = object_at(slot, name)
        if row.get("channel") not in SITE_REQUIREMENT_CHANNELS:
            raise ValueError(f"{name}: invalid site value channel")
        for binding in array(row.get("required_binding_constraints", []), name):
            reference(binding, definition["domains"], name)


def portable_directory(root: Path, override: str | Path | None = None) -> Path:
    return Path(override).expanduser().resolve() if override is not None else root / "portable"


def read_input_definition(directory: Path) -> dict[str, Any]:
    value = load_json(directory / INPUT_DEFINITION)
    check_input_definition(value)
    return value


def input_index(definition: Mapping[str, Any]) -> dict[str, Any]:
    """Derive the flat input index used by existing normalization/occurrence code.

    This is in-memory navigation only; no compiled model is exchanged or read.
    The admitted logical labels have already been filtered by Stage 1.
    """
    nodes, repeats = dataset_index(definition)
    fields: dict[str, Any] = {}
    groups: dict[str, Any] = {}
    for path, node in nodes.items():
        low, high = node["occurs"]
        row: dict[str, Any] = {"min": low, "max": high, "parent": path.rpartition(".")[0] or None,
                               "repeat_chain": list(repeats[path]), "required": node.get("required_value", bool(low))}
        if "label" in node:
            row["name"] = node["label"]
        if "children" in node:
            row["repeating"] = bool(repeats[path] and repeats[path][-1] == path)
            groups[path] = row
            continue
        row.update({name: node[name] for name in ("type", "precision", "unit", "units", "min_value") if name in node})
        if "domain" in node:
            domain = definition["domains"][node["domain"]]
            accepted = domain.get("accepted", {})
            row["accepted_values"] = accepted
            row["logical_domain"] = {"options": {**accepted, **{label: {} for label in domain.get("logical_only", [])}}}
            # Completeness was applied when compiling logical_only. No second
            # owner-evidence filter is needed in this derived input index.
            row["formal_terminology"] = {key: value for key, value in domain.get("formal", {}).items() if key == "status"}
            row["coded_domain"] = domain.get("coded", {})
        fields[path] = row
    return {"groups": groups, "fields": fields}

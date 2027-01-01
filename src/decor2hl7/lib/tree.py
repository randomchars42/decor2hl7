"""Shared navigation helpers for the compiled CDA document tree."""

from __future__ import annotations

from typing import Any, Mapping


Location = tuple[int, ...]


def element_location(location: Location) -> Location:
    return location[:-1] if location[-1] >= 100000 else location


def local_name(value: str) -> str:
    return value.rsplit("}", 1)[-1].split(":", 1)[-1].split("[", 1)[0]


def has_required_content(node: Mapping[str, Any]) -> bool:
    if str(node.get("conformance") or "").upper() == "NP":
        return False
    if bool(node.get("mandatory")) or int(node.get("min") or 0) >= 1:
        return True
    return False

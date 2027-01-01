"""Normalize explicitly mapped source values and apply user-provided transforms."""
from __future__ import annotations

from typing import Any, Mapping

from ..i18n import message as _msg
from ..lib.domain import accepted_values
from ..lib.input_values import (
    normalize_value, _canonical_code, _parse_number, _parse_quantity,
)
from ..lib.transforms import OMIT, apply_transform, validate_transform


def _normalize_transformed(
    value: Any,
    field: Mapping[str, Any],
    translations: Mapping[str, Any],
    site: Mapping[str, Any],
) -> Any:
    if value is OMIT or value is None:
        return None
    kind = str(field.get("type") or "text")
    if kind == "quantity":
        return _parse_quantity(value, field, site)
    if isinstance(value, Mapping):
        if value.get("nullFlavor") or value.get("null_flavor"):
            raise ValueError(
                "input transforms cannot create a target-specific nullFlavor"
            )
        if kind != "code":
            raise ValueError(_msg('ui.input_transform_object', kind=kind))
        allowed = {"raw", "canonical", "code", "codeSystem", "displayName"}
        if set(value) - allowed:
            raise ValueError(_msg('ui.input_transform_unknown_keys'))
        if not all(isinstance(item, str) for item in value.values()):
            raise ValueError(_msg('ui.input_transform_string_values'))
        code = value.get("code")
        system = value.get("codeSystem")
        domain = accepted_values(field)
        formal = field.get("formal_terminology", {})
        status = str(formal.get("status") or "") if isinstance(formal, Mapping) else ""
        if not status:
            status = str(field.get("coded_domain", {}).get("status") or "")
        closed = bool(domain) or status in {"bound", "logical", "enumerated", "unresolved", "referenced"}
        if closed:
            matches = [
                (key, item) for key, item in domain.items()
                if item.get("code") == code and item.get("code_system") == system
                and code and system
            ]
            if len(matches) != 1:
                raise ValueError(_msg('ui.input_transform_domain'))
            normalized = _canonical_code(str(matches[0][0]), field, {}, site)
            if isinstance(normalized, dict) and value.get("raw") is not None:
                normalized["raw"] = value["raw"]
            return normalized
        if not isinstance(code, str) or not code or not isinstance(system, str) or not system:
            raise ValueError(_msg('ui.input_transform_code_identity'))
        return dict(value)
    if kind == "boolean" and isinstance(value, bool):
        return value
    if kind == "integer" and isinstance(value, int) and not isinstance(value, bool):
        return value
    if kind in {"decimal", "duration"} and isinstance(value, (int, float)) and not isinstance(value, bool):
        return _parse_number(str(value), site)
    return normalize_value(value, field, translations, site)


def normalize_input_value(
    raw: Any,
    field: Mapping[str, Any],
    translations: Mapping[str, Any],
    site: Mapping[str, Any],
    locator: Mapping[str, Any] | None = None,
) -> Any:
    """Parse a source value, optionally transform it, then validate its model shape."""
    locator = locator or {}
    parse_as = str(locator.get("parse_as") or "")
    transform = locator.get("transform")
    if not parse_as and not transform:
        return normalize_value(raw, field, translations, site)
    source_field = dict(field)
    if parse_as:
        source_field["type"] = parse_as
    parsed = normalize_value(raw, source_field, {}, site)
    if parsed is None:
        return None
    for reason in validate_transform(transform):
        raise ValueError(f"invalid input transform: {reason}")
    transformed = apply_transform(parsed, transform)
    return _normalize_transformed(transformed, field, translations, site)

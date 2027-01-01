"""Shared data-only input locator and dataset identity checks."""
from __future__ import annotations

from typing import Any, Mapping

from ..contracts import InputLocator, locator as checked_locator
from ..i18n import message as _msg

def mapping_locator(value: object) -> InputLocator | None:
    """Normalize a CSV mapping entry.

    ``SOURCE:COLUMN`` is the concise current syntax. Object locators add a
    source datatype and a declarative transform without leaking CSV-specific
    representation into the compiled transaction model.
    """
    if value is None:
        return None
    if isinstance(value, str) and ":" in value:
        source, column = value.split(":", 1)
        if source.strip() and column.strip():
            return {"source": source, "column": column}
    if isinstance(value, Mapping):
        unknown = set(value) - {"source", "column", "parse_as", "transform"}
        if unknown:
            raise ValueError(_msg('ui.locator_unknown_keys') + ", ".join(sorted(map(str, unknown))))
        for key in ("source", "column"):
            if not isinstance(value.get(key), str) or not str(value[key]).strip():
                raise ValueError(_msg('ui.locator_key_required', key=key))
        if "parse_as" in value and not isinstance(value["parse_as"], str):
            raise ValueError(_msg('ui.locator_parse_type'))
        if "transform" in value and not isinstance(value["transform"], Mapping):
            raise ValueError(_msg('ui.locator_transform_type'))
        return checked_locator(dict(value))
    raise ValueError(_msg('ui.locator_format'))


def model_mapping_errors(
    model: Mapping[str, Any], name: str, mapping: Mapping[str, Any],
) -> list[str]:
    """Check that the mapping refers to the selected dataset and its fields."""
    errors: list[str] = []
    meta = model.get("meta", {})
    identity = mapping.get("model", {})
    if not isinstance(identity, Mapping):
        errors.append(f"{name}: model identity must be an object")
    else:
        for key, expected in (
            ("dataset_id", meta.get("dataset_id")),
            ("transaction_id", meta.get("transaction_id")),
            ("effective_date", meta.get("transaction_effective_date")),
        ):
            configured = identity.get(key)
            if configured not in (None, "") and expected not in (None, "") and configured != expected:
                errors.append(f"{name}: {key} {configured!r} does not match compiled model {expected!r}")
    fields = set(model.get("fields", {}))
    mapped = set(mapping.get("fields", {}))
    errors.extend(f"{name}: missing model field {field}" for field in sorted(fields - mapped))
    errors.extend(f"{name}: unknown model field {field}" for field in sorted(mapped - fields))
    return errors

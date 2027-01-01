"""Identity and field coverage of a reviewed target mapping."""
from __future__ import annotations
from typing import Any, Mapping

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

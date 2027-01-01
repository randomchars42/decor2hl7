"""Normalized record traversal and explicit occurrence construction."""
from __future__ import annotations

from typing import Any, Mapping
from .input_values import _null
from ..occurrences import present

def field_value(record: Mapping[str, Any], path: str, field: Mapping[str, Any]) -> Any:
    """Return a normalized field value, preserving nested occurrence shape."""
    chain = list(field.get("repeat_chain") or ([] if not field.get("repeat") else [field.get("repeat")]))
    if not chain:
        return record.get("values", {}).get(path)

    def collect(instances: Mapping[str, Any], depth: int) -> list[Any]:
        repeat = str(chain[depth])
        rows = instances.get(repeat, []) if isinstance(instances, Mapping) else []
        result: list[Any] = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, Mapping):
                result.append(None)
                continue
            if depth == len(chain) - 1:
                result.append(row.get("values", {}).get(path))
            else:
                result.append(collect(row.get("instances", {}), depth + 1))
        return result

    return collect(record.get("instances", {}), 0)


def field_required_in_scope(
    path: str,
    field: Mapping[str, Any],
    scope_values: Mapping[str, Any],
    model: Mapping[str, Any],
) -> bool:
    """Apply field requiredness only inside active optional parent groups."""
    if not field.get("required"):
        return False
    groups = model.get("groups", {})
    parent = str(field.get("parent") or "")
    seen: set[str] = set()
    while parent and parent not in seen:
        seen.add(parent)
        group = groups.get(parent, {}) if isinstance(groups, Mapping) else {}
        if not isinstance(group, Mapping) or not group:
            break
        if int(group.get("min") or 0) == 0:
            prefix = parent + "."
            if not any(
                str(candidate).startswith(prefix) and value is not None
                for candidate, value in scope_values.items()
            ):
                return False
        parent = str(group.get("parent") or "")
    return True


def _complete_missing_required_values(
    values: dict[str, Any],
    instances: dict[str, list[dict[str, Any]]],
    model: Mapping[str, Any],
    null_flavor: str,
) -> None:
    """Fill missing required fields after optional-group activation is known."""
    fields = model.get("fields", {})
    if not isinstance(fields, Mapping):
        return

    def complete_scope(
        scope: dict[str, Any], selected: list[tuple[str, Mapping[str, Any]]],
    ) -> None:
        original = dict(scope)
        for path, field in selected:
            if (
                scope.get(path) is None
                and field_required_in_scope(path, field, original, model)
            ):
                scope[path] = _null(null_flavor)

    complete_scope(
        values,
        [
            (str(path), field) for path, field in fields.items()
            if isinstance(field, Mapping) and not field.get("repeat_chain")
            and not field.get("repeat")
        ],
    )

    by_chain: dict[tuple[str, ...], list[tuple[str, Mapping[str, Any]]]] = {}
    for path, field in fields.items():
        if not isinstance(field, Mapping):
            continue
        chain = tuple(str(value) for value in (
            field.get("repeat_chain")
            or ([] if not field.get("repeat") else [field.get("repeat")])
        ))
        if chain:
            by_chain.setdefault(chain, []).append((str(path), field))

    for chain, selected in by_chain.items():
        def visit(current: Mapping[str, Any], depth: int) -> None:
            rows = current.get(chain[depth], [])
            for row in rows if isinstance(rows, list) else []:
                if not isinstance(row, dict):
                    continue
                if depth + 1 == len(chain):
                    scope = row.setdefault("values", {})
                    if isinstance(scope, dict):
                        complete_scope(scope, selected)
                else:
                    nested = row.get("instances", {})
                    if isinstance(nested, Mapping):
                        visit(nested, depth + 1)
        visit(instances, 0)


def _ensure_occurrence(
    instances: dict[str, list[dict[str, Any]]],
    chain: list[str],
    keys: list[str],
    source: str,
    row_number: int,
) -> dict[str, Any]:
    if not chain:
        raise ValueError("an occurrence chain must contain at least one repeat")
    if len(keys) != len(chain):
        raise ValueError("occurrence keys must match the repeat chain")
    current = instances
    selected: dict[str, Any] = {}
    for depth, repeat in enumerate(chain):
        key = keys[depth]
        bucket = current.setdefault(str(repeat), [])
        existing = next(
            (item for item in bucket if str(item.get("key") or "") == key),
            None,
        )
        if existing is None:
            selected = {
                "key": key, "source": source, "row": row_number,
                "values": {}, "instances": {},
            }
            bucket.append(selected)
        else:
            selected = existing
        current = selected.setdefault("instances", {})
    return selected

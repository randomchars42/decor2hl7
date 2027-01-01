"""One hierarchical normalized record shared by input and specification checks."""
from __future__ import annotations

from typing import Any, Iterator, Mapping
from typing import TypeGuard, TypedDict
from ..i18n import message
from .handoff import shape, object_at, reference, occurs, array
from .json_types import _shape, _json_object, _array, _dictionary, _string


class NormalizedRecord(TypedDict):
    key: str
    data: dict[str, Any]
    problems: list[dict[str, str]]


def _record(value: object) -> TypeGuard[NormalizedRecord]:
    return _json_object(value) and set(value) == {'key', 'data', 'problems'} and _shape(value, {
        'key': lambda item: isinstance(item, str) and bool(item), 'data': _json_object,
        'problems': _array(_dictionary(_string)),
    }, ('key', 'data', 'problems'))


def normalized_record(value: object) -> NormalizedRecord:
    if _record(value):
        return value
    raise ValueError(message('ui.contract_invalid', kind='normalized record', path='record'))



def relative_path(path: str, prefix: str) -> str:
    return path.removeprefix(prefix + '.') if prefix else path


def get_field(data: Mapping[str, Any], path: str) -> Any:
    value: Any = data
    for part in path.split('.') if path else []:
        value = value.get(part) if isinstance(value, Mapping) else None
    return value


def repeat_chain(field: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(field.get('repeat_chain', []))


def _scopes(data: Mapping[str, Any], chain: tuple[str, ...], prefix: str = '', coords: tuple[int, ...] = ()) -> Iterator[tuple[Mapping[str, Any], tuple[int, ...]]]:
    if not chain:
        yield data, coords
        return
    rows = get_field(data, relative_path(chain[0], prefix)) or []
    for index, row in enumerate(rows):
        yield from _scopes(row['data'], chain[1:], chain[0], (*coords, index))


def occurrence_scopes(record: Mapping[str, Any], chain: tuple[str, ...]) -> Iterator[tuple[Mapping[str, Any], tuple[int, ...]]]:
    yield from _scopes(record['data'], chain)


def field_value(record: Mapping[str, Any], path: str, field: Mapping[str, Any]) -> Any:
    """Preserve every nested occurrence, including missing sibling values."""
    def walk(data: Mapping[str, Any], chain: tuple[str, ...], prefix: str) -> Any:
        if not chain:
            return get_field(data, relative_path(path, prefix))
        rows = get_field(data, relative_path(chain[0], prefix)) or []
        return [walk(row['data'], chain[1:], chain[0]) for row in rows]
    return walk(record['data'], repeat_chain(field), '')


def field_required_in_scope(path: str, field: Mapping[str, Any], scope: Mapping[str, Any], model: Mapping[str, Any]) -> bool:
    """Optional singleton groups activate only when a value in their scope exists."""
    if not field.get('required'):
        return False
    chain = repeat_chain(field)
    prefix = chain[-1] if chain else ''
    groups = model.get('groups', {})
    parent = str(field.get('parent') or '')
    seen: set[str] = set()
    while parent and parent not in seen:
        seen.add(parent)
        group = groups.get(parent, {})
        if not group:
            break
        if int(group.get('min') or 0) == 0:
            # Match the exact field scope, not the presence of a child array.
            if not any(
                candidate.startswith(parent + '.')
                and repeat_chain(candidate_field) == chain
                and get_field(scope, relative_path(candidate, prefix)) is not None
                for candidate, candidate_field in model.get('fields', {}).items()
            ):
                return False
        parent = str(group.get('parent') or '')
    return True


def check_record_shape(value: Any, definition: Mapping[str, Any]) -> None:
    """Check hierarchical record identity/shape without repeating formal validation."""
    record = normalized_record(value)

    def walk(data: Any, dataset: Any) -> None:
        row = object_at(data, "record data")
        children = object_at(dataset, "dataset")
        for name, item in row.items():
            reference(name, children, "record field")
            node = children[name]
            if "children" not in node:
                if item is None:
                    raise ValueError(f"{name}: omit absent fields")
                continue
            _, maximum = occurs(node["occurs"], name)
            if maximum is None or maximum > 1:
                keys: set[str] = set()
                for occurrence in array(item, name):
                    instance = shape(occurrence, name, "key data")
                    key = instance["key"]
                    if not isinstance(key, str) or not key or key in keys:
                        raise ValueError(f"{name}: duplicate or invalid occurrence key")
                    keys.add(key)
                    walk(instance["data"], node["children"])
            else:
                walk(item, node["children"])

    walk(record["data"], definition["dataset"])

"""Stable, checked data shapes shared by the pipeline.

Names, owner identities and terminology members are data. These contracts
express the compiled format rather than a particular clinical specification.
Unknown non-executable metadata is retained as JSON, without changing bytes on
serialization. Semantic admission remains with the owning validator.
"""
from __future__ import annotations

from typing import Callable, Mapping, TypeAlias, TypeGuard, TypedDict

from ..i18n import message

JsonValue: TypeAlias = 'None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]'
JsonObject: TypeAlias = dict[str, JsonValue]


Check: TypeAlias = Callable[[object], bool]


def _object(value: object) -> TypeGuard[dict[str, object]]:
    return isinstance(value, dict) and all(isinstance(key, str) for key in value)


def is_json(value: object) -> TypeGuard[JsonValue]:
    if value is None or isinstance(value, (bool, int, float, str)):
        return True
    if isinstance(value, list):
        return all(is_json(item) for item in value)
    return _object(value) and all(is_json(item) for item in value.values())


def _json_object(value: object) -> TypeGuard[JsonObject]:
    return _object(value) and all(is_json(item) for item in value.values())


def _integer(value: object) -> bool:
    return type(value) is int


def _number(value: object) -> bool:
    return type(value) in (int, float)


def _nullable(check: Check) -> Check:
    return lambda value: value is None or check(value)


def _array(check: Check) -> Check:
    return lambda value: isinstance(value, list) and all(check(item) for item in value)


def _dictionary(check: Check) -> Check:
    return lambda value: _object(value) and all(check(item) for item in value.values())


def _string(value: object) -> bool:
    return isinstance(value, str)


def _boolean(value: object) -> bool:
    return isinstance(value, bool)


def _shape(value: object, checks: Mapping[str, Check], required: tuple[str, ...] = ()) -> bool:
    return _object(value) and all(key in value for key in required) and all(
        check(value[key]) for key, check in checks.items() if key in value
    )


def json_object(value: object, path: object = 'object') -> JsonObject:
    if _json_object(value):
        return value
    raise ValueError(message('ui.contract_invalid', kind='JSON object', path=path))

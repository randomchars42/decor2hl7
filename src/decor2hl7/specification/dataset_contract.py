"""The compiled dataset model belongs to the specification workflow."""
from __future__ import annotations
from typing import TypeGuard, TypedDict
from ..i18n import message
from ..lib.json_types import JsonObject, Check, _shape, _integer, _boolean, _number, _nullable, _array, _dictionary, _string, _json_object

class DomainMember(TypedDict, total=False):
    code: str
    code_system: str
    concept_id: str
    synonyms: list[str]
    ordinal: int
    exception: bool
    terminology_association: dict[str, str]
    terminology_associations: list[dict[str, str]]


class LogicalDomain(TypedDict, total=False):
    options: dict[str, DomainMember]
    source: str
    terminology_association_diagnostics: list[JsonObject]


class FormalTerminology(TypedDict, total=False):
    value_sets: list[JsonObject]
    members: dict[str, DomainMember]
    source: str
    status: str
    bound: bool
    complete: bool
    missing_value_sets: list[JsonObject]
    unresolved_includes: list[JsonObject]


class ModelExtensionMetadata(TypedDict, total=False):
    field_count: int
    sha256: str


class ArtifactClosure(TypedDict, total=False):
    crawl_degraded: bool
    crawl_degraded_artifacts: list[str]
    unavailable_artifacts: list[str]
    degraded: bool
    build_degraded: list[str]


class DatasetMetadata(TypedDict, total=False):
    dataset_id: str | None
    transaction_id: str | None
    transaction_effective_date: str | None
    template_id: str | None
    template_effective_date: str | None
    name: str | None
    selected_concepts: int | None
    dataset_rule_pipeline: list[JsonObject]
    model_extensions: ModelExtensionMetadata
    artifact_closure: ArtifactClosure
    configured_source_rules: list[dict[str, str]]


class FieldDefinition(TypedDict, total=False):
    name: str
    description: str | None
    concept: str
    type: str
    parent: str | None
    min: int
    max: int | None
    required: bool
    repeat: str | None
    repeat_chain: list[str]
    precision: str
    unit: str
    units: list[str]
    min_value: int | float
    max_value: int | float
    min_length: int
    max_length: int
    accepted_values: dict[str, JsonObject]
    logical_domain: LogicalDomain
    formal_terminology: FormalTerminology
    coded_domain: JsonObject
    value_sets: list[str]
    codes: list[JsonObject]
    formal_origin: JsonObject
    relationships: list[JsonObject]
    comment: str | None
    implementation: str | None
    model_extension: JsonObject
    terminology_associations: list[JsonObject]


class GroupDefinition(TypedDict, total=False):
    name: str
    description: str | None
    concept: str
    parent: str | None
    min: int
    max: int | None
    required: bool
    repeat: str | None
    repeat_chain: list[str]
    repeating: bool
    contains_resolution: str


class DatasetModel(TypedDict, total=False):
    version: int
    meta: DatasetMetadata
    fields: dict[str, FieldDefinition]
    groups: dict[str, GroupDefinition]
    order: list[str]
    value_sets: JsonObject


_COMMON: dict[str, Check] = {
    'name': _string, 'description': _nullable(_string), 'concept': _string,
    'parent': _nullable(_string), 'min': _integer, 'max': _nullable(_integer),
    'required': _boolean, 'repeat': _nullable(_string), 'repeat_chain': _array(_string),
}


def _domain_member(value: object) -> TypeGuard[DomainMember]:
    return _shape(value, {
        'code': _string, 'code_system': _string, 'concept_id': _string,
        'synonyms': _array(_string), 'ordinal': _integer, 'exception': _boolean,
        'terminology_association': _dictionary(_string),
        'terminology_associations': _array(_dictionary(_string)),
    })


def _logical_domain(value: object) -> TypeGuard[LogicalDomain]:
    return _shape(value, {
        'options': _dictionary(_domain_member), 'source': _string,
        'terminology_association_diagnostics': _array(_json_object),
    })


def _formal_terminology(value: object) -> TypeGuard[FormalTerminology]:
    return _shape(value, {
        'value_sets': _array(_json_object), 'members': _dictionary(_domain_member),
        'source': _string, 'status': _string, 'bound': _boolean, 'complete': _boolean,
        'missing_value_sets': _array(_json_object), 'unresolved_includes': _array(_json_object),
    })


def _dataset_metadata(value: object) -> TypeGuard[DatasetMetadata]:
    return _shape(value, {
        **{key: _nullable(_string) for key in (
            'dataset_id', 'transaction_id', 'transaction_effective_date',
            'template_id', 'template_effective_date', 'name',
        )},
        'selected_concepts': _nullable(_integer), 'dataset_rule_pipeline': _array(_json_object),
        'model_extensions': lambda item: _shape(item, {'field_count': _integer, 'sha256': _string}),
        'configured_source_rules': _array(_dictionary(_string)),
        'artifact_closure': lambda item: _shape(item, {
            'crawl_degraded': _boolean, 'degraded': _boolean,
            **{key: _array(_string) for key in (
                'crawl_degraded_artifacts', 'unavailable_artifacts', 'build_degraded',
            )},
        }),
    })


def _field(value: object) -> TypeGuard[FieldDefinition]:
    return _shape(value, {
        **_COMMON, 'type': _string, 'precision': _string, 'unit': _string,
        'units': _array(_string), 'min_value': _number, 'max_value': _number,
        'min_length': _integer, 'max_length': _integer,
        'accepted_values': _dictionary(_json_object), 'logical_domain': _logical_domain,
        'formal_terminology': _formal_terminology, 'coded_domain': _json_object,
        'formal_origin': _json_object, 'relationships': _array(_json_object),
        'value_sets': _array(_string), 'codes': _array(_json_object),
        'comment': _nullable(_string), 'implementation': _nullable(_string),
        'model_extension': _json_object, 'terminology_associations': _array(_json_object),
    })


def _group(value: object) -> TypeGuard[GroupDefinition]:
    return _shape(value, {**_COMMON, 'repeating': _boolean, 'contains_resolution': _string})


def _dataset(value: object) -> TypeGuard[DatasetModel]:
    return _json_object(value) and _shape(value, {
        'version': _integer, 'meta': _dataset_metadata, 'fields': _dictionary(_field),
        'groups': _dictionary(_group), 'order': _array(_string), 'value_sets': _json_object,
    })


def dataset_model(value: object, path: object = 'model') -> DatasetModel:
    if _dataset(value):
        return value
    raise ValueError(message('ui.contract_invalid', kind='dataset model', path=path))

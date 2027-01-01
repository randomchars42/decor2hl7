"""Checked specification-owned compiled CDA model shapes."""
from __future__ import annotations

from typing import TypeGuard, TypedDict
from ..i18n import message
from ..lib.json_types import (
    JsonObject, JsonValue, _shape, _array, _dictionary, _string, _nullable,
    _integer, _boolean, _json_object, is_json,
)


class CdaAttribute(TypedDict, total=False):
    name: str
    datatype: str | None
    value: JsonValue
    optional: bool | None
    namespace_uri: str | None
    conditional_fixed: bool
    targets: list[str]
    provenance: list[JsonObject]


class ConstraintDiagnostic(TypedDict, total=False):
    path: str
    code: str
    message: str
    changes: list[JsonObject]


class CdaNode(TypedDict, total=False):
    kind: str
    name: str
    datatype: str | None
    min: int
    max: int | None
    mandatory: bool
    prohibited: bool
    children: list[CdaNode]
    targets: list[str]
    attributes: list[CdaAttribute]
    fixed: JsonObject
    codes: list[JsonObject]
    properties: list[JsonObject] | None
    validation_rules: list[JsonObject]
    lets: dict[str, str]
    content_role: str | None
    contains: str | None
    contains_flexibility: str | None
    compiled_default: JsonValue
    representation_datatype: str | None
    cda_required_choice: JsonObject
    is_closed: bool


class CdaTarget(TypedDict, total=False):
    path: str
    datatype: str | None
    min: int
    max: int | None
    locations: list[str]
    logical_types: list[str]
    renderable: bool
    writable: bool
    prohibited: bool
    repeatable: bool
    repeat_ancestors: list[str]
    value_representation: JsonObject | None
    value_sets: list[str]
    value_set_bindings: list[JsonObject]
    codes: list[JsonObject]
    fixed: JsonObject
    template_id: str
    template_effective_date: str
    source_key: str
    description: str | None
    template_description: str | None
    has_children: bool
    permits_null_flavor: bool
    occurrence_anchor: str
    cda_target: str
    required_binding_constraints: list[str]
    schematron_constraints: list[JsonObject]
    non_null_requires: list[str]


class TemplatePrototype(TypedDict, total=False):
    relation: str
    template: str
    flexibility: str | None
    used_by: JsonObject
    required: bool
    purpose: str


class CdaModel(TypedDict, total=False):
    version: int
    format: str
    document_template: JsonObject
    document: list[CdaNode]
    targets: dict[str, CdaTarget]
    datapoints: dict[str, CdaTarget]
    validation_rules: list[JsonObject]
    unresolved_templates: list[JsonObject]
    stats: dict[str, int]
    constraint_diagnostics: list[ConstraintDiagnostic]
    unresolved_template_prototypes: list[TemplatePrototype]
    terminology_constraints: dict[str, JsonObject]
    datatype_inventory: dict[str, list[str]]
    reviewed_extensions: list[JsonObject]
    datatype_constraints: JsonObject
    schematron_evidence: JsonObject


def _attribute(value: object) -> TypeGuard[CdaAttribute]:
    return _shape(value, {
        'name': _string, 'datatype': _nullable(_string), 'value': is_json,
        'optional': _nullable(_boolean), 'namespace_uri': _nullable(_string),
        'conditional_fixed': _boolean, 'targets': _array(_string),
        'provenance': _array(_json_object),
    })


def _constraint_diagnostic(value: object) -> TypeGuard[ConstraintDiagnostic]:
    return _shape(value, {
        'code': _string, 'message': _string, 'path': _string, 'changes': _array(_json_object),
    })


def _node(value: object) -> TypeGuard[CdaNode]:
    return _shape(value, {
        'kind': _string, 'name': _string, 'datatype': _nullable(_string),
        'min': _integer, 'max': _nullable(_integer), 'mandatory': _boolean,
        'prohibited': _boolean, 'children': _array(_node), 'targets': _array(_string),
        'attributes': _array(_attribute), 'fixed': _json_object,
        'codes': _array(_json_object), 'properties': _nullable(_array(_json_object)),
        'validation_rules': _array(_json_object), 'lets': _dictionary(_string),
        'content_role': _nullable(_string), 'contains': _nullable(_string),
        'contains_flexibility': _nullable(_string), 'compiled_default': is_json,
        'representation_datatype': _nullable(_string), 'cda_required_choice': _json_object,
        'is_closed': _boolean,
    })


def _target(value: object) -> TypeGuard[CdaTarget]:
    return _shape(value, {
        'path': _string, 'datatype': _nullable(_string), 'min': _integer,
        'max': _nullable(_integer), 'locations': _array(_string),
        'logical_types': _array(_string), 'renderable': _boolean,
        'writable': _boolean, 'prohibited': _boolean, 'repeatable': _boolean,
        'repeat_ancestors': _array(_string), 'value_representation': _nullable(_json_object),
        'value_sets': _array(_string), 'value_set_bindings': _array(_json_object),
        'codes': _array(_json_object), 'fixed': _json_object,
        'template_id': _string, 'template_effective_date': _string, 'source_key': _string,
        'non_null_requires': _array(_string), 'description': _nullable(_string),
        'template_description': _nullable(_string), 'has_children': _boolean,
        'permits_null_flavor': _boolean, 'occurrence_anchor': _string,
        'cda_target': _string, 'required_binding_constraints': _array(_string),
        'schematron_constraints': _array(_json_object),
    })


def _template_prototype(value: object) -> TypeGuard[TemplatePrototype]:
    return _shape(value, {
        'relation': _string, 'template': _string, 'flexibility': _nullable(_string),
        'used_by': _json_object, 'required': _boolean, 'purpose': _string,
    })


def _cda(value: object) -> TypeGuard[CdaModel]:
    return _json_object(value) and _shape(value, {
        'version': _integer, 'format': _string, 'document_template': _json_object,
        'document': _array(_node), 'targets': _dictionary(_target),
        'datapoints': _dictionary(_target), 'validation_rules': _array(_json_object),
        'unresolved_templates': _array(_json_object), 'stats': _dictionary(_integer),
        'constraint_diagnostics': _array(_constraint_diagnostic),
        'unresolved_template_prototypes': _array(_template_prototype),
        'terminology_constraints': _dictionary(_json_object),
        'datatype_inventory': _dictionary(_array(_string)),
        'reviewed_extensions': _array(_json_object),
        'datatype_constraints': _json_object, 'schematron_evidence': _json_object,
    })


def cda_model(value: object, path: object = 'cda') -> CdaModel:
    if _cda(value):
        return value
    raise ValueError(message('ui.contract_invalid', kind='CDA model', path=path))

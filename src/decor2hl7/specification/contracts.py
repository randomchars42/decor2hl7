"""Checked reviewed mapping and mapping-audit products, owned by Stage 1."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, TypeAlias, TypeGuard, TypedDict

from ..contracts import (
    JsonObject, JsonValue, DatasetModel, CdaModel, InputMapping, CodeMapping, SiteConfig,
    _array, _boolean, _dictionary, _integer, _json_object, _nullable, _object, _shape, _string,
)
from ..i18n import message


class MappingRule(TypedDict, total=False):
    target: str
    cda_target: str
    transform: JsonObject | None
    mode: str
    structure: str
    reason: str
    active_if: str
    branch: str


MappingSelection: TypeAlias = str | MappingRule | list[str | MappingRule] | None


class TargetMapping(TypedDict, total=False):
    version: int
    model: JsonObject
    target: JsonObject
    fields: dict[str, MappingSelection]
    field_reviews: dict[str, JsonObject]
    structures: dict[str, JsonObject] | list[JsonObject]
    narratives: dict[str, JsonObject]
    defaults: JsonObject
    target_defaults: dict[str, JsonValue]
    site_requirements: dict[str, JsonObject]


class AuditCandidate(TypedDict, total=False):
    target: str
    confidence: str
    kind: str
    chain: list[str]
    score: int
    actionable: bool
    mode: str
    via: str | None
    via_name: str | None
    warnings: list[str]
    mapping: MappingSelection
    suggested: bool
    occurrence_mismatch: bool


class AuditGap(TypedDict, total=False):
    gate: str
    kind: str
    reopens_with: list[str]


class AuditDetail(TypedDict, total=False):
    selected: MappingSelection
    primary: AuditCandidate | None
    alternatives: list[AuditCandidate]
    context: AuditCandidate | None
    runtime_blocked: str
    required_companions: list[str]
    unresolved_reason: str
    gap: AuditGap
    possible_targets: JsonObject
    structural_rule: str
    shared_target_winner: bool


class AuditSummary(TypedDict, total=False):
    datapoints: int
    coverage: dict[str, int]
    field_coverage: dict[str, int]
    group_coverage: dict[str, int]
    confidence: dict[str, int]
    primary_evidence: dict[str, int]
    executable_fields: int
    shared_target_blocks: int
    required_companion_blocks: int
    gaps: dict[str, int]
    structural_rules: dict[str, int]
    coverage_headline: JsonObject


class MappingAudit(TypedDict):
    version: int
    model: JsonObject
    target: JsonObject
    fields: dict[str, AuditDetail]
    groups: dict[str, AuditDetail]
    structures: dict[str, JsonObject]
    unresolved_templates: list[JsonObject]
    summary: AuditSummary


@dataclass(frozen=True)
class ReviewedBundle:
    model: DatasetModel
    cda: CdaModel
    csv_mapping: InputMapping
    codes_mapping: CodeMapping
    cda_mapping: TargetMapping
    site: SiteConfig


def _rule(value: object) -> TypeGuard[MappingRule]:
    return _object(value) and set(value) <= set(MappingRule.__annotations__) and _shape(value, {
        key: _nullable(_json_object) if key == 'transform' else _string
        for key in MappingRule.__annotations__
    }, ('target',)) and bool(value['target'])


def _selection(value: object) -> bool:
    return value is None or (isinstance(value, str) and bool(value.strip())) or _rule(value) or (
        isinstance(value, list) and bool(value) and all(
            (isinstance(item, str) and bool(item.strip())) or _rule(item) for item in value
        )
    )


def _mapping(value: object) -> TypeGuard[TargetMapping]:
    return _json_object(value) and _shape(value, {
        'version': _integer, 'model': _json_object, 'target': _json_object,
        'fields': _dictionary(_selection), 'field_reviews': _dictionary(_json_object),
        'structures': lambda item: _dictionary(_json_object)(item) or _array(_json_object)(item),
        'narratives': _dictionary(_json_object), 'defaults': _json_object,
        'target_defaults': _json_object, 'site_requirements': _dictionary(_json_object),
    })


def target_mapping(value: object, path: object = 'cda-mapping') -> TargetMapping:
    if _mapping(value):
        return value
    raise ValueError(message('ui.contract_invalid', kind='target mapping', path=path))


def mapping_rule(value: object) -> MappingRule:
    if _rule(value):
        return value
    raise ValueError(message('ui.contract_invalid', kind='mapping rule', path='rule'))


def _audit_candidate(value: object) -> TypeGuard[AuditCandidate]:
    return _shape(value, {
        **{key: _string for key in ('target', 'confidence', 'kind', 'mode')},
        'chain': _array(_string), 'score': _integer, 'actionable': _boolean,
        'via': _nullable(_string), 'via_name': _nullable(_string),
        'warnings': _array(_string), 'mapping': _selection, 'suggested': _boolean,
        'occurrence_mismatch': _boolean,
    })


def _audit_detail(value: object) -> TypeGuard[AuditDetail]:
    return _shape(value, {
        'selected': _selection, 'primary': _nullable(_audit_candidate),
        'alternatives': _array(_audit_candidate), 'context': _nullable(_audit_candidate),
        'runtime_blocked': _string, 'required_companions': _array(_string),
        'unresolved_reason': _string, 'possible_targets': _json_object,
        'structural_rule': _string, 'shared_target_winner': _boolean,
        'gap': lambda item: _shape(item, {
            'gate': _string, 'kind': _string, 'reopens_with': _array(_string),
        }),
    })


def _audit_summary(value: object) -> TypeGuard[AuditSummary]:
    return _shape(value, {
        **{key: _integer for key in (
            'datapoints', 'executable_fields', 'shared_target_blocks', 'required_companion_blocks',
        )},
        **{key: _dictionary(_integer) for key in (
            'coverage', 'field_coverage', 'group_coverage', 'confidence',
            'primary_evidence', 'gaps', 'structural_rules',
        )},
        'coverage_headline': _json_object,
    })


def _mapping_audit(value: object) -> TypeGuard[MappingAudit]:
    return _json_object(value) and _shape(value, {
        'version': _integer, 'model': _json_object, 'target': _json_object,
        'fields': _dictionary(_audit_detail), 'groups': _dictionary(_audit_detail),
        'structures': _dictionary(_json_object), 'unresolved_templates': _array(_json_object),
        'summary': _audit_summary,
    }, tuple(MappingAudit.__annotations__))


def mapping_audit(value: object) -> MappingAudit:
    if _mapping_audit(value):
        return value
    raise ValueError(message('ui.contract_invalid', kind='mapping audit', path='audit'))


def mapping_rules(value: object) -> list[MappingRule]:
    """Normalize a mapping value to rule dictionaries.

    Direct strings are the concise form; objects carry transforms and structure.
    """
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    if not items:
        raise ValueError(message('ui.mapping_empty_list'))
    allowed = {"target", "cda_target", "transform", "mode", "structure", "reason", "active_if", "branch"}
    out: list[MappingRule] = []
    for item in items:
        if isinstance(item, str) and item.strip():
            out.append({"target": item})
            continue
        if not isinstance(item, Mapping) or not isinstance(item.get("target"), str) or not str(item["target"]).strip():
            raise ValueError(message('ui.mapping_target_required'))
        unknown = set(item) - allowed
        if unknown:
            raise ValueError(message('ui.mapping_unknown_keys') + ", ".join(sorted(map(str, unknown))))
        for key in allowed - {"transform"}:
            if key in item and not isinstance(item[key], str):
                raise ValueError(message('ui.mapping_rule_type', key=key))
        out.append(mapping_rule(dict(item)))
    return out


def cda_target_name(rule: Mapping[str, Any]) -> str:
    """Return the physical CDA target behind a logical target occurrence.

    Most mappings use the same name for both.  Structural mappings may expose
    distinct reviewable occurrences such as ``Pupilsize_right.value`` and
    ``Pupilsize_left.value`` while both are rendered through the repeatable
    schema target ``Pupilsize.value``.
    """
    return str(rule.get("cda_target") or rule.get("target") or "")


def selected_cda_targets(value: Any) -> list[str]:
    """Return physical CDA targets selected by one mapping value."""
    return [cda_target_name(rule) for rule in mapping_rules(value)]

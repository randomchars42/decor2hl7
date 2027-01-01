"""Shared transform schema and in-memory value markers."""
from __future__ import annotations

from ..i18n import message as _msg

from typing import Any, Mapping


OMIT = object()


class _ReviewedCodedMapAuthorization:
    """In-memory capability created only by the reviewed coded-map transform."""


_REVIEWED_CODED_MAP_AUTHORIZATION = _ReviewedCodedMapAuthorization()
REVIEWED_CODED_MAP_MARKER = "__decor2hl7_reviewed_coded_map__"


def reviewed_coded_map_binding(value: Any) -> str:
    """Return the exact binding authorized by a genuine transformed value.

    The identity-only sentinel cannot be supplied through JSON site/default
    configuration. The payload comparison also prevents an authorized value
    from being changed after the transform.
    """
    if not isinstance(value, Mapping):
        return ""
    marker = value.get(REVIEWED_CODED_MAP_MARKER)
    if (
        not isinstance(marker, Mapping)
        or marker.get("authorization") is not _REVIEWED_CODED_MAP_AUTHORIZATION
    ):
        return ""
    actual = (
        str(value.get("nullFlavor") or ""),
        str(value.get("code") or ""),
        str(value.get("codeSystem") or ""),
    )
    if tuple(marker.get("payload") or ()) != actual:
        return ""
    return str(marker.get("binding") or "")


def validate_transform(transform: Any) -> list[str]:
    if transform is None:
        return []
    if not isinstance(transform, Mapping):
        return ["transform must be an object"]
    kind = str(transform.get("type") or "")
    if kind not in {
        "identity", "enum", "ordinal", "not", "code_system",
        "coded_fallback", "coded_only", "coded_or_original_text",
        "narrative", "reviewed_coded_map", "quarter_end",
    }:
        return [f"unknown transform type {kind!r}"]
    allowed_keys = {
        "identity": {"type"},
        "enum": {"type", "select", "map", "default"},
        "ordinal": {"type", "select", "map"},
        "not": {"type"},
        "quarter_end": {"type"},
        "code_system": {"type", "code_system", "select"},
        "coded_fallback": {"type", "allowed", "null_flavor", "value_set"},
        "coded_only": {"type"},
        "coded_or_original_text": {"type", "null_flavor"},
        "narrative": {"type", "prefix", "only_if_uncoded"},
        "reviewed_coded_map": {"type", "reason", "value_set", "source_options", "map"},
    }
    unknown = set(transform) - allowed_keys[kind]
    if unknown:
        return [_msg('ui.transform_unknown_keys') + ", ".join(sorted(map(str, unknown)))]
    if "only_if_uncoded" in transform and not isinstance(transform["only_if_uncoded"], bool):
        return [_msg('ui.narrative_condition_type')]
    if "prefix" in transform and not isinstance(transform["prefix"], str):
        return [_msg('ui.narrative_prefix_type')]
    if kind in {"enum", "ordinal"} and not isinstance(transform.get("map"), Mapping):
        return [f"{kind} transform requires an object map"]
    if kind == "code_system" and not str(transform.get("code_system") or ""):
        return ["code_system transform requires code_system"]
    if kind == "coded_fallback":
        allowed = transform.get("allowed")
        if not isinstance(allowed, list) or not all(
            isinstance(item, Mapping)
            and item.get("code")
            and item.get("codeSystem")
            for item in allowed
        ):
            return ["coded_fallback transform requires coded allowed members"]
        if not str(transform.get("null_flavor") or ""):
            return ["coded_fallback transform requires null_flavor"]
    if kind == "coded_or_original_text" and not str(
        transform.get("null_flavor") or ""
    ):
        return ["coded_or_original_text transform requires null_flavor"]
    if kind == "reviewed_coded_map":
        binding = transform.get("value_set")
        if (
            not isinstance(binding, Mapping)
            or not str(binding.get("id") or "")
            or not str(binding.get("effective_date") or "")
        ):
            return [
                "reviewed_coded_map requires one exact value_set id and effective_date"
            ]
        reason = transform.get("reason")
        if not isinstance(reason, str) or not reason.strip():
            return ["reviewed_coded_map requires a non-empty review reason"]
        source_options = transform.get("source_options")
        if (
            not isinstance(source_options, Mapping)
            or not source_options
            or not all(
                str(label) and str(concept_id)
                for label, concept_id in source_options.items()
            )
            or len({str(value) for value in source_options.values()})
            != len(source_options)
        ):
            return [
                "reviewed_coded_map requires unique source label-to-concept identities"
            ]
        cases = transform.get("map")
        if not isinstance(cases, Mapping):
            return ["reviewed_coded_map requires an object map"]
        expected = {str(value) for value in source_options.values()}
        if {str(key) for key in cases} != expected:
            return [
                "reviewed_coded_map map must cover exactly every configured source concept"
            ]
        for concept_id, case in cases.items():
            if not isinstance(case, Mapping):
                return [
                    f"reviewed_coded_map case {concept_id!r} must be an object"
                ]
            case_reason = case.get("reason")
            if not isinstance(case_reason, str) or not case_reason.strip():
                return [
                    f"reviewed_coded_map case {concept_id!r} requires a review reason"
                ]
            output = case.get("value")
            if not isinstance(output, Mapping):
                return [
                    f"reviewed_coded_map case {concept_id!r} requires an object value"
                ]
            flavor = str(output.get("nullFlavor") or "")
            code = str(output.get("code") or "")
            system = str(output.get("codeSystem") or "")
            if bool(flavor) == bool(code or system) or bool(code) != bool(system):
                return [
                    f"reviewed_coded_map case {concept_id!r} must contain either "
                    "nullFlavor or both code and codeSystem"
                ]
    selector = transform.get("select")
    if selector is not None and selector not in {
        "value", "canonical", "code", "displayName", "display_name",
        "raw",
    }:
        return [f"unknown transform selector {selector!r}"]
    return []


def validate_input_transform(transform: Any) -> list[str]:
    """Site mappings may not apply target-bound CDA terminology decisions."""
    errors = validate_transform(transform)
    if not errors and isinstance(transform, Mapping) and transform.get("type") in {
        "coded_fallback", "coded_or_original_text", "reviewed_coded_map",
    }:
        return ["input transforms cannot create target-specific coded fallbacks"]
    return errors

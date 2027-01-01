"""Check reviewed mapping rules against formal terminology evidence."""

from __future__ import annotations

from typing import Any, Mapping
from ..lib.domain import accepted_values
from ..cda.terminology import (
    NULL_FLAVOR_CODE_SYSTEM,
    NULL_FLAVORS_WITH_ORIGINAL_TEXT,
    required_binding_allows_null_flavor,
    required_binding_value_error,
)


def finite_mapping_binding_errors(
    field: Mapping[str, Any], target: Mapping[str, Any],
    transform: Mapping[str, Any] | None,
    registry: Mapping[str, Any],
) -> list[str]:
    """Check statically known coded outputs against exact required bindings."""
    if not target.get("required_binding_constraints"):
        return []
    kind = str((transform or {}).get("type") or "identity")
    outputs: list[Any] = []
    if kind == "enum":
        table = (transform or {}).get("map", {})
        if isinstance(table, Mapping):
            outputs = [value for value in table.values() if value is not None]
        if (transform or {}).get("default") is not None:
            outputs.append((transform or {})["default"])
    elif kind == "identity" and field.get("type") in {"code", "ordinal"}:
        formal = field.get("formal_terminology", {})
        if isinstance(formal, Mapping) and formal.get("complete"):
            outputs = [
                value for value in accepted_values(field).values()
                if isinstance(value, Mapping) and value.get("code")
            ]
    return list(dict.fromkeys(
        error for value in outputs
        if (error := required_binding_value_error(value, target, registry))
    ))


def reviewed_coded_map_rule_errors(
    transform: Mapping[str, Any],
    field: Mapping[str, Any],
    target: Mapping[str, Any],
    targets: Mapping[str, Any],
    terminology_constraints: Mapping[str, Any] | None,
) -> list[str]:
    """Validate one exact, finite reviewed mapping over an unresolved binding.

    This rule does not complete or alias terminology. It admits only the
    explicitly listed source concept identities and output values at one exact
    required target ValueSet revision. If that revision later resolves, normal
    formal membership replaces the temporary reviewed authorization.
    """
    errors: list[str] = []
    logical = field.get("logical_domain", {})
    options = (
        logical.get("options", {}) if isinstance(logical, Mapping) else {}
    )
    expected_options = {
        str(label): str(info.get("concept_id") or "")
        for label, info in options.items()
        if isinstance(info, Mapping) and info.get("concept_id")
    } if isinstance(options, Mapping) else {}
    configured_options = transform.get("source_options", {})
    configured_options = {
        str(label): str(concept_id)
        for label, concept_id in configured_options.items()
    } if isinstance(configured_options, Mapping) else {}
    if not expected_options:
        errors.append(
            "reviewed_coded_map requires a finite logical source domain with "
            "exact concept identities"
        )
    elif configured_options != expected_options:
        errors.append(
            "reviewed_coded_map source_options must equal every executable "
            "logical source option and concept identity"
        )

    binding = transform.get("value_set", {})
    binding = binding if isinstance(binding, Mapping) else {}
    binding_id = str(binding.get("id") or "")
    binding_effective = str(binding.get("effective_date") or "")
    registry = terminology_constraints or {}
    matching: list[tuple[str, Mapping[str, Any]]] = []
    for key in target.get("required_binding_constraints", []):
        key_text = str(key)
        compiled = (
            registry.get(key_text, {}) if isinstance(registry, Mapping) else {}
        )
        if not isinstance(compiled, Mapping):
            continue
        if binding_id and str(compiled.get("id") or "") != binding_id:
            continue
        effective = str(
            compiled.get("resolved_effective_date")
            or compiled.get("effective_date") or ""
        )
        if binding_effective and effective != binding_effective:
            continue
        matching.append((key_text, compiled))
    if len(matching) != 1:
        errors.append(
            "reviewed_coded_map must identify one exact required target ValueSet revision"
        )
        return errors

    _, compiled_binding = matching[0]
    cases = transform.get("map", {})
    cases = cases if isinstance(cases, Mapping) else {}
    outputs: list[Mapping[str, Any]] = [
        output
        for case in cases.values()
        if isinstance(case, Mapping)
        for output in [case.get("value")]
        if isinstance(output, Mapping)
    ]
    null_outputs = [
        output for output in outputs
        if str(output.get("nullFlavor") or "")
    ]
    for output in null_outputs:
        flavor = str(output.get("nullFlavor") or "")
        if flavor not in NULL_FLAVORS_WITH_ORIGINAL_TEXT:
            errors.append(
                f"reviewed_coded_map null flavor {flavor!r} cannot retain the "
                "reviewed source wording in originalText"
            )
        elif not target.get("permits_null_flavor"):
            errors.append(
                f"reviewed_coded_map target does not permit nullFlavor {flavor!r}"
            )

    if null_outputs:
        locations = list(target.get("locations", []))
        target_path = str(target.get("path") or "")
        original_text = [
            candidate
            for candidate in targets.values()
            if isinstance(candidate, Mapping)
            and candidate.get("writable")
            and candidate.get("content_role") == "coded_original_text"
            and len(candidate.get("locations", [])) == 1
            and len(locations) == 1
            and str(candidate["locations"][0]).startswith(str(locations[0]) + ".")
            and str(candidate.get("path") or "").rsplit("/", 1)[0]
            == target_path
        ]
        if len(original_text) != 1:
            errors.append(
                "reviewed_coded_map null values require one writable "
                "coded_original_text companion"
            )

    if compiled_binding.get("resolved"):
        for output in outputs:
            binding_error = required_binding_value_error(
                output, target, registry,
            )
            if binding_error:
                errors.append(
                    "reviewed_coded_map output conflicts with the now-resolved "
                    f"target binding: {binding_error}"
                )
    return errors


def coded_fallback_rule_errors(
    transform: Mapping[str, Any],
    target: Mapping[str, Any],
    targets: Mapping[str, Any],
    terminology_constraints: Mapping[str, Any] | None,
) -> list[str]:
    """Validate the complete target-governed open-code fallback contract."""
    errors: list[str] = []
    flavor = str(transform.get("null_flavor") or "")
    if flavor not in NULL_FLAVORS_WITH_ORIGINAL_TEXT:
        errors.append(
            "coded_fallback requires a null flavor that represents an "
            "alternate value with originalText"
        )
    elif not required_binding_allows_null_flavor(target, flavor):
        errors.append(
            f"coded_fallback null flavor {flavor!r} is not an explicit "
            "exception of the target's required binding"
        )

    binding = transform.get("value_set", {})
    binding = binding if isinstance(binding, Mapping) else {}
    binding_id = str(binding.get("id") or "")
    binding_effective = str(binding.get("effective_date") or "")
    registry = terminology_constraints or {}
    matching: list[tuple[str, Mapping[str, Any]]] = []
    for key in target.get("required_binding_constraints", []):
        key_text = str(key)
        compiled = (
            registry.get(key_text, {}) if isinstance(registry, Mapping) else {}
        )
        if not isinstance(compiled, Mapping):
            continue
        if binding_id and str(compiled.get("id") or "") != binding_id:
            continue
        effective = str(
            compiled.get("resolved_effective_date")
            or compiled.get("effective_date") or ""
        )
        if binding_effective and effective != binding_effective:
            continue
        matching.append((key_text, compiled))
    if len(matching) != 1:
        errors.append(
            "coded_fallback must identify one exact required target ValueSet revision"
        )
    elif not matching[0][1].get("resolved"):
        errors.append("coded_fallback target ValueSet membership is unresolved")
    else:
        expected = {
            (str(member[0]), str(member[1]))
            for member in matching[0][1].get("members", [])
            if str(member[0])
            and str(member[1]) != NULL_FLAVOR_CODE_SYSTEM
        }
        configured = {
            (
                str(member.get("code") or ""),
                str(member.get("codeSystem") or ""),
            )
            for member in transform.get("allowed", [])
            if isinstance(member, Mapping)
            and member.get("code") and member.get("codeSystem")
        }
        if configured != expected:
            errors.append(
                "coded_fallback allowed members must equal the exact non-null "
                "members of its required target ValueSet"
            )

    locations = list(target.get("locations", []))
    target_path = str(target.get("path") or "")
    original_text = [
        candidate
        for candidate in targets.values()
        if isinstance(candidate, Mapping)
        and candidate.get("writable")
        and candidate.get("content_role") == "coded_original_text"
        and len(candidate.get("locations", [])) == 1
        and len(locations) == 1
        and str(candidate["locations"][0]).startswith(str(locations[0]) + ".")
        and str(candidate.get("path") or "").rsplit("/", 1)[0] == target_path
    ]
    if len(original_text) != 1:
        errors.append(
            "coded_fallback requires one writable coded_original_text companion"
        )
    return errors

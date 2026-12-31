"""Project admitted specification models onto the input and renderer contracts.

Only execution properties cross the stage boundary. Physical particle and
attribute order is preserved for the prepared tree and diagnostic locations.
"""
from __future__ import annotations

from typing import Any, Mapping


def _select(value: Mapping[str, Any], keys: str) -> dict[str, Any]:
    return {key: value[key] for key in keys.split() if key in value}


def _field(field: Mapping[str, Any]) -> dict[str, Any]:
    result = _select(field, (
        "name concept type parent required repeat repeat_chain precision "
        "unit units min_value accepted_values"
    ))
    if "logical_domain" in field:
        result["logical_domain"] = _select(field["logical_domain"], "options")
    if "formal_terminology" in field:
        result["formal_terminology"] = _select(field["formal_terminology"], "status complete")
    if "coded_domain" in field:
        result["coded_domain"] = _select(field["coded_domain"], "status")
    return result


def input_constraints(model: Mapping[str, Any]) -> dict[str, Any]:
    """Definitions needed for source mapping, normalization and occurrences."""
    return {
        "meta": _select(model.get("meta", {}), "dataset_id transaction_id transaction_effective_date"),
        "fields": {path: _field(field) for path, field in model.get("fields", {}).items()},
        "groups": {
            path: _select(group, "parent min")
            for path, group in model.get("groups", {}).items()
        },
    }


def placeholder_constraints(cda: Mapping[str, Any]) -> dict[str, Any]:
    """Physical value slots (including site-fillable slots) and coding domains."""
    return {
        "targets": {
            name: _select(target, (
                "path datatype locations logical_types renderable writable "
                "value_representation fixed permits_null_flavor "
                "required_binding_constraints null_flavor_exceptions properties "
                "system_value narrative_link"
            ))
            for name, target in cda.get("targets", {}).items()
        },
        "terminology_constraints": {
            key: _select(binding, "resolved members")
            for key, binding in cda.get("terminology_constraints", {}).items()
        },
    }


def _particle(node: Mapping[str, Any]) -> dict[str, Any]:
    result = _select(node, (
        "kind name datatype min max mandatory conformance targets transparent_inline "
        "fixed_text xsi_type unit properties"
    ))
    if "origin" in node:
        result["origin"] = _select(node["origin"], "path")
    if "path" in node:
        result["path"] = node["path"]
    if "attributes" in node:
        result["attributes"] = [
            _select(attribute, "name value optional conditional_fixed targets")
            for attribute in node["attributes"]
        ]
    if "children" in node:
        result["children"] = [_particle(child) for child in node["children"]]
    return result


def execution_document(cda: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The actual XML construction particles, without source or validation evidence."""
    return [_particle(node) for node in cda.get("document", [])]

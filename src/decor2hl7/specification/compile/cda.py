"""Compile the physical CDA model from selected owner artifacts."""

from __future__ import annotations
from ..cda_contracts import CdaModel, cda_model
from copy import deepcopy
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from .art_decor import inspect_template_constructs, require_supported_constructs
from .datatypes import datatype_inventory
from .extensions import normalize_extensions
from .core import index_definitions
from .cda_identity import TemplateKey, _key
from .cda_source import _description, _unresolved_template_prototypes, collect_templates, reachable_templates, select_template
from .cda_structure import _annotate_null_flavor_exceptions, _apply_document_template_context, _apply_reviewed_extensions, _effective_template, _expand_cda_model_structure, _expand_datatype_structure, _expand_nodes, _extract_constraint_diagnostics, _materialize_polymorphic_structure, _normalize_prohibited_subtrees, _owner_rule_diagnostics, _required_binding_constraints, _unique_constraint_diagnostics, _validate_reviewed_extension_slots
from .cda_targets import _annotate_linked_narrative_targets, _annotate_non_null_requirements, _annotate_quantity_range_targets, _annotate_targets, _compiled_content_roles, _materialize_polymorphic_targets, _name_targets, _raw_datatype_targets, _raw_targets


def compile_cda(
    xml_paths: Iterable[Path],
    model: Mapping[str, Any],
    *,
    strict: bool = True,
    strict_specializations: bool = False,
    core_definition_paths: Iterable[Path] = (),
    cda_extensions: Iterable[Mapping[str, Any]] = (),
) -> CdaModel:
    template_id = str(model.get("meta", {}).get("template_id") or "")
    if not template_id:
        raise ValueError("model has no representing CDA template")
    template_effective = str(model.get("meta", {}).get("template_effective_date") or "") or None
    xml_paths = list(xml_paths)
    templates = collect_templates(xml_paths)
    extensions = normalize_extensions(cda_extensions)
    for extension in extensions:
        if (
            extension["transaction_id"]
            != str(model.get("meta", {}).get("transaction_id") or "")
            or extension["transaction_effective_date"]
            != str(model.get("meta", {}).get("transaction_effective_date") or "")
        ):
            raise ValueError(
                "CDA extension transaction identity does not match the compiled model"
            )
    explicit_reachable, _ = reachable_templates(
        templates, template_id, template_effective
    )
    applied_extensions = _apply_reviewed_extensions(
        templates, template_id, template_effective,
        explicit_reachable, extensions,
    )
    reachable, missing = reachable_templates(templates, template_id, template_effective)
    source_construct_coverage = inspect_template_constructs(reachable.values())
    require_supported_constructs(source_construct_coverage)
    unresolved_prototypes = _unresolved_template_prototypes(
        reachable, templates
    )
    if strict and missing:
        formatted = ", ".join(
            f"{row.get('relation')} {row.get('template')} @ {row.get('flexibility') or 'dynamic'}"
            for row in missing[:10]
        )
        raise ValueError(f"CDA template closure is incomplete: {formatted}")
    selected = select_template(templates, template_id, template_effective)
    if selected is None:
        raise ValueError(f"document template {template_id} missing")
    memo: dict[TemplateKey, list[dict[str, Any]]] = {}
    effective = _effective_template(selected, templates, memo)
    document = _expand_nodes(effective, templates, memo, (_key(selected),))
    _apply_document_template_context(document, selected)
    specialization_diagnostics = _extract_constraint_diagnostics(document)
    if strict_specializations and specialization_diagnostics:
        messages = "; ".join(
            str(item.get("message") or item.get("code") or "SPEC weakening")
            for item in specialization_diagnostics[:10]
        )
        raise ValueError(f"CDA SPEC constraint weakening: {messages}")
    constraint_diagnostics = _unique_constraint_diagnostics(
        specialization_diagnostics + _owner_rule_diagnostics(document)
    )
    definitions = index_definitions(core_definition_paths)
    if applied_extensions and not definitions:
        raise ValueError(
            "reviewed CDA extensions require the pinned CDA core definitions"
        )
    if definitions:
        _expand_cda_model_structure(document, definitions)
        _validate_reviewed_extension_slots(document)
    inventory = datatype_inventory(document)
    if inventory["unsupported"]:
        raise ValueError(
            "unsupported HL7 V3 datatype(s) in effective CDA template: "
            + ", ".join(inventory["unsupported"])
        )
    _expand_datatype_structure(document, definitions)
    if definitions:
        _materialize_polymorphic_structure(document, definitions)
    _normalize_prohibited_subtrees(document)
    _compiled_content_roles(document)
    targets = _name_targets(
        _raw_targets(reachable) + _raw_datatype_targets(document)
    )
    # A document-level template's root is necessarily present even where the
    # design omits explicit multiplicity on the root ClinicalDocument element.
    for node in document:
        if node.get("kind") == "element":
            node["min"] = max(1, int(node.get("min") or 0))
            node["mandatory"] = True
            break
    source_index = _annotate_targets(document, targets)
    _annotate_null_flavor_exceptions(targets, model)
    terminology_constraints = _required_binding_constraints(targets, model)
    _annotate_non_null_requirements(document, targets)
    _materialize_polymorphic_targets(document, targets, source_index)
    _annotate_quantity_range_targets(document, targets)
    _annotate_linked_narrative_targets(document, targets)
    validation_rules: list[dict[str, Any]] = []
    textual_constraints: list[dict[str, Any]] = []
    variable_definitions: list[dict[str, Any]] = []
    def collect_validation_rules(
        nodes: Sequence[Mapping[str, Any]], prefix: tuple[int, ...] = (),
    ) -> None:
        for index, node in enumerate(nodes):
            here = prefix + (index,)
            for rule in node.get("validation_rules", []):
                validation_rules.append({
                    **dict(rule),
                    "location": ".".join(map(str, here)),
                    "lets": deepcopy(dict(node.get("lets", {}))),
                })
            textual_constraints.extend(
                deepcopy(list(node.get("textual_constraints", [])))
            )
            variable_definitions.extend(
                deepcopy(list(node.get("variable_definitions", [])))
            )
            for attribute in node.get("attributes", []):
                textual_constraints.extend(
                    deepcopy(list(attribute.get("textual_constraints", [])))
                )
            collect_validation_rules(list(node.get("children", [])), here)
    collect_validation_rules(document)
    # A generated target is directly writable only when it resolves to exactly
    # one physical node in the effective document.  Keep ambiguous targets in
    # the registry for evidence/provenance, but make them non-renderable so no
    # caller can accidentally emit the value twice.
    for target in targets.values():
        if len(target.get("locations", [])) != 1:
            target["renderable"] = False
            target["writable"] = False
    def constraint_counts(nodes: Iterable[Mapping[str, Any]]) -> tuple[int, int]:
        elements = 0
        attributes = 0
        for node in nodes:
            if node.get("kind") == "attribute":
                attributes += 1
            else:
                elements += 1
            nested_elements, nested_attributes = constraint_counts(
                list(node.get("children", []))
            )
            elements += nested_elements
            attributes += nested_attributes + len(node.get("attributes", []))
        return elements, attributes
    element_count, attribute_count = constraint_counts(document)
    return cda_model({
        "version": 6,
        "format": "cda",
        "document_template": {
            "id": template_id,
            "effective_date": selected.get("effectiveDate"),
            "name": selected.get("name"),
            "display_name": selected.get("displayName"),
            "description": _description(selected),
        },
        "reviewed_extensions": applied_extensions,
        "constraint_diagnostics": constraint_diagnostics,
        "source_construct_coverage": source_construct_coverage,
        "targets": targets,
        "source_index": source_index,
        "validation_rules": validation_rules,
        "textual_constraints": textual_constraints,
        "variable_definitions": variable_definitions,
        "terminology_constraints": terminology_constraints,
        "document": document,
        "unresolved_templates": missing,
        "unresolved_template_prototypes": unresolved_prototypes,
        "datatype_inventory": inventory,
        "cda_model": {
            "definitions": len(definitions),
            "source": "HL7 CDA R2 normative XSD" if definitions else None,
        },
        "stats": {
            "reachable_templates": len(reachable),
            "reviewed_extensions": len(applied_extensions),
            "targets": len(targets),
            "renderable_targets": sum(bool(target.get("renderable")) for target in targets.values()),
            "writable_value_targets": sum(bool(target.get("writable")) for target in targets.values()),
            "validation_rules": len(validation_rules),
            "assertions": sum(
                str(rule.get("kind") or "assert") == "assert"
                for rule in validation_rules
            ),
            "reports": sum(
                str(rule.get("kind") or "assert") == "report"
                for rule in validation_rules
            ),
            "textual_constraints": len(textual_constraints),
            "variable_definitions": len(variable_definitions),
            "constraint_diagnostics": len(constraint_diagnostics),
            "source_constructs": sum(
                source_construct_coverage.get("constructs", {}).values()
            ),
            "unresolved_template_prototypes": len(unresolved_prototypes),
            "elements": element_count,
            "attributes": attribute_count,
        },
    })

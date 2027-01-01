"""Prepare in-memory plans for focused construction and binding unit tests."""
from __future__ import annotations

from typing import Any, Mapping

from decor2hl7.runtime.plans import BindingPlan, NarrativePlan, TreePlan
from decor2hl7.specification.bindings import (
    compile_assignments, target_default_values, required_unmapped_null_flavor, site_requirement_targets,
)
from decor2hl7.specification.narrative import compile_narratives as narrative_rules
from decor2hl7.specification.tree import compile_document
from decor2hl7.runtime.template import expression_sources, read_bindings, read_narratives, read_tree
from decor2hl7.runtime.bindings import execute_bindings
from decor2hl7.runtime.narrative import execute_narratives, narrative_language
from decor2hl7.runtime.render import emit as emit_prepared


def _binding_fragments(model: Mapping[str, Any], cda: Mapping[str, Any], mapping: Mapping[str, Any]) -> tuple[dict[str, Any], list[tuple[list[int] | None, int] | None]]:
    """Compile component-level fixtures which deliberately omit other contracts."""
    value: dict[str, Any] = {"expressions": {}}

    def expression(path: str, transform: Mapping[str, Any] | None) -> str:
        key = f"e{len(value['expressions'])}"
        value["expressions"][key] = {"field": path, "transform": transform}
        return key

    assignments, structures, alignments = compile_assignments(model, cda, mapping, expression)
    value.update(assignments=assignments, structures=structures, defaults=target_default_values(cda, mapping),
                 null_flavor=required_unmapped_null_flavor(mapping))
    return value, alignments


def prepare_bindings(model: Mapping[str, Any], cda: Mapping[str, Any], mapping: Mapping[str, Any]) -> BindingPlan:
    value, alignments = _binding_fragments(model, cda, mapping)
    fields = model.get("fields", {})
    return read_bindings(value, fields, expression_sources(value, fields), cda.get("targets", {}), alignments,
                         {name: channel for channel in ("values", "fallback_if_active")
                          for name in site_requirement_targets(cda, mapping, channels={channel})})


def prepare_tree(cda: Mapping[str, Any]) -> TreePlan:
    # Component tests deliberately exercise all supplied physical targets,
    # including values they assign directly, independent of mapping admission.
    targets = {name: {**target, "locations": []} for name, target in cda.get("targets", {}).items()}
    value, _ = compile_document(cda, set(targets), {"sections": {}, "links": []}, {})
    return read_tree(value, targets, cda.get("terminology_constraints", {}))


def prepare_narratives(model: Mapping[str, Any], cda: Mapping[str, Any], mapping: Mapping[str, Any]) -> NarrativePlan:
    value, alignments = _binding_fragments(model, cda, {**mapping, "fields": {}})
    fields = model.get("fields", {})

    def expression(path: str, transform: Mapping[str, Any] | None) -> str:
        key = f"e{len(value['expressions'])}"
        value["expressions"][key] = {"field": path, "transform": transform}
        return key

    narrative = narrative_rules(model, cda, mapping, set(cda.get("targets", {})), expression)
    sources = expression_sources(value, fields)
    bindings = read_bindings(value, fields, sources, cda.get("targets", {}), alignments, {})
    return read_narratives(narrative, sources,
                           {name: tuple(field.get("repeat_chain", [])) for name, field in fields.items()},
                           bindings.structures)


def emit(
    record: Mapping[str, Any],
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    mapping: Mapping[str, Any],
    site: Mapping[str, Any],
    *,
    document_version: int = 1,
    previous_document: Mapping[str, Any] | None = None,
    binding_plan: BindingPlan | None = None,
    tree_plan: TreePlan | None = None,
    narrative_plan: NarrativePlan | None = None,
    validation_evidence: dict[str, Any] | None = None,
) -> tuple[bytes, list[str]]:
    return emit_prepared(
        record, site,
        binding_plan=binding_plan if binding_plan is not None else prepare_bindings(model, cda, mapping),
        tree_plan=tree_plan if tree_plan is not None else prepare_tree(cda),
        narrative_plan=narrative_plan if narrative_plan is not None else prepare_narratives(model, cda, mapping),
        document_version=document_version, previous_document=previous_document, validation_evidence=validation_evidence,
    )


def build_assignments(
    record: Mapping[str, Any],
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    mapping: Mapping[str, Any],
    site: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    return execute_bindings(record, prepare_bindings(model, cda, mapping), site)


def build_section_narratives(
    record: Mapping[str, Any],
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    mapping: Mapping[str, Any],
    assignments: Mapping[str, Any],
    explicit_names: set[str],
    site: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    return execute_narratives(
        record, prepare_narratives(model, cda, mapping), assignments, explicit_names, narrative_language(site),
    )

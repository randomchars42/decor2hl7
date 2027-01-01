"""Prepare in-memory plans for focused construction and binding unit tests."""
from __future__ import annotations

from typing import Any, Mapping

from decor2hl7.lib.template import BindingPlan
from decor2hl7.specification.bindings import compile_bindings
from decor2hl7.runtime.bindings import execute_bindings
from decor2hl7.lib.template import NarrativePlan
from decor2hl7.specification.narrative import compile_narratives
from decor2hl7.runtime.narrative import execute_narratives, narrative_language
from decor2hl7.lib.template import TreePlan
from decor2hl7.specification.tree import compile_tree
from decor2hl7.runtime.render import emit as emit_prepared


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
        binding_plan=binding_plan if binding_plan is not None else compile_bindings(model, cda, mapping),
        tree_plan=tree_plan if tree_plan is not None else compile_tree(cda),
        narrative_plan=narrative_plan if narrative_plan is not None else compile_narratives(model, cda, mapping),
        document_version=document_version, previous_document=previous_document, validation_evidence=validation_evidence,
    )


def build_assignments(
    record: Mapping[str, Any],
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    mapping: Mapping[str, Any],
    site: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str]]:
    return execute_bindings(record, compile_bindings(model, cda, mapping), site)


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
        record, compile_narratives(model, cda, mapping), assignments, explicit_names, narrative_language(site),
    )

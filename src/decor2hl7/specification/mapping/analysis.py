"""Orchestrate mapping analysis and write the reviewed artifacts."""

from __future__ import annotations
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable, Mapping
from .audit import build_mapping_audit
from .review_report import render_mapping_details
from ..contracts import MappingAudit
from ...i18n import localized
from ...lib.io import write_json
from ..contracts import cda_target_name, mapping_rules
from .context_candidates import _mapping_candidates
from .admissibility import _mapping_admissibility


@localized
def cda_mapping_audit(
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    xml_paths: Iterable[Path],
    *,
    output_language: str = "en",
) -> tuple[dict[str, Any], MappingAudit, str]:
    """Return proposal, complete structured audit and evidence appendix."""
    paths = list(xml_paths)
    fields, details, groups, members = _mapping_candidates(model, cda, paths)
    proposal = _mapping_admissibility(model, cda, paths, fields, details, groups, members)
    audit = build_mapping_audit(model, cda, proposal, details, groups)
    appendix = render_mapping_details(model, cda, proposal, audit, output_language=output_language)
    return proposal, audit, appendix


def mapping_field_delta(
    baseline: Mapping[str, Any], current: Mapping[str, Any],
) -> dict[str, Any]:
    """Compare executable mappings across proposals or structured audits."""

    def mapped_fields(document: Mapping[str, Any]) -> set[str]:
        result: set[str] = set()
        fields = document.get("fields", {})
        for path, value in fields.items() if isinstance(fields, Mapping) else ():
            selected = (
                value.get("selected")
                if isinstance(value, Mapping) and "selected" in value
                else value
            )
            if selected is not None:
                result.add(str(path))
        return result

    baseline_fields = mapped_fields(baseline)
    current_fields = mapped_fields(current)
    preserved = sorted(baseline_fields & current_fields)
    lost = sorted(baseline_fields - current_fields)
    gained = sorted(current_fields - baseline_fields)
    return {
        "baseline": len(baseline_fields),
        "current": len(current_fields),
        "preserved": preserved,
        "lost": lost,
        "gained": gained,
    }


def _mapping_configuration_notes(
    proposal: Mapping[str, Any],
    audit: Mapping[str, Any],
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Describe configured evidence that an executable proposal actually uses."""
    selected_templates: dict[str, list[str]] = defaultdict(list)
    selected_fields: set[str] = set()
    targets = cda.get("targets", {})
    for field, selection in proposal.get("fields", {}).items():
        rules = mapping_rules(selection)
        if rules:
            selected_fields.add(str(field))
        for rule in rules:
            target = (
                targets.get(cda_target_name(rule), {})
                if isinstance(targets, Mapping) else {}
            )
            if isinstance(target, Mapping) and target.get("template_id"):
                selected_templates[str(target["template_id"])].append(str(field))
                anchor_name = str(target.get("occurrence_anchor") or "")
                anchor = (
                    targets.get(anchor_name, {})
                    if anchor_name and isinstance(targets, Mapping) else {}
                )
                if isinstance(anchor, Mapping) and anchor.get("template_id"):
                    selected_templates[str(anchor["template_id"])].append(
                        str(field)
                    )

    notes: list[dict[str, Any]] = []
    reviewed = cda.get("reviewed_extensions", [])
    extension_templates = sorted({
        str(extension.get("template_id"))
        for extension in reviewed if isinstance(extension, Mapping)
        and extension.get("template_id") in selected_templates
    })
    if extension_templates:
        fields = sorted({
            field for template in extension_templates
            for field in selected_templates[template]
        })
        notes.append({
            "generated": True,
            "source": "config/cda-extensions.json",
            "note": (
                "Uses reviewed CDA profile-overlay configuration for "
                f"{len(extension_templates)} template(s) in {len(fields)} mapped field(s)."
            ),
            "templates": extension_templates,
            "fields": fields,
        })

    selected_evidence = " ".join(
        str(detail.get("primary") or "")
        for field, detail in audit.get("fields", {}).items()
        if str(field) in selected_fields
        and isinstance(detail, Mapping)
        and detail.get("selected")
    )
    configured_rules = model.get("meta", {}).get("configured_source_rules", [])
    for rule in configured_rules if isinstance(configured_rules, list) else ():
        if not isinstance(rule, Mapping):
            continue
        identifiers = {
            str(rule.get("requested_id") or ""),
            str(rule.get("resolved_id") or ""),
        } - {""}
        template_use = identifiers & set(selected_templates)
        evidence_use = any(identifier in selected_evidence for identifier in identifiers)
        if not template_use and not evidence_use:
            continue
        rule_name = str(rule.get("rule") or "configured source rule")
        notes.append({
            "generated": True,
            "source": "config/sources.json",
            "note": f"Uses {rule_name} while resolving mapping evidence.",
            "artifact": str(rule.get("request_key") or ""),
        })
    return notes


def _revisionless_target_key(target: Mapping[str, Any]) -> str:
    """Return the stable owner identity of one compiled ART-DECOR slot."""
    template_id = str(target.get("template_id") or "")
    element_id = str(target.get("element_id") or "")
    path = str(target.get("path") or "")
    if not template_id or not (element_id or path):
        return ""
    return "|".join((
        template_id,
        f"ID:{element_id}" if element_id else "ID:",
        f"PATH:{path}" if path else "PATH:",
    ))


def mapping_target_identities(
    cda: Mapping[str, Any], mapping: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Record owner identities for every target reference in a mapping.

    Human-readable CDA target names are useful review labels but can change
    when a template revision is recompiled.  The exact and revisionless owner
    keys expose exact owner provenance for review.
    """
    targets = cda.get("targets", {})
    result: dict[str, dict[str, Any]] = {}

    def remember(configured: Any, physical_hint: Any = None) -> None:
        name = str(configured or "")
        physical = str(physical_hint or name)
        target = targets.get(physical, {})
        if not name or not isinstance(target, Mapping) or not target:
            return
        identity = {
            "cda_target": physical,
            "source_key": str(target.get("source_key") or ""),
            "revisionless_source_key": _revisionless_target_key(target),
            "template_id": str(target.get("template_id") or ""),
            "template_effective_date": str(
                target.get("template_effective_date") or ""
            ),
            "element_id": str(target.get("element_id") or ""),
            "path": str(target.get("path") or ""),
        }
        previous = result.get(name)
        if previous is not None and previous != identity:
            raise ValueError(
                f"mapping target {name!r} resolves to multiple owner identities"
            )
        result[name] = identity

    for selection in mapping.get("fields", {}).values():
        for rule in mapping_rules(selection):
            remember(rule.get("target"), rule.get("cda_target"))
    narratives = mapping.get("narratives", {})
    if isinstance(narratives, Mapping):
        for name in narratives:
            remember(name)
    structures = mapping.get("structures", {})
    structure_items = (
        structures.values() if isinstance(structures, Mapping) else structures
        if isinstance(structures, list) else []
    )
    for structure in structure_items:
        if not isinstance(structure, Mapping):
            continue
        for key in ("target", "discriminator"):
            if structure.get(key):
                remember(structure[key], structure.get("cda_target"))
        for branch in structure.get("branches", []):
            if not isinstance(branch, Mapping):
                continue
            for key in ("target", "discriminator"):
                if branch.get(key):
                    remember(branch[key], branch.get("cda_target"))
            constants = branch.get("constants", {})
            if isinstance(constants, Mapping):
                for name in constants:
                    remember(name)
        constants = structure.get("constants", {})
        if isinstance(constants, Mapping):
            for name in constants:
                remember(name)
    for name in mapping.get("target_defaults", {}):
        remember(name)
    for name in mapping.get("site_requirements", {}):
        remember(name)
    return dict(sorted(result.items()))


@localized
def write_cda_mapping(
    xml_paths: Iterable[Path],
    model_dir: Path,
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    *,
    output_language: str = "en",
) -> dict[str, Any]:
    """Write the ART-DECOR/model-to-CDA proposal without inspecting CSV input."""
    cda_proposal, audit, cda_details = cda_mapping_audit(
        model, cda, xml_paths, output_language=output_language
    )
    cda_proposal["target_identities"] = mapping_target_identities(
        cda, cda_proposal
    )
    cda_proposal["configuration_notes"] = _mapping_configuration_notes(
        cda_proposal, audit, model, cda
    )
    write_json(model_dir / "cda-mapping.proposed.json", cda_proposal)
    write_json(model_dir / "mapping-audit.json", audit)
    (model_dir / "cda-mapping-details.md").write_text(cda_details, encoding="utf-8")
    from .reports import (
        render_cda_mapping_extended_trees_markdown,
        render_cda_mapping_markdown, render_cda_mapping_trees_markdown,
        write_readable_cda,
    )
    cda_report = render_cda_mapping_markdown(
        model, cda, cda_proposal, audit,
        output_language=output_language,
    )
    (model_dir / "cda-mapping.proposed.md").write_text(
        cda_report, encoding="utf-8"
    )
    tree_report = render_cda_mapping_trees_markdown(
        model, cda, cda_proposal, audit,
        output_language=output_language,
    )
    (model_dir / "cda-mapping-trees.md").write_text(
        tree_report, encoding="utf-8"
    )
    extended_tree_report = render_cda_mapping_extended_trees_markdown(
        model, cda, cda_proposal, audit,
        output_language=output_language,
    )
    (model_dir / "cda-mapping-trees-extended.md").write_text(
        extended_tree_report, encoding="utf-8"
    )
    write_readable_cda(
        model_dir, cda, audit, output_language=output_language
    )
    return cda_proposal

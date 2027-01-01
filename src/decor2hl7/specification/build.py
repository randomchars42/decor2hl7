"""Compile the selected dataset, CDA rules and mapping evidence."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Mapping

from ..artifact_config import require_path
from .bundle import cda_mapping_path
from ..cli_support import workspace_root
from ..i18n import message as _msg
from ..ui import out as _out, say as _say
from ..workspace import (
    load_json, load_settings, release_spec_dir, selected_release, selected_transaction,
    transaction_model_dir, transaction_spec_dir, write_json,
)


def _compiler_inputs(root: Path) -> dict[str, Any]:
    from .compile.artifacts import compiler_inputs

    release = selected_release(root)
    transaction = selected_transaction(root)
    release_dir = release_spec_dir(root, release)
    tx_dir = transaction_spec_dir(root, release, transaction)
    require_path(tx_dir / "transaction.xml", "run `decor2hl7 fetch` first")
    return dict(compiler_inputs(release_dir, tx_dir))


def cmd_build(args: argparse.Namespace) -> int:
    from .compile.artifacts import (
        configured_source_rules,
        selected_closure_template_revisions,
        selected_closure_templates,
        write_build_diagnostics,
    )
    from .compile.code_mapping import write_code_mapping
    from .compile.cda import write_cda_model
    from .compile.core import core_paths
    from .mapping.analysis import write_cda_mapping
    from .compile.transaction import write_transaction_model

    root = workspace_root(args)
    settings = load_settings(root)
    release = selected_release(root)
    transaction = selected_transaction(root)
    inputs = _compiler_inputs(root)
    model_dir = transaction_model_dir(root, release, transaction)
    model_dir.mkdir(parents=True, exist_ok=True)
    model = write_transaction_model(
        inputs["transaction_source"],
        inputs["transaction_analysis"],
        inputs["model_resources"],
        inputs["terminology_resources"],
        model_dir,
        model_extensions=settings.get("model_extensions"),
    )
    model.setdefault("meta", {})["configured_source_rules"] = (
        configured_source_rules(inputs)
    )
    unavailable = list(inputs.get("unavailable_artifacts", []))
    crawl_degraded = list(inputs.get("crawl_degraded_artifacts", unavailable))
    model.setdefault("meta", {})["artifact_closure"] = {
        "crawl_degraded": bool(crawl_degraded),
        "crawl_degraded_artifacts": [
            str(item.get("request_key") or "artifact")
            for item in crawl_degraded
        ],
        "unavailable_artifacts": [
            str(item.get("request_key") or "artifact") for item in unavailable
        ],
    }
    write_json(model_dir / "model.json", model)
    code_mapping = write_code_mapping(
        model_dir, model, output_language=args.output_language
    )
    cda = write_cda_model(
        inputs["templates"], model_dir, model,
        core_definition_paths=core_paths(release_spec_dir(root, release)),
        cda_extensions=inputs.get("cda_extensions", []),
        strict_specializations=bool(
            getattr(args, "strict_specializations", False)
        ),
    )
    from .conformance import build_conformance_artifacts
    conformance = build_conformance_artifacts(
        release_spec_dir(root, release), model_dir, inputs, release, transaction,
        selected_closure_templates(cda),
        selected_closure_template_revisions(cda),
        output_language=args.output_language,
    )
    from .compile.schematron import attach_constraints
    if any(
        stage.get("phase") == "template-schematron-generation"
        and stage.get("status") == "passed"
        for stage in conformance.get("stages", [])
    ):
        attach_constraints(cda, model_dir / "conformance-validation" / "include")
    else:
        cda["datatype_constraints"] = {
            "version": 1,
            "source": "generated-datatype-schematron",
            "status": "unavailable",
            "rules": {},
        }
        cda["schematron_evidence"] = {
            "source": "generated-template-schematron",
            "constraints": 0,
            "matched": 0,
            "kinds": {},
            "status": "unavailable",
            "datatype_cooccurrence": {
                "source": "generated-datatype-schematron",
                "status": "unavailable",
            },
        }
    cda_mapping = write_cda_mapping(
        inputs["mapping_evidence"], model_dir, model, cda,
        output_language=args.output_language,
    )
    diagnostics = write_build_diagnostics(
        model_dir, inputs, cda, model,
        output_language=args.output_language,
    )
    model["meta"]["artifact_closure"].update({
        "degraded": diagnostics["status"] == "degraded",
        "build_degraded": [
            str(item.get("request_key") or "artifact")
            for item in diagnostics.get("build_degraded", [])
        ],
    })
    write_json(model_dir / "model.json", model)
    _say(f"model: {len(model['fields'])} datapoints, {len(model['groups'])} groups")
    _say(f"{_msg('ui.code_mapping_defaults')} {sum((len(values) for values in code_mapping['fields'].values()))} {_msg('ui.aliases_across')} {len(code_mapping['fields'])} {_msg('ui.coded_fields')}")
    _say(
        f"CDA: {cda['stats']['reachable_templates']} {_msg('ui.reachable_templates')}, {cda['stats']['targets']} {_msg('ui.physical_named_targets')}, {cda['stats'].get('datapoints', 0)} {_msg('ui.logical_mapped_datapoints')}"
    )
    constraint_diagnostics = list(cda.get("constraint_diagnostics", []))
    specialization_diagnostics = [
        row for row in constraint_diagnostics
        if row.get("code") == "spec-constraint-weakening"
    ]
    if specialization_diagnostics:
        _say(
            f"{_msg('ui.warning')} {len(specialization_diagnostics)} CDA SPEC constraint weakening(s); explicit child constraints were used; see {model_dir / 'build-diagnostics.md'}"
        )
    other_diagnostics = [
        row for row in constraint_diagnostics
        if row.get("code") != "spec-constraint-weakening"
    ]
    if other_diagnostics:
        error_count = sum(
            str(row.get("severity") or "").casefold() in {"fatal", "error"}
            for row in other_diagnostics
        )
        _say(
            f"{_msg('ui.warning')} {len(other_diagnostics)} owner-rule diagnostic(s), {error_count} error-level; see {model_dir / 'build-diagnostics.md'}"
        )
    audit_path = model_dir / "mapping-audit.json"
    if audit_path.is_file():
        accepted_path = cda_mapping_path(root, release, transaction)
        _report_coverage(
            model,
            cda,
            load_json(audit_path),
            cda_mapping,
            load_json(accepted_path) if accepted_path.is_file() else None,
        )
    if diagnostics["status"] == "degraded":
        summary = diagnostics["summary"]
        _say(
            f"{_msg('ui.warning')} degraded build: {summary['build_degraded']} degraded artifacts affect this build, {summary['crawl_degraded']} degraded artifacts in the crawl, {summary['unresolved_templates']} unresolved CDA references; see {model_dir / 'build-diagnostics.md'}"
        )
    validation_summary = conformance.get("summary", {})
    _say(
        f"conformance validation (report-only, {str(conformance.get('status')).upper()}): "
        f"{validation_summary.get('error', 0)} errors, "
        f"{validation_summary.get('warning', 0)} warnings; "
        f"see {model_dir / 'conformance-validation' / 'build-conformance.md'}"
    )
    if getattr(args, "fail_on_degraded", False) and diagnostics.get("build_degraded"):
        _say(
            f"{_msg('ui.error')} --fail-on-degraded rejected the degraded build: {diagnostics['summary']['build_degraded']} degraded artifacts affect this build"
        )
        return 2
    return 0


def _report_coverage(
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    audit: Mapping[str, Any],
    current: Mapping[str, Any],
    baseline: Mapping[str, Any] | None = None,
) -> None:
    from .mapping.reports import coverage_headline_counts, format_coverage_headline

    if baseline is not None:
        _say(
            "coverage  baseline: "
            + format_coverage_headline(
                coverage_headline_counts(model, cda, baseline, audit),
                markdown=False,
            )
        )
    _say(
        "coverage  current:  "
        + format_coverage_headline(
            coverage_headline_counts(model, cda, current, audit),
            markdown=False,
        )
    )


def _verify_compiled_sources(
    root: Path, cda: Mapping[str, Any],
) -> tuple[list[str], dict[str, Any] | None]:
    """Run setup-time source checks without importing them into runtime validation."""
    from .compile.parity import (
        declared_endpoint_parity,
        endpoint_parity_errors,
        verify_compiled_against_artdecor,
    )
    from .compile.artifacts import selected_closure_templates

    try:
        inputs = _compiler_inputs(root)
        template_paths = inputs["templates"]
        errors = verify_compiled_against_artdecor(cda, template_paths)
        parity = declared_endpoint_parity(
            template_paths, cda, selected_closure_templates(cda)
        )
        errors.extend(endpoint_parity_errors(parity))
        return errors, parity
    except ValueError as error:
        return [str(error)], None


def _print_source_parity(parity: Mapping[str, Any] | None) -> None:
    if parity is None:
        _out((_msg('ui.cda_source_endpoint_parity_unavailable')))
        return
    _out(
        f"CDA source endpoint parity: {parity.get('compiled', 0)}/{parity.get('declared', 0)} compiled; {len(parity.get('fixed_structural_attributes', []))} {_msg('ui.fixed_structural')}; {len(parity.get('reviewed_branch_replacements', []))} {_msg('ui.reviewed_replacements')}; {len(parity.get('unexpected_missing', []))} {_msg('ui.unexpected_missing')}"
    )

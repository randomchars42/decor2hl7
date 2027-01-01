"""Workspace-facing authored CDA mapping tests.

The mapping fixture contains independent normalized records. Verification uses
the runtime construction CLI in a disposable directory with no operational state.
"""

from __future__ import annotations

from ..scenario import case_filename_key
from ...lib.io import json_digest

import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Mapping

from ...i18n import message as _msg, localized
from ..narrative import narrative_source_rules, narrative_blocks
from ...lib.io import load_json, write_json


def _selected_target_names(cda_mapping: Mapping[str, Any]) -> set[str]:
    from ..bindings import structure_rules
    from ..contracts import cda_target_name, mapping_rules

    names = {
        cda_target_name(rule)
        for selected in cda_mapping.get("fields", {}).values()
        for rule in mapping_rules(selected)
    }
    for structure in structure_rules(cda_mapping):
        if structure.get("target"):
            names.add(str(structure["target"]))
        for branch in structure.get("branches", []):
            if not isinstance(branch, Mapping):
                continue
            if branch.get("target"):
                names.add(cda_target_name(branch))
            constants = branch.get("constants", {})
            if isinstance(constants, Mapping):
                names.update(str(name) for name in constants)
    return names


def setup_fixture(
    test_dir: Path, release: Mapping[str, Any], transaction: Mapping[str, Any],
    model: Mapping[str, Any], cda: Mapping[str, Any], cda_mapping: Mapping[str, Any],
    *, scenario_dir: Path, force: bool = False,
) -> dict[str, Any]:
    """Prepare a mapping-only fixture: normalized records, construction policy and expectations."""
    from ...lib.records import field_value
    from ...lib.occurrences import present
    from ..scenario import read_authored_scenario

    identity, scenario, records, site = read_authored_scenario(scenario_dir, release, transaction)
    # Stage 1 consumes construction policy only, never source configuration.
    construction = {key: site[key] for key in ("timezone", "organization", "identifiers", "null_flavor", "values") if key in site}
    fields = model.get("fields", {})
    expected_cfg = scenario["expected"]
    expected_cases = expected_cfg["cases"]
    scenario_meta = {"name": scenario["name"], "source": str(scenario_dir.resolve()),
                     "sha256": json_digest({"scenario": scenario, "records": records, "site": construction})}
    all_mapped = set(path for path, selected in cda_mapping.get("fields", {}).items() if selected is not None)
    all_mapped.update(narrative_source_rules(cda_mapping))
    coverage = expected_cfg.get("coverage", "all-mapped")
    if coverage == "all-mapped":
        mapped = all_mapped
    elif isinstance(coverage, Mapping) and isinstance(coverage.get("all_mapped_except"), list):
        excluded = set(coverage["all_mapped_except"])
        if excluded - all_mapped:
            raise ValueError("scenario coverage excludes unknown mapped fields")
        mapped = all_mapped - excluded
    elif isinstance(coverage, list) and set(coverage) <= all_mapped:
        mapped = set(coverage)
    else:
        raise ValueError("invalid scenario coverage")
    case_fields = expected_cfg.get("case_fields", {})
    for expectation in case_fields.values():
        for key in ("present", "absent"):
            if set(expectation.get(key, [])) - fields.keys():
                raise ValueError("scenario references unknown field")
    represented = sorted(path for path, field in fields.items()
                       if any(present(field_value(record, path, field)) for record in records))
    expected = {"version": 1, "release": release["key"], "transaction": identity["transaction"],
                "model_sha256": json_digest(model), "cda_sha256": json_digest(cda),
                "cda_mapping_sha256": json_digest(cda_mapping), "cases": expected_cases,
                "expected_documents": expected_cfg.get("documents", len(expected_cases)),
                "represented_fields": represented, "mapped_fields": sorted(mapped), "case_fields": case_fields,
                "unmapped_fields": sorted(set(fields) - all_mapped), "limitations": expected_cfg.get("limitations", [])}
    expected["scenario"] = scenario_meta
    managed = [test_dir / name for name in ("records.json", "site.json", "expected.json")]
    resolved = test_dir.resolve()
    if resolved in {Path(resolved.anchor), Path.home().resolve()}:
        raise ValueError(f"unsafe mapping fixture directory: {resolved}")
    if any(path.is_dir() for path in managed):
        raise ValueError("mapping fixture paths must be files")
    if not force and any(path.exists() or path.is_symlink() for path in managed):
        raise ValueError(f"test fixture already exists: {test_dir}; pass --force to replace it")
    write_json(test_dir / "records.json", {**identity, "records": records}, bom=True)
    write_json(test_dir / "site.json", construction, bom=True)
    write_json(test_dir / "expected.json", expected)
    return expected


def _case_field_expectation_errors(
    key: str, fields: set[str], expectation: Mapping[str, Any],
) -> list[str]:
    errors: list[str] = []
    for path in expectation.get("present", []):
        if str(path) not in fields:
            errors.append(f"{key}: expected model field {path} to be present")
    for path in expectation.get("absent", []):
        if str(path) in fields:
            errors.append(f"{key}: expected model field {path} to be absent")
    return errors


def _case_template_expectation_errors(
    key: str, payload: bytes, expectation: Mapping[str, Any],
) -> list[str]:
    root = ET.fromstring(payload)
    template_ids = {
        str(node.get("root"))
        for node in root.iter("{urn:hl7-org:v3}templateId")
        if node.get("root")
    }
    errors: list[str] = []
    for identity in expectation.get("present_templates", []):
        if str(identity) not in template_ids:
            errors.append(f"{key}: expected CDA template {identity} to be present")
    for identity in expectation.get("absent_templates", []):
        if str(identity) in template_ids:
            errors.append(f"{key}: expected CDA template {identity} to be absent")
    return errors


def _stage_cli(stage: str, root: Path | None, language: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run a stage's actual CLI in a separate process of this installation."""
    return subprocess.run(
        [sys.executable, "-m", f"decor2hl7.{stage}.cli",
         *(["--root", str(root)] if root is not None else []), "--output-language", language, *arguments],
        check=False, capture_output=True, encoding="utf-8", errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
    )


@localized
def run_fixture(
    root: Path,
    mapping_path: Path,
    test_dir: Path,
    out_dir: Path,
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    cda_mapping: Mapping[str, Any],
    *,
    output_language: str = "en",
) -> tuple[dict[str, Any], int]:
    """Compile the fixture, run the runtime CLI, and check its actual evidence."""
    from ..bindings import target_default_values

    expected = load_json(test_dir / "expected.json")
    mapping_digest = json_digest(cda_mapping)
    errors: list[str] = []
    summary = {"records": 0, "errors": 0, "warnings": 0}
    out_dir.mkdir(parents=True, exist_ok=True)
    documents: list[str] = []
    render_warnings: dict[str, list[str]] = {}
    exercised: set[str] = set()
    assigned_targets: set[str] = set()

    with tempfile.TemporaryDirectory(prefix="decor2hl7-mapping-test-") as tmp:
        runtime_root = Path(tmp)
        diagnostic = runtime_root / "diagnostic"
        report = diagnostic / "transformation.json"
        template_dir = runtime_root / "compiled"
        prepared = _stage_cli(
            "specification", root, output_language, "compile-template",
            "--output", str(template_dir), "--cda-mapping", str(mapping_path),
        )
        if prepared.returncode:
            errors.append(prepared.stderr.strip() or prepared.stdout.strip() or f"compile-template exited {prepared.returncode}")
        elif json_digest(load_json(mapping_path)) != mapping_digest:
            errors.append(_msg("ui.fixture_mapping_changed_during_test"))
        else:
            transformed = _stage_cli(
                "runtime", None, output_language, "construct", "--template-dir", str(template_dir),
                "--records", str(test_dir / "records.json"), "--site-config", str(test_dir / "site.json"),
                "--output", str(diagnostic),
            )
            if not report.is_file():
                errors.append(transformed.stderr.strip() or transformed.stdout.strip() or f"construct exited {transformed.returncode} without a report")
            else:
                evidence = load_json(report)
                records = evidence["records"]
                checked = _stage_cli(
                    "specification", root, output_language, "validate-transformation", str(report),
                )
                validation_rows: dict[str, Any] = {}
                try:
                    validation = json.loads(checked.stdout)
                    summary = validation["summary"]
                    validation_rows = {row["key"]: row for row in validation["records"]}
                except (ValueError, KeyError, TypeError):
                    errors.append(checked.stderr.strip() or checked.stdout.strip() or _msg("ui.validation_report_invalid"))
                if checked.returncode:
                    errors.append(_msg("ui.fixture_validation_failed", status=checked.returncode))
                actual_cases = [row["key"] for row in records]
                expected_cases = [str(item) for item in expected.get("cases", [])]
                if actual_cases != expected_cases:
                    errors.append(f"expected cases {expected_cases!r}, constructed from {actual_cases!r}")
                if transformed.returncode:
                    errors.append(_msg("ui.fixture_runtime_failed", status=transformed.returncode))
                if not summary["errors"] and actual_cases == expected_cases and validation_rows:
                    for row in records:
                        key = row["key"]
                        raw_expectation = expected.get("case_fields", {}).get(key, {})
                        expectation = raw_expectation if isinstance(raw_expectation, Mapping) else {}
                        present_fields = set(row["present_fields"])
                        errors.extend(_case_field_expectation_errors(key, present_fields, expectation))
                        exercised.update(present_fields)
                        assigned_targets.update(row.get("assigned_targets", []))
                        if row["status"] != "emitted":
                            errors.append(f"{key}: {row.get('error', row['status'])}")
                            continue
                        payload = Path(row["document"]).read_bytes()
                        errors.extend(_case_template_expectation_errors(key, payload, expectation))
                        filename = f"{case_filename_key(key)}.xml"
                        (out_dir / filename).write_bytes(payload)
                        documents.append(filename)
                        checked_row = validation_rows[key]
                        errors.extend(f"{key}: {message}" for message in checked_row["cda_errors"])
                        render_warnings[key] = [*row["render_warnings"], *checked_row["cda_warnings"]]
                else:
                    for row in records:
                        errors.extend(
                            f"{row['key']}: {problem.get('message', problem)}"
                            for problem in validation_rows.get(row["key"], {}).get("dataset", row["validation"]) if problem.get("severity") == "error"
                        )

    expected_count = int(expected.get("expected_documents") or 0)
    if len(documents) != expected_count:
        errors.append(
            f"expected {expected_count} CDA document(s), generated {len(documents)}"
        )
    missing_exercise = sorted(set(expected.get("mapped_fields", [])) - exercised)
    if missing_exercise:
        errors.append(
            f"{len(missing_exercise)} mapped field(s) were not exercised by fixture input"
        )
    selected_target_names = _selected_target_names(cda_mapping)
    selected_target_names.update(
        str(block.get("section_target") or "")
        for block in narrative_blocks(cda_mapping)
        if block.get("section_target")
    )
    configured_defaults = set(target_default_values(cda, cda_mapping))
    selected_target_names.update(configured_defaults)
    unassigned_targets = sorted(
        selected_target_names - assigned_targets - configured_defaults
    )
    test_warnings = [item for values in render_warnings.values() for item in values]
    if expected.get("cda_mapping_sha256") != mapping_digest:
        test_warnings.append(
            "The CDA mapping changed after setup-test; this run exercised the current mapping. "
            "Rerun setup-test --force to refresh fixture provenance."
        )
    if unassigned_targets:
        fixture_kind = "authored scenario set"
        test_warnings.append(
            f"{len(unassigned_targets)} selected target branch(es) were not assigned in this "
            f"{fixture_kind}: "
            + ", ".join(unassigned_targets)
        )

    result = {
        "version": 1,
        "status": "PASS" if not errors and summary["errors"] == 0 else "FAIL",
        "documents": documents,
        "input_summary": summary,
        "configuration_errors": errors,
        "render_warnings": render_warnings,
        "test_warnings": test_warnings,
        "coverage": {
            "represented_fields": len(expected.get("represented_fields", [])),
            "mapped_fields": len(expected.get("mapped_fields", [])),
            "exercised_fields": len(exercised),
            "mapped_fields_not_exercised": missing_exercise,
            "selected_targets": len(selected_target_names),
            "assigned_targets": len(assigned_targets),
            "configured_target_defaults": sorted(configured_defaults),
            "selected_targets_not_assigned": unassigned_targets,
        },
        "provenance": {
            "model_sha256": json_digest(model),
            "cda_sha256": json_digest(cda),
            "cda_mapping_sha256": mapping_digest,
            "fixture_cda_mapping_sha256": expected.get("cda_mapping_sha256"),
        },
    }
    if isinstance(expected.get("scenario"), Mapping):
        result["scenario"] = dict(expected["scenario"])
    write_json(out_dir / "results.json", result)
    lines = [(_msg('markdown.cda_mapping_test')), "", f"**{result['status']}**", ""]
    if isinstance(expected.get("scenario"), Mapping):
        lines.append(f"- {_msg('markdown.authored_scenario_set')} {expected['scenario'].get('name')}")
    lines.extend([
        f"- {_msg('markdown.generated_documents')} {len(documents)}/{expected_count}",
        f"- {_msg('markdown.model_fields_represented_in_records')} {len(expected.get('represented_fields', []))}",
        f"- {_msg('markdown.cda_mapped_fields')} {len(expected.get('mapped_fields', []))}",
        f"- {_msg('markdown.fields_exercised_in_construction')} {len(exercised)}", "",
    ])
    if errors:
        lines.extend([(_msg('markdown.errors')), ""] + [f"- {item}" for item in errors] + [""])
    if test_warnings:
        lines.extend([(_msg('markdown.warnings')), ""] + [f"- {item}" for item in test_warnings] + [""])
    lines.extend([
        (_msg('markdown.scope')), "",
        (_msg('markdown.mapping_test_construction_only')),
        (_msg('markdown.it_does_not_write_production_state_and_never')), "",
    ])
    (out_dir / "results.md").write_text(
        ("\n".join(lines)),
        encoding="utf-8",
    )
    return result, 0 if result["status"] == "PASS" else 1

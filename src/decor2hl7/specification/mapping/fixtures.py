"""Workspace-facing synthetic and authored CDA mapping tests.

The mapping fixture contains independent normalized records. Verification uses
the runtime construction CLI in a disposable directory with no operational state.
"""

from __future__ import annotations

from ..scenario import case_filename_key
from ...lib.io import json_digest

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterable, Mapping

from ...lib.domain import accepted_values
from ...i18n import message as _msg, localized
from ...lib.template import ValueRepresentationKind
from ..narrative import narrative_blocks, narrative_source_rules
from ...lib.io import load_json, write_json


def _bounded_text(field: Mapping[str, Any], value: str) -> str:
    minimum = int(field.get("min_length") or 0)
    maximum = field.get("max_length")
    if len(value) < minimum:
        value += "x" * (minimum - len(value))
    if maximum is not None:
        value = value[: int(maximum)]
    return value


def synthetic_value(path: str, field: Mapping[str, Any], occurrence: int = 0) -> str:
    """Return a deterministic, parseable value for one model field."""
    kind = str(field.get("type") or "text")
    values = accepted_values(field)
    if values:
        keys = list(values)
        # Repeated terminology fields exercise more than the first member.
        return str(keys[occurrence % len(keys)])
    if kind == "datetime":
        precision = str(field.get("precision") or "")
        return "2026-01-15" if precision == "YMD" else "2026-01-15T10:00:00+01:00"
    if kind == "date":
        return "2026-01-15"
    if kind == "boolean":
        return "true" if occurrence == 0 else "false"
    if kind in {"integer", "count", "ordinal"}:
        low = field.get("min_value")
        high = field.get("max_value")
        # Repeating numeric fields should exercise distinct legal values.  In
        # particular this prevents the generated fixture from manufacturing
        # several occurrences of an order/sequence discriminator with the
        # same value while remaining entirely model- and bound-driven.
        number = (int(low) if low is not None else 1) + occurrence
        if high is not None:
            number = min(number, int(high))
        return str(number)
    if kind in {"quantity", "decimal", "duration"}:
        low = field.get("min_value")
        high = field.get("max_value")
        decimal_number = float(low) if low is not None else 1.0
        if high is not None:
            decimal_number = min(decimal_number, float(high))
        return str(
            int(decimal_number)
            if decimal_number.is_integer()
            else decimal_number
        )
    if kind == "code":
        # An unbound code remains target-neutral during normalization. A
        # reviewed CDA transform may later choose a target representation.
        return "SYNTHETIC"
    prefix = "TEST-ID" if kind == "identifier" else "Synthetic"
    return _bounded_text(field, f"{prefix}-{hashlib.sha1(path.encode()).hexdigest()[:10]}")


def _replace_managed_fixture(
    test_dir: Path, managed: Iterable[Path], *, force: bool,
) -> None:
    existing = [path for path in managed if path.exists()]
    if existing and not force:
        raise ValueError(
            f"test fixture already exists: {test_dir}; pass --force to replace "
            "fixture input/config"
        )
    if not force:
        return
    resolved = test_dir.resolve()
    if resolved == Path(resolved.anchor) or resolved == Path.home().resolve():
        raise ValueError(f"refusing to replace an unsafe test fixture path: {resolved}")
    expected_path = test_dir / "expected.json"
    generated_directories = [
        path for path in existing if path.name in {"input", "config"}
    ]
    if generated_directories:
        try:
            contract = load_json(expected_path)
        except (OSError, ValueError, json.JSONDecodeError):
            contract = {}
        if not isinstance(contract, Mapping):
            contract = {}
        if not (
            contract.get("version") == 1
            and isinstance(contract.get("transaction"), Mapping)
            and isinstance(contract.get("generated_fields"), list)
        ):
            raise ValueError(
                f"refusing to replace input/config without a decor2hl7 "
                f"fixture contract at {expected_path}"
            )
    for path in existing:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)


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


def _mapping_roots(
    cda: Mapping[str, Any], cda_mapping: Mapping[str, Any]
) -> dict[str, str]:
    roots: dict[str, str] = {}
    names = _selected_target_names(cda_mapping)
    for name in names:
        target = cda.get("targets", {}).get(name, {})
        fixed = target.get("fixed", {})
        representation = target.get("value_representation", {})
        if (
            isinstance(representation, Mapping)
            and representation.get("kind") == ValueRepresentationKind.IDENTIFIER.value
            and not (
            isinstance(fixed, Mapping) and fixed.get("root")
            )
        ):
            roots[name] = "1.2.276.0.76.999.1"
    return roots


def synthetic_site(
    release: Mapping[str, Any], cda: Mapping[str, Any], cda_mapping: Mapping[str, Any]
) -> dict[str, Any]:
    return {
        "version": 1,
        "release": release.get("key"),
        "timezone": "Europe/Berlin",
        "organization": {
            "name": "decor2hl7 synthetic mapping test",
            "oid": "1.2.276.0.76.999.1",
        },
        "identifiers": {
            "document_root": "1.2.276.0.76.999.1.1",
            "patient_root": "1.2.276.0.76.999.1.2",
            "encounter_root": "1.2.276.0.76.999.1.3",
            "roots": _mapping_roots(cda, cda_mapping),
        },
        "null_flavor": {"missing_required": "NI"},
        "input": {
            "join_column": "case_id",
            "case_source": "cases",
            "encoding": "utf-8-sig",
            "delimiter": ",",
            "decimal_separator": ".",
            "empty_is_null": True,
            "null_values": ["NULL", "NA", "N/A"],
            "unit_aliases": {},
            "sources": {},
        },
        "cda": {"values": {}, "fallback_if_active": {}},
        "transport": {
            "adapter": "http-post", "url": None, "timeout": 60, "headers": {},
        },
    }


def setup_fixture(
    test_dir: Path, release: Mapping[str, Any], transaction: Mapping[str, Any],
    model: Mapping[str, Any], cda: Mapping[str, Any], cda_mapping: Mapping[str, Any],
    *, force: bool = False, scenario_dir: Path | None = None,
) -> dict[str, Any]:
    """Prepare a mapping-only fixture: normalized records, construction policy and expectations."""
    from ...lib.contracts import normalized_record
    from ...lib.input_values import normalize_value
    from ...lib.records import _complete_missing_required_values, _ensure_occurrence, field_value
    from ...lib.occurrences import present

    identity = {"release": {key: release[key] for key in ("key", "date")},
                "transaction": {key: transaction[key] for key in ("key", "id", "effective_date")}}
    fields = model.get("fields", {})
    site = synthetic_site(release, cda, cda_mapping)
    site.pop("input")
    site.pop("transport")
    scenario_meta: dict[str, Any] | None = None
    if scenario_dir:
        scenario = load_json(scenario_dir / "scenario.json")
        source = load_json(scenario_dir / "records.json")
        if any(source.get(key) != value for key, value in identity.items()) or scenario.get("release") != release["key"] or scenario.get("transaction") != identity["transaction"]:
            raise ValueError("scenario identity mismatch")
        if not isinstance(source.get("records"), list) or not source["records"]:
            raise ValueError("scenario requires explicit normalized records")
        records = [normalized_record(record) for record in source["records"]]
        expected_cfg = scenario["expected"]
        expected_cases = expected_cfg["cases"]
        if [record["key"] for record in records] != expected_cases or len(set(expected_cases)) != len(expected_cases):
            raise ValueError("scenario normalized records do not match expected cases")
        site["cda"].update(scenario.get("site", {}).get("cda", {}))
        scenario_meta = {"name": scenario["name"], "source": str(scenario_dir.resolve()),
                         "sha256": json_digest({"scenario": scenario, "records": source})}
    else:
        site["input"] = {}
        record: dict[str, Any] = {"key": "TEST-1", "values": {}, "instances": {}, "problems": []}
        by_chain: dict[tuple[str, ...], list[str]] = {}
        for path, field in fields.items():
            by_chain.setdefault(tuple(field.get("repeat_chain", [])), []).append(path)
        for chain, paths in sorted(by_chain.items()):
            num = max([2, *[min(4, len(accepted_values(fields[path]))) for path in paths]]) if chain else 1
            for index in range(num):
                values = (_ensure_occurrence(record["instances"], list(chain),
                          [f"{depth + 1}-{index + 1}" for depth in range(len(chain))], "fixture", index + 1)["values"]
                          if chain else record["values"])
                for path in paths:
                    try:
                        values[path] = normalize_value(synthetic_value(path, fields[path], index), fields[path], {}, site)
                    except ValueError as error:
                        record["problems"].append({"severity": "error", "path": path, "message": str(error)})
        _complete_missing_required_values(record["values"], record["instances"], model, "NI")
        records = [normalized_record(record)]
        expected_cases = ["TEST-1"]
        expected_cfg = {"cases": expected_cases, "documents": 1, "coverage": "all-mapped"}
        site.pop("input")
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
    generated = sorted(path for path, field in fields.items()
                       if any(present(field_value(record, path, field)) for record in records))
    expected = {"version": 1, "release": release["key"], "transaction": identity["transaction"],
                "model_sha256": json_digest(model), "cda_sha256": json_digest(cda),
                "cda_mapping_sha256": json_digest(cda_mapping), "cases": expected_cases,
                "expected_documents": expected_cfg.get("documents", len(expected_cases)),
                "generated_fields": generated, "mapped_fields": sorted(mapped), "case_fields": case_fields,
                "unmapped_fields": sorted(set(fields) - all_mapped), "limitations": expected_cfg.get("limitations", [])}
    if scenario_meta:
        expected["scenario"] = scenario_meta
    managed = [test_dir / name for name in ("records.json", "site.json", "expected.json", "input", "config")]
    _replace_managed_fixture(test_dir, managed, force=force)
    write_json(test_dir / "records.json", {**identity, "records": records})
    write_json(test_dir / "site.json", site)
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


def _stage_cli(stage: str, root: Path, language: str, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run a stage's actual CLI in a separate process of this installation."""
    return subprocess.run(
        [sys.executable, "-m", f"decor2hl7.{stage}.cli",
         "--root", str(root), "--output-language", language, *arguments],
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
        portable = runtime_root / "portable"
        prepared = _stage_cli(
            "specification", root, output_language, "compile-template",
            "--output", str(portable), "--cda-mapping", str(mapping_path),
        )
        if prepared.returncode:
            errors.append(prepared.stderr.strip() or prepared.stdout.strip() or f"compile-template exited {prepared.returncode}")
        elif json_digest(load_json(mapping_path)) != mapping_digest:
            errors.append(_msg("ui.fixture_mapping_changed_during_test"))
        else:
            transformed = _stage_cli(
                "runtime", runtime_root, output_language, "construct",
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
        fixture_kind = "authored scenario set" if expected.get("scenario") else "synthetic scenario"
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
            "generated_fields": len(expected.get("generated_fields", [])),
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
        f"- {_msg('markdown.model_fields_represented_in_records')} {len(expected.get('generated_fields', []))}",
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

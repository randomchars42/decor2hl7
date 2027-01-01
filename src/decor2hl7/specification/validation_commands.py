"""Specification-side validation of output from independent runtime runs."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import xml.etree.ElementTree as ET
from typing import Any, Mapping

from ..lib.io import explicit_path, require_path
from ..cli_support import workspace_root
from .cda_contracts import cda_model
from .dataset_contract import dataset_model
from ..lib.records import normalized_record
from ..i18n import message as _msg
from ..lib.io import load_json
from .workspace import release_spec_dir, transaction_model_dir
from .workspace import selected_release, selected_transaction
from .workspace import transaction_test_dir
from .validation import validate_records, validate_render_evidence


def _report_records(args: argparse.Namespace) -> tuple[Path, list[dict[str, Any]]]:
    root = workspace_root(args)
    release, transaction = selected_release(root), selected_transaction(root)
    report = load_json(explicit_path(args.file))
    if any(
        report.get(name) != {key: selected.get(key) for key in keys}
        for name, selected, keys in (
            ("release", release, ("key", "date")),
            ("transaction", transaction, ("key", "id", "effective_date")),
        )
    ):
        raise ValueError(_msg("ui.validation_report_identity"))
    records = report.get("records")
    if not isinstance(records, list) or not all(isinstance(row, dict) for row in records):
        raise ValueError(_msg("ui.validation_report_invalid"))
    return transaction_model_dir(root), records


def _check_dataset(
    model_dir: Path, rows: list[dict[str, Any]],
) -> tuple[dict[str, int], list[dict[str, Any]]]:
    model = dataset_model(load_json(require_path(model_dir / "model.json")))
    records = [normalized_record(row.get("normalized")) for row in rows]
    summary = validate_records(records, model)
    results = [{"key": record["key"], "dataset": record["problems"]} for record in records]
    return summary, results


def cmd_validate_dataset(args: argparse.Namespace) -> int:
    """Check normalized records independently of the CDA document."""
    summary, results = _check_dataset(*_report_records(args))
    print(json.dumps({"summary": summary, "records": results}, ensure_ascii=False))
    return 1 if summary["errors"] else 0


def cmd_validate_transformation(args: argparse.Namespace) -> int:
    """Check normalized input and actual CDA evidence; never invoke rendering."""
    model_dir, rows = _report_records(args)
    summary, results = _check_dataset(model_dir, rows)
    cda = cda_model(load_json(require_path(model_dir / "cda.json")))
    cda_errors = cda_warnings = 0
    for row, result in zip(rows, results):
        errors: list[str] = []
        warnings: list[str] = []
        if row.get("status") == "emitted":
            try:
                xml = ET.parse(Path(row["document"])).getroot()
            except (KeyError, TypeError, ET.ParseError) as error:
                raise ValueError(_msg("ui.validation_report_invalid")) from error
            evidence = row.get("cda_evidence")
            if not isinstance(evidence, Mapping):
                raise ValueError(_msg("ui.validation_report_invalid"))
            errors, warnings = validate_render_evidence(xml, cda, evidence)
        else:
            errors.append(_msg("ui.validation_report_fresh", key=result["key"]))
        cda_errors += len(errors)
        cda_warnings += len(warnings)
        result.update(cda_errors=errors, cda_warnings=warnings)
    print(json.dumps({"summary": summary, "cda_summary": {"errors": cda_errors, "warnings": cda_warnings}, "records": results}, ensure_ascii=False))
    return 1 if summary["errors"] or cda_errors else 0


def cmd_validate_cda(args: argparse.Namespace) -> int:
    """Independently validate CDA XML against the selected specification."""
    from .cda_validation import validate_cda_documents

    root = workspace_root(args)
    release, transaction = selected_release(root), selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    validator = model_dir / "conformance-validation" / "validator-manifest.json"
    manifest = load_json(require_path(validator, "run `decor2hl7-spec build` first"))
    if manifest.get("transaction") != {key: transaction.get(key) for key in ("id", "effective_date")}:
        raise ValueError(_msg("ui.deployment_validator_mismatch"))
    documents = [require_path(explicit_path(value), "CDA document does not exist") for value in args.files]
    report = explicit_path(args.report) if args.report else transaction_test_dir(root, release, transaction) / "validation" / "cda-validation"
    result = validate_cda_documents(
        release_spec_dir(root, release), model_dir, documents, report,
        output_language=args.output_language,
    )
    summary = result["summary"]
    print(json.dumps({
        "status": result["status"], "errors": summary["error"],
        "warnings": summary["warning"], "report": str(report.with_suffix(".md")),
    }, ensure_ascii=False))
    return 1 if result["status"] == "failed" else 0

"""Read-only input checks and construction diagnostics, without operational state."""
from __future__ import annotations

import argparse
from typing import Any, Mapping

from ..lib.io import explicit_path
from ..cli_support import workspace_root
from ..lib.contracts import normalized_record, site_config, dataset_model, input_mapping, code_mapping
from .input import ingest
from ..lib.records import field_value
from ..lib.occurrences import present
from ..lib.portable import portable_directory, read_constraints
from .input import input_dir
from ..lib.io import load_json, write_bytes, write_json
from ..i18n import message as _msg
from ..ui import out as _out
from .configuration import deployment_directory, outside_deployment
from .template import read_template
from .render import emit


def _identity(constraints: Mapping[str, Any]) -> dict[str, Any]:
    return {key: constraints[key] for key in ("release", "transaction")}


def _row(record: Mapping[str, Any], model: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "key": record["key"], "normalized": record,
        "present_fields": [path for path, field in model["fields"].items()
                           if present(field_value(record, path, field))],
        "validation": record["problems"],
    }


def _summary(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {
        "records": len(rows),
        "errors": sum(problem["severity"] == "error" for row in rows for problem in row["validation"]),
        "warnings": sum(problem["severity"] != "error" for row in rows for problem in row["validation"]),
    }


def cmd_check_input(args: argparse.Namespace) -> int:
    """Normalize external input using deployed policy without constructing CDA."""
    root = workspace_root(args)
    directory = deployment_directory(root, args.deployment)
    constraints = read_constraints(directory)
    model = dataset_model(constraints["dataset"])
    source = input_dir(root, args.input, required=True)
    records = ingest(source, model, input_mapping(load_json(directory / "csv-mapping.json")),
                     code_mapping(load_json(directory / "codes-mapping.json")),
                     site_config(load_json(directory / "site.json")))
    rows = [_row(record, model) for record in records]
    summary = _summary(rows)
    if args.report:
        report = explicit_path(args.report)
        outside_deployment(report, directory)
        if report.exists():
            raise ValueError(_msg("ui.transform_report_exists", path=report))
        write_json(report, {**_identity(constraints),
                            "summary": summary, "records": rows})
    for key in ("records", "errors", "warnings"):
        _out(f"{_msg('ui.' + key)} {summary[key]}")
    for row in rows:
        for problem in row["validation"]:
            _out(f"  {problem['severity']}: {row['key']}: {problem.get('path', '')}: {problem['message']}")
    return 1 if summary["errors"] else 0


def cmd_construct(args: argparse.Namespace) -> int:
    """Execute the prepared template on declared normalized records only."""
    from ..cda.site_values import construction_configuration_errors, construction_site_errors

    portable = portable_directory(workspace_root(args), args.portable)
    constraints = read_constraints(portable)
    model = dataset_model(constraints["dataset"])
    template = read_template(load_json(portable / "template.json"), model, constraints["placeholders"])
    site = site_config(load_json(explicit_path(args.site_config)))
    errors = construction_configuration_errors(site, constraints["placeholders"], requirements=constraints["site_requirements"])
    errors.extend(construction_site_errors(constraints["placeholders"], site, constraints["site_requirements"],
                                           constraints["identifier_roots"]))
    if errors:
        raise ValueError("\n".join(errors))
    source = load_json(explicit_path(args.records))
    if _identity(constraints) != {key: source.get(key) for key in ("release", "transaction")}:
        raise ValueError(_msg("ui.validation_report_identity"))
    raw_records = source.get("records")
    if not isinstance(raw_records, list) or not raw_records:
        raise ValueError(_msg("ui.validation_report_invalid"))
    records = [normalized_record(record) for record in raw_records]
    if len({record["key"] for record in records}) != len(records):
        raise ValueError(_msg("ui.validation_report_invalid"))
    output = explicit_path(args.output)
    outside_deployment(output, portable)
    output.mkdir(parents=True, exist_ok=False)
    rows = []
    for index, record in enumerate(records):
        row = _row(record, model)
        rows.append(row)
        if any(problem["severity"] == "error" for problem in row["validation"]):
            row["status"] = "invalid"
            continue
        targets: set[str] = set()
        try:
            payload, warnings = emit(record, site, document_version=1,
                                     binding_plan=template.bindings, tree_plan=template.tree,
                                     narrative_plan=template.narratives, assigned_targets=targets,
                                     validation_evidence=row)
        except ValueError as error:
            row.update(status="invalid", error=str(error), assigned_targets=sorted(targets))
            continue
        path = output / f"{index + 1:04d}.xml"
        write_bytes(path, payload)
        row.update(status="emitted", document=str(path), assigned_targets=sorted(targets),
                   render_warnings=warnings)
    summary = _summary(rows)
    summary["emitted"] = sum(row["status"] == "emitted" for row in rows)
    summary["invalid"] = len(rows) - summary["emitted"]
    write_json(output / "transformation.json", {**_identity(constraints), "summary": summary, "records": rows})
    return 1 if summary["invalid"] else 0

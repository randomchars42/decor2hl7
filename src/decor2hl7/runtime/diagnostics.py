"""Read-only input checks and construction diagnostics, without operational state."""
from __future__ import annotations

import argparse
from typing import Any, Mapping

from ..lib.io import explicit_path
from ..lib.site_config import check_site_shape
from ..cli_support import workspace_root
from ..lib.records import normalized_record, check_record_shape
from .input import ingest
from ..lib.records import field_value
from ..lib.occurrences import present
from ..lib.handoff import portable_directory, read_input_definition, input_index, TEMPLATE
from .input import input_dir
from ..lib.io import load_json, write_bytes, write_json
from ..i18n import message as _msg
from ..ui import out as _out
from .configuration import deployment_directory, outside_deployment
from .template import read_template
from .render import emit


def _identity(definition: Mapping[str, Any]) -> dict[str, Any]:
    return {key: definition["specification"][key] for key in ("release", "transaction")}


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
    definition = read_input_definition(directory)
    model = input_index(definition)
    site = load_json(directory / "site.json")
    check_site_shape(site, definition, model["fields"])
    connection_path = explicit_path(args.connections) if args.connections else root / "connections.json"
    local = load_json(connection_path) if connection_path.exists() or args.connections else {}
    source = input_dir(connection_path.parent, args.input, local.get("input_directory"))
    records = ingest(source, model, site)
    rows = [_row(record, model) for record in records]
    summary = _summary(rows)
    if args.report:
        report = explicit_path(args.report)
        outside_deployment(report, directory)
        if report.exists():
            raise ValueError(_msg("ui.transform_report_exists", path=report))
        write_json(report, {**_identity(definition),
                            "summary": summary, "records": rows})
    for key in ("records", "errors", "warnings"):
        _out(f"{_msg('ui.' + key)} {summary[key]}")
    for row in rows:
        for problem in row["validation"]:
            _out(f"  {problem['severity']}: {row['key']}: {problem.get('path', '')}: {problem['message']}")
    return 1 if summary["errors"] else 0


def cmd_construct(args: argparse.Namespace) -> int:
    """Execute the prepared template on declared normalized records only."""
    from ..lib.site_values import construction_configuration_errors

    portable = portable_directory(workspace_root(args), args.portable)
    definition = read_input_definition(portable)
    model = input_index(definition)
    template = read_template(definition, load_json(portable / TEMPLATE), model)
    site = load_json(explicit_path(args.site_config))
    errors = construction_configuration_errors(site, definition)
    if errors:
        raise ValueError("\n".join(errors))
    source = load_json(explicit_path(args.records))
    if _identity(definition) != {key: source.get(key) for key in ("release", "transaction")}:
        raise ValueError(_msg("ui.validation_report_identity"))
    raw_records = source.get("records")
    if not isinstance(raw_records, list) or not raw_records:
        raise ValueError(_msg("ui.validation_report_invalid"))
    for record in raw_records:
        check_record_shape(record, definition)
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
    write_json(output / "transformation.json", {**_identity(definition), "summary": summary, "records": rows})
    return 1 if summary["invalid"] else 0

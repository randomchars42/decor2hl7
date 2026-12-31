"""Create and verify deployment-owned site configuration."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Mapping

from ..artifact_config import require_path, site_paths
from .configuration import load_site_bundle
from ..portable import portable_directory, read_constraints
from ..cli_support import workspace_root
from ..contracts import dataset_model
from ..i18n import Translator, message as _msg
from ..ui import copy_generated_guide, out as _out, say as _say
from ..workspace import (
    input_dir, load_json, write_json,
)


def cmd_propose_input(args: argparse.Namespace) -> int:
    from .proposals import write_input_mappings

    root = workspace_root(args)
    portable = portable_directory(root, args.portable)
    constraints = read_constraints(portable)
    release, transaction = constraints["release"], constraints["transaction"]
    model = dataset_model(constraints["dataset"])
    source_root = input_dir(root, args.input, required=True)
    proposal_dir, _, _, _ = site_paths(
        root, release, transaction, getattr(args, "site_config", None)
    )
    proposal_dir.mkdir(parents=True, exist_ok=True)
    proposals = write_input_mappings(
        proposal_dir,
        source_root,
        model,
        join_column=args.join_column or "patient_id",
        output_language=args.output_language,
    )
    _say(f"{_msg('ui.csv_mapped_proposal')} {sum((value is not None for value in proposals['csv']['fields'].values()))}/{len(model.get('fields', {}))}")
    _say(f"{_msg('ui.input_mapping_proposals_written_to')} {proposal_dir}")
    _say(f"{_msg('ui.input_snapshot_inspected')} {source_root}")
    return 0


def _site_scaffold(
    root: Path, release: Mapping[str, Any],
    csv_mapping: Mapping[str, Any] | None = None,
    requirements: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    from ..data import mapping_locator

    sources: dict[str, Any] = {}
    if csv_mapping is not None:
        for value in csv_mapping.get("fields", {}).values():
            locator = mapping_locator(value)
            if locator is not None:
                name = str(locator["source"])
                sources.setdefault(name, {"file": f"{name}.csv", "cardinality": "1:1"})
    configured_input = input_dir(root, required=False)
    if configured_input is not None and configured_input.is_dir():
        for path in sorted(configured_input.glob("*.csv")):
            sources.setdefault(path.stem, {"file": path.name, "cardinality": "1:1"})
    join_column = str(
        (csv_mapping or {}).get("join", {}).get("column") or "patient_id"
    )
    return {
        "version": 1,
        "release": release.get("key"),
        "timezone": "Europe/Berlin",
        "organization": {"name": None, "oid": None},
        "identifiers": {"document_root": None, "patient_root": None, "encounter_root": None, "roots": {}},
        "null_flavor": {"missing_required": "NI"},
        "input": {
            "join_column": join_column,
            "case_source": next(iter(sources)) if len(sources) == 1 else None,
            "encoding": "utf-8-sig",
            "delimiter": None,
            "decimal_separator": ".",
            "empty_is_null": True,
            "null_values": ["NULL", "NA", "N/A"],
            "unit_aliases": {},
            "sources": sources,
            "source_note": Translator().text("cli.input_source_note"),
        },
        "source": {
            "adapter": None,
            "dsn_env": "DECOR2HL7_ODBC_DSN",
            "database": None,
            "written_at_column": None,
            "window_days": 90,
            "queries": {name: f"sql/{name}.sql" for name in sources},
            "require_snapshot_advance": True,
        },
        "cda": {
            "values": {name: None for name, channel in (requirements or {}).items() if channel == "values"},
            "fallback_if_active": {name: None for name, channel in (requirements or {}).items() if channel == "fallback_if_active"},
            "note": (
                "Site/static values keyed by names in portable/constraints.json; required entries start with null; "
                "strings may use {key} and {document_version}."
            ),
        },
        "operation": {"failure_threshold": 0},
        "transport": {
            "adapter": "http-post", "url": None, "timeout": 60, "headers": {},
        },
    }


def _merge_code_mapping_defaults(source: Path, destination: Path) -> int:
    """Add newly generated non-null code defaults without changing user choices."""
    proposed = load_json(source)
    current = load_json(destination)
    proposed_fields = proposed.get("fields", {})
    current_fields = current.setdefault("fields", {})
    added = 0
    for path, proposed_values in proposed_fields.items():
        if not isinstance(proposed_values, Mapping):
            continue
        current_values = current_fields.setdefault(path, {})
        if not isinstance(current_values, dict):
            continue
        for raw, canonical in proposed_values.items():
            if canonical is None or raw in current_values:
                continue
            current_values[raw] = canonical
            added += 1
    if added:
        write_json(destination, current, bom=True)
    return added


def cmd_init_site_config(args: argparse.Namespace) -> int:
    root = workspace_root(args)
    constraints = read_constraints(portable_directory(root, args.portable))
    release, transaction = constraints["release"], constraints["transaction"]
    proposal_dir, csv_destination, codes_destination, site = site_paths(
        root, release, transaction, getattr(args, "site_config", None)
    )
    proposal_dir.mkdir(parents=True, exist_ok=True)
    for name, destination in (
        ("csv-mapping", csv_destination), ("codes-mapping", codes_destination)
    ):
        source = require_path(
            proposal_dir / f"{name}.proposed.json",
            "run `decor2hl7 propose-input --input PATH` first",
        )
        if not destination.exists():
            write_json(destination, load_json(source), bom=True)
            _say((_msg('ui.created')) + str(destination))
        elif name == "codes-mapping":
            added = _merge_code_mapping_defaults(source, destination)
            suffix = f" (+{added} generated defaults)" if added else ""
            _say((_msg('ui.kept')) + str(destination) + suffix)
        else:
            _say((_msg('ui.kept')) + str(destination))
        guide_source = proposal_dir / f"{name}.md"
        copy_generated_guide(
            guide_source,
            destination.with_suffix(".md"),
        )
    if not site.exists():
        csv_proposal = load_json(proposal_dir / "csv-mapping.proposed.json")
        write_json(site, _site_scaffold(root, release, csv_proposal, constraints["site_requirements"]), bom=True)
        _say(f"{_msg('ui.created')}{site}")
    else:
        _say(f"{_msg('ui.kept')}{site}")
    return 0


def cmd_check_input(args: argparse.Namespace) -> int:
    from .. import data
    from ..site_checks import check_site_configuration

    root = workspace_root(args)
    source_root = input_dir(root, args.input, required=True)
    bundle = load_site_bundle(root, portable_directory(root, args.portable), args.site_config)
    model = bundle.model
    csv_mapping, codes_mapping = bundle.csv_mapping, bundle.codes_mapping
    site = bundle.site
    errors = check_site_configuration(model, bundle.placeholders, csv_mapping, codes_mapping, site, bundle.constraints["site_requirements"])
    if errors:
        _out((_msg('ui.configuration_errors')))
        for error in errors:
            _out(f"  - {error}")
        return 1
    records = data.ingest(source_root, model, csv_mapping, codes_mapping, site)
    summary = {"records": len(records), "errors": 0, "warnings": 0}
    for record in records:
        for problem in record["problems"]:
            summary["errors" if problem["severity"] == "error" else "warnings"] += 1
    _out(f"{_msg('ui.input')} {source_root}")
    _out(f"{_msg('ui.records')} {summary['records']}")
    _out(f"{_msg('ui.errors')} {summary['errors']}")
    _out(f"{_msg('ui.warnings')} {summary['warnings']}")
    for record in records:
        for problem in record.get("problems", []):
            key = record.get("key", "?")
            _out(f"  {problem.get('severity', 'error')}: {key}: {problem.get('path', '')}: {problem.get('message', '')}")
    return 0 if summary["errors"] == 0 else 1



def cmd_compile_deployment(args: argparse.Namespace) -> int:
    from .deployment import compile_deployment

    destination = Path(args.output).expanduser().resolve()
    compile_deployment(
        workspace_root(args), destination,
        portable_override=args.portable, site_config_override=args.site_config,
    )
    _out(_msg("cli.deployment_compiled", path=destination))
    return 0

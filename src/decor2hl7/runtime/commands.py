"""Run the deployed pipeline and explicit CDA validation."""

from __future__ import annotations

import argparse
import datetime as dt
import json

from ..artifact_config import explicit_path, require_path
from ..cli_support import workspace_root
from ..i18n import message as _msg
from ..deployment import read_manifest
from ..workspace import transaction_out_dir
from .configuration import deployment_directory, outside_deployment
from . import execution


def _parse_since(value: str | None) -> dt.date | None:
    if value is None:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(_msg('ui.since_invalid')) from error


def cmd_transform(args: argparse.Namespace) -> int:
    return execution.transform_documents(
        workspace_root(args), input_override=args.input,
        deployment_override=args.deployment, site_config_override=args.site_config,
        report_path=args.report,
    )


def cmd_send(args: argparse.Namespace) -> int:
    return execution.send_documents(
        workspace_root(args), files=args.files, deployment_override=args.deployment, site_config_override=args.site_config
    )


def cmd_run(args: argparse.Namespace) -> int:
    return execution.run_documents(
        workspace_root(args), input_override=args.input,
        deployment_override=args.deployment, site_config_override=args.site_config,
        send=args.send,
    )


def cmd_extract_source(args: argparse.Namespace) -> int:
    return execution.extract_source_snapshot(
        workspace_root(args), output_path=args.output, since=_parse_since(args.since),
        deployment_override=args.deployment, site_config_override=args.site_config, output_language=args.output_language,
    )


def cmd_run_source(args: argparse.Namespace) -> int:
    return execution.run_source(
        workspace_root(args), since=_parse_since(args.since),
        snapshot_output=args.snapshot_output, deployment_override=args.deployment,
        site_config_override=args.site_config, limit=args.limit,
        dry_run=args.dry_run, send=args.send, output_language=args.output_language,
    )


def cmd_status(args: argparse.Namespace) -> int:
    return execution.runtime_status(workspace_root(args), deployment_override=args.deployment)


def cmd_validate_cda(args: argparse.Namespace) -> int:
    """Independently validate CDA XML against the pinned schema and rules."""
    from ..cda.conformance import validate_cda_documents

    root = workspace_root(args)
    directory = deployment_directory(root, args.deployment)
    manifest = read_manifest(directory)
    if not manifest["conformance"]:
        raise ValueError(_msg("ui.deployment_missing_conformance"))
    out_dir = transaction_out_dir(root, manifest["release"], manifest["transaction"])
    documents = [explicit_path(value) for value in args.files]
    for document in documents:
        require_path(document, "CDA document does not exist")
    report = (
        explicit_path(args.report)
        if args.report else out_dir / "validation" / "cda-validation"
    )
    outside_deployment(report, directory)
    result = validate_cda_documents(
        directory, directory, documents, report,
        output_language=args.output_language,
    )
    summary = result["summary"]
    print(json.dumps({
        "status": result["status"],
        "errors": summary["error"],
        "warnings": summary["warning"],
        "report": str(report.with_suffix(".md")),
    }, ensure_ascii=False))
    return 1 if result["status"] == "failed" else 0

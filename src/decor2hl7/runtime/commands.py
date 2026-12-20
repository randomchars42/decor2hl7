"""Run the deployed pipeline and explicit CDA validation."""

from __future__ import annotations

import argparse
import datetime as dt
import json

from ..artifact_config import explicit_path, require_path
from ..cli_support import workspace_root
from ..i18n import message as _msg
from ..workspace import release_spec_dir, selected_release, selected_transaction, transaction_model_dir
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
        cda_mapping_override=args.cda_mapping, site_config_override=args.site_config,
    )


def cmd_send(args: argparse.Namespace) -> int:
    return execution.send_documents(
        workspace_root(args), files=args.files, site_config_override=args.site_config
    )


def cmd_run(args: argparse.Namespace) -> int:
    return execution.run_documents(
        workspace_root(args), input_override=args.input,
        cda_mapping_override=args.cda_mapping, site_config_override=args.site_config,
        send=args.send,
    )


def cmd_extract_source(args: argparse.Namespace) -> int:
    return execution.extract_source_snapshot(
        workspace_root(args), output_path=args.output, since=_parse_since(args.since),
        site_config_override=args.site_config, output_language=args.output_language,
    )


def cmd_run_source(args: argparse.Namespace) -> int:
    return execution.run_source(
        workspace_root(args), since=_parse_since(args.since),
        snapshot_output=args.snapshot_output, cda_mapping_override=args.cda_mapping,
        site_config_override=args.site_config, limit=args.limit,
        dry_run=args.dry_run, send=args.send, output_language=args.output_language,
    )


def cmd_status(args: argparse.Namespace) -> int:
    return execution.runtime_status(workspace_root(args))


def cmd_validate_cda(args: argparse.Namespace) -> int:
    """Independently validate CDA XML against the pinned schema and rules."""
    from ..cda.conformance import validate_cda_documents

    root = workspace_root(args)
    release = selected_release(root)
    transaction = selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    documents = [explicit_path(value) for value in args.files]
    for document in documents:
        require_path(document, "CDA document does not exist")
    report = (
        explicit_path(args.report)
        if args.report else model_dir / "conformance-validation" / "cda-validation"
    )
    result = validate_cda_documents(
        release_spec_dir(root, release), model_dir, documents, report,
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

"""Run the deployed pipeline."""

from __future__ import annotations

import argparse
import datetime as dt

from ..cli_support import workspace_root
from ..i18n import message as _msg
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

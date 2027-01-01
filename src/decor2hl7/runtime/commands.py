"""Run individual operations with the resolved explicit paths."""
from __future__ import annotations

import argparse
import datetime as dt

from ..i18n import message as _msg
from . import execution


def _parse_since(value: str | None) -> dt.date | None:
    if value is None:
        return None
    try:
        return dt.date.fromisoformat(value)
    except ValueError as error:
        raise ValueError(_msg("ui.since_invalid")) from error


def cmd_transform(args: argparse.Namespace) -> int:
    return execution.transform_documents(args.runtime_dir, template_dir=args.template_dir, site_config=args.site_config,
                                         connections=args.connections, input_path=args.input, report_path=args.report)


def cmd_send(args: argparse.Namespace) -> int:
    return execution.send_documents(args.runtime_dir, input_definition=args.input_definition,
                                    site_config=args.site_config, connections=args.connections, files=args.files)


def cmd_run(args: argparse.Namespace) -> int:
    return execution.run_documents(args.runtime_dir, template_dir=args.template_dir, site_config=args.site_config,
                                   connections=args.connections, input_path=args.input, send=args.send)


def cmd_extract_source(args: argparse.Namespace) -> int:
    return execution.extract_source_snapshot(input_definition=args.input_definition, site_config=args.site_config,
                                             connections=args.connections, output_path=args.output,
                                             since=_parse_since(args.since), output_language=args.output_language)


def cmd_run_source(args: argparse.Namespace) -> int:
    return execution.run_source(args.runtime_dir, template_dir=args.template_dir, site_config=args.site_config,
                                connections=args.connections, since=_parse_since(args.since), snapshot_output=args.snapshot_output,
                                limit=args.limit, dry_run=args.dry_run, send=args.send, output_language=args.output_language)


def cmd_status(args: argparse.Namespace) -> int:
    return execution.runtime_status(args.runtime_dir)

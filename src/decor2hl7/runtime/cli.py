"""Runtime operation entry point."""

from __future__ import annotations

import argparse
from typing import Sequence

from ..cli_support import Command, run_cli
from ..i18n import Translator
from .commands import (
    cmd_extract_source, cmd_run, cmd_run_source, cmd_send, cmd_status, cmd_transform,
)
from .preflight import cmd_check_deployment
from .diagnostics import cmd_check_input, cmd_construct


def _deployment_options(parser: argparse.ArgumentParser, translator: Translator, *, connection: bool = True) -> None:
    parser.add_argument("--deployment", help=translator.text("cli.deployment_help"))
    if connection:
        parser.add_argument("--site-config", help=translator.text("cli.runtime_site_config_help"))


def _status_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    _deployment_options(parser, translator, connection=False)


def _extract_source_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--output", required=True, help=help_text("cli.snapshot_output_help"))
    parser.add_argument("--since", help=help_text("cli.since_help"))
    _deployment_options(parser, translator)


def _transform_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--input", help=help_text("cli.input_help"))
    parser.add_argument("--report", help=help_text("cli.transform_report_help"))
    _deployment_options(parser, translator)


def _check_input_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("--input", help=translator.text("cli.input_help"))
    parser.add_argument("--report", help=translator.text("cli.transform_report_help"))
    _deployment_options(parser, translator, connection=False)


def _construct_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("--portable", help=translator.text("cli.portable_help"))
    parser.add_argument("--records", required=True, help=translator.text("cli.normalized_records_help"))
    parser.add_argument("--site-config", required=True, help=translator.text("cli.runtime_site_config_help"))
    parser.add_argument("--output", required=True, help=translator.text("cli.diagnostic_output_help"))


def _send_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("files", nargs="*")
    _deployment_options(parser, translator)


def _run_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--input", help=help_text("cli.input_help"))
    parser.add_argument("--send", action="store_true", help=help_text("cli.send_flag_help"))
    _deployment_options(parser, translator)


def _run_source_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--since", help=help_text("cli.since_help"))
    parser.add_argument("--snapshot-output", help=help_text("cli.snapshot_output_help"))
    parser.add_argument("--limit", type=int, help=help_text("cli.limit_help"))
    parser.add_argument("--dry-run", action="store_true", help=help_text("cli.dry_run_help"))
    parser.add_argument("--send", action="store_true", help=help_text("cli.send_flag_help"))
    _deployment_options(parser, translator)


COMMANDS = (
    Command("check-input", "cli.check_input_help", cmd_check_input, _check_input_options),
    Command("construct", "cli.construct_help", cmd_construct, _construct_options),
    Command("check-deployment", "cli.check_deployment_help", cmd_check_deployment, _deployment_options),
    Command("extract-source", "cli.extract_source_help", cmd_extract_source, _extract_source_options),
    Command("transform", "cli.transform_help", cmd_transform, _transform_options),
    Command("send", "cli.send_help", cmd_send, _send_options),
    Command("run", "cli.run_help", cmd_run, _run_options),
    Command("run-source", "cli.run_source_help", cmd_run_source, _run_source_options),
    Command("status", "cli.status_help", cmd_status, _status_options),
)


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli("decor2hl7-runtime", COMMANDS, argv)


if __name__ == "__main__":
    raise SystemExit(main())

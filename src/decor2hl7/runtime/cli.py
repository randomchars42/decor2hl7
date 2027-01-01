"""Explicit-path runtime operation entry point."""
from __future__ import annotations

import argparse
from typing import Sequence

from ..cli_support import Command, path_options, run_cli
from ..i18n import Translator
from .commands import (
    cmd_extract_source, cmd_run, cmd_run_source, cmd_send, cmd_status, cmd_transform,
)
from .preflight import cmd_check_runtime
from .diagnostics import cmd_check_input, cmd_construct

_EXECUTION = ("template_dir", "site_config")
_OPERATION = (*_EXECUTION, "runtime_dir")
_INPUT = ("input_definition", "site_config")


def _check_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    path_options(parser, translator, required=_EXECUTION, optional=("connections",))


def _status_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    path_options(parser, translator, required=("runtime_dir",))


def _extract_source_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    path_options(parser, translator, required=(*_INPUT, "connections", "output"))
    parser.add_argument("--since", help=translator.text("cli.since_help"))


def _transform_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    path_options(parser, translator, required=(*_OPERATION, "input"), optional=("connections", "report"))


def _check_input_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    path_options(parser, translator, required=(*_INPUT, "input"), optional=("report",))


def _construct_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    path_options(parser, translator, required=(*_EXECUTION, "records", "output"))


def _send_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("files", nargs="*")
    path_options(parser, translator, required=(*_INPUT, "runtime_dir", "connections"))


def _run_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    path_options(parser, translator, required=(*_OPERATION, "input"), optional=("connections",))
    parser.add_argument("--send", action="store_true", help=translator.text("cli.send_flag_help"))


def _run_source_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    path_options(parser, translator, required=(*_OPERATION, "connections"), optional=("snapshot_output",))
    parser.add_argument("--since", help=translator.text("cli.since_help"))
    parser.add_argument("--limit", type=int, help=translator.text("cli.limit_help"))
    parser.add_argument("--dry-run", action="store_true", help=translator.text("cli.dry_run_help"))
    parser.add_argument("--send", action="store_true", help=translator.text("cli.send_flag_help"))


COMMANDS = (
    Command("check-input", "cli.check_input_help", cmd_check_input, _check_input_options),
    Command("construct", "cli.construct_help", cmd_construct, _construct_options),
    Command("check-runtime", "cli.check_runtime_help", cmd_check_runtime, _check_options),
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

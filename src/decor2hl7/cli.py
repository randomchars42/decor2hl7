"""Combined command entry point and cross-stage command composition."""

from __future__ import annotations

import argparse
import json
from typing import Sequence

from .lib.io import explicit_path
from .cli_support import (
    Command, add_mapping_override, command_parser, run_cli, workspace_root,
)
from .i18n import Translator, message as _msg
from .runtime.cli import COMMANDS as RUNTIME_COMMANDS
from .site.cli import COMMANDS as SITE_COMMANDS
from .specification.cli import COMMANDS as SPECIFICATION_COMMANDS
from .ui import say as _say


def cmd_setup_integration_test(args: argparse.Namespace) -> int:
    from .integration.setup import setup_integration_test

    output = explicit_path(args.output)
    result = setup_integration_test(
        workspace_root(args), output, scenario=args.scenario, written_at=args.written_at,
        cda_mapping_override=args.cda_mapping, receiver_url=args.receiver_url,
    )
    _say(_msg("cli.integration_created", path=output))
    _say(_msg("cli.integration_read_instructions", path=output / "README.md"))
    print(json.dumps({"workspace": str(output / "workspace"), "config": str(output / "config.json"), "cases": result["cases"]}))
    return 0


def _setup_integration_test_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--output", required=True, help=help_text("cli.integration_output_help"))
    parser.add_argument("--scenario", default="valid-reference-cases", help=help_text("cli.integration_scenario_help"))
    parser.add_argument("--written-at", default="2026-06-01T12:00:00Z", help=help_text("cli.sqlite_fixture_written_at_help"))
    parser.add_argument("--receiver-url", help=help_text("cli.integration_receiver_help"))
    add_mapping_override(parser, translator)


_COMBINED_COMMANDS = (
    Command("setup-integration-test", "cli.integration_help", cmd_setup_integration_test, _setup_integration_test_options, workspace=True),
)

_COMMANDS = (*SPECIFICATION_COMMANDS, *SITE_COMMANDS, *RUNTIME_COMMANDS, *_COMBINED_COMMANDS)


def parser(output_language: str = "en") -> argparse.ArgumentParser:
    return command_parser("decor2hl7", _COMMANDS, output_language)


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli("decor2hl7", _COMMANDS, argv)

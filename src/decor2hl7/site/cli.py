"""Site configuration entry point."""

from __future__ import annotations

import argparse
from typing import Sequence

from ..cli_support import Command, add_configuration_overrides, run_cli
from ..i18n import Translator
from .commands import cmd_check_input, cmd_compile_deployment, cmd_init_site_config, cmd_propose_input


def _site_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("--portable", help=translator.text("cli.portable_help"))
    add_configuration_overrides(parser, translator, cda=False)


def _propose_input_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--input", help=help_text("cli.input_help"))
    parser.add_argument(
        "--join-column", default="patient_id", help=help_text("cli.join_column_help")
    )
    _site_options(parser, translator)


def _init_site_config_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    _site_options(parser, translator)


def _check_input_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--input", help=help_text("cli.input_help"))
    _site_options(parser, translator)



def _compile_deployment_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("--output", required=True, help=translator.text("cli.deployment_output_help"))
    _site_options(parser, translator)


COMMANDS = (
    Command("propose-input", "cli.propose_input_help", cmd_propose_input, _propose_input_options),
    Command("init-site-config", "cli.init_site_help", cmd_init_site_config, _init_site_config_options),
    Command("check-input", "cli.check_input_help", cmd_check_input, _check_input_options),
    Command("compile-deployment", "cli.compile_deployment_help", cmd_compile_deployment, _compile_deployment_options),
)


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli("decor2hl7-site", COMMANDS, argv)


if __name__ == "__main__":
    raise SystemExit(main())

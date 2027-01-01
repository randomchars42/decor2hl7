"""Site configuration entry point."""

from __future__ import annotations

import argparse
from typing import Sequence

from ..cli_support import Command, add_configuration_overrides, run_cli
from ..i18n import Translator
from .commands import cmd_check_site, cmd_compile_deployment


def _site_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("--portable", help=translator.text("cli.portable_help"))
    add_configuration_overrides(parser, translator, cda=False)


def _compile_deployment_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("--output", required=True, help=translator.text("cli.deployment_output_help"))
    _site_options(parser, translator)


COMMANDS = (
    Command("check-site", "cli.check_site_help", cmd_check_site, _site_options),
    Command("compile-deployment", "cli.compile_deployment_help", cmd_compile_deployment, _compile_deployment_options),
)


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli("decor2hl7-site", COMMANDS, argv)


if __name__ == "__main__":
    raise SystemExit(main())

"""Stateless validation of a user-authored site configuration."""
from __future__ import annotations

import argparse
from typing import Sequence

from ..cli_support import Command, path_options, run_cli
from ..i18n import Translator, message
from ..ui import out
from .configuration import check_site


def cmd_check_site(args: argparse.Namespace) -> int:
    check_site(args.input_definition, args.site_config)
    out(message("ui.configuration_ok"))
    return 0


def _site_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    path_options(parser, translator, required=("input_definition", "site_config"))


COMMANDS = (Command("check-site", "cli.check_site_help", cmd_check_site, _site_options),)


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli("decor2hl7-site", COMMANDS, argv)


if __name__ == "__main__":
    raise SystemExit(main())

"""Shared command parsing, localization and error handling."""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from . import __version__
from .i18n import OUTPUT_LANGUAGE as _OUTPUT_LANGUAGE, Translator, configured_output_language
from .ui import say as _say
from .workspace import load_json


class _LocalizedHelpFormatter(argparse.HelpFormatter):
    def add_usage(self, usage: str | None, actions: Iterable[argparse.Action], groups: Iterable[argparse._MutuallyExclusiveGroup], prefix: str | None = None) -> None:
        super().add_usage(usage, actions, groups, prefix=prefix or self._usage_prefix)

    def __init__(self, prog: str, *, language: str) -> None:
        super().__init__(prog)
        self._usage_prefix = Translator(language).text("ui.usage") + " "


class _LocalizedArgumentParser(argparse.ArgumentParser):
    """Construct argparse labels in their language before formatting."""
    def __init__(self, *args: Any, output_language: str | None = None, **kwargs: Any) -> None:
        language = output_language or _OUTPUT_LANGUAGE.get()
        translator = Translator(language)
        kwargs["formatter_class"] = lambda prog: _LocalizedHelpFormatter(prog, language=language)
        kwargs["add_help"] = False
        super().__init__(*args, **kwargs)
        self._positionals.title = translator.text("ui.positional_arguments").removesuffix(":")
        self._optionals.title = translator.text("ui.options").removesuffix(":")
        self.add_argument("-h", "--help", action="help", help=translator.text("cli.help"))


def workspace_root(args: argparse.Namespace) -> Path:
    return Path(args.root).resolve()


def add_configuration_overrides(
    parser: argparse.ArgumentParser,
    translator: Translator,
    *,
    cda: bool = True,
    site: bool = True,
) -> None:
    if cda:
        parser.add_argument(
            "--cda-mapping",
            help=translator.text("cli.cda_mapping_help"),
        )
    if site:
        parser.add_argument(
            "--site-config",
            help=translator.text("cli.site_config_help"),
        )


def _bootstrap_output_language(argv: Sequence[str] | None) -> str:
    values = list(sys.argv[1:] if argv is None else argv)
    bootstrap = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    bootstrap.add_argument("--root", default=".")
    bootstrap.add_argument("--output-language")
    known, _unknown = bootstrap.parse_known_args(values)
    root = Path(known.root).resolve()
    path = root / "decor2hl7.json"
    settings = load_json(path) if path.is_file() else None
    return configured_output_language(settings, known.output_language)


@dataclass(frozen=True)
class Command:
    name: str
    help_id: str
    handler: Callable[[argparse.Namespace], int]
    options: Callable[[argparse.ArgumentParser, Translator], None] | None = None


def command_parser(
    program: str, commands: Sequence[Command], output_language: str,
) -> argparse.ArgumentParser:
    translator = Translator(output_language)
    help_text = translator.text
    parser = _LocalizedArgumentParser(prog=program, output_language=output_language)
    parser.add_argument(
        "--version", action="version", version=__version__,
        help=help_text("ui.show_program_s_version_number_and_exit"),
    )
    parser.add_argument("--root", default=".", help=help_text("cli.root_help"))
    parser.add_argument("--output-language", metavar="LANG", help=help_text("cli.output_language_help"))
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in commands:
        subparser = subparsers.add_parser(command.name, help=help_text(command.help_id))
        if command.options is not None:
            command.options(subparser, translator)
        subparser.set_defaults(func=command.handler)
    return parser


def run_cli(
    program: str, commands: Sequence[Command], argv: Sequence[str] | None = None,
) -> int:
    try:
        output_language = _bootstrap_output_language(argv)
    except (OSError, ValueError) as error:
        _say(Translator().text("cli.error", message=error))
        return 2
    token = _OUTPUT_LANGUAGE.set(output_language)
    try:
        args = command_parser(program, commands, output_language).parse_args(argv)
        args.output_language = output_language
        translator = Translator(output_language)
        try:
            return int(args.func(args))
        except KeyboardInterrupt:
            _say(translator.text("cli.aborted"))
            return 130
        except (OSError, RuntimeError, ValueError) as error:
            _say(translator.text("cli.error", message=error))
            return 2
    finally:
        _OUTPUT_LANGUAGE.reset(token)

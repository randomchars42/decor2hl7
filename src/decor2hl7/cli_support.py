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
from .lib.io import load_json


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
    return Path(args.root or ".").resolve()


def add_mapping_override(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("--cda-mapping", help=translator.text("cli.cda_mapping_help"))


# One flat, path-only convenience file, shared by site and runtime commands.
_PATH_HELP = {
    "input_definition": "cli.input_definition_help", "portable": "cli.portable_help",
    "site_config": "cli.site_config_help", "connections": "cli.connections_help",
    "runtime_dir": "cli.runtime_dir_help", "input": "cli.input_help",
    "output": "cli.path_output_help", "report": "cli.transform_report_help",
    "records": "cli.normalized_records_help", "snapshot_output": "cli.snapshot_output_help",
}


def path_options(parser: argparse.ArgumentParser, translator: Translator, *,
                 required: tuple[str, ...], optional: tuple[str, ...] = ()) -> None:
    parser.add_argument("--config", help=translator.text("cli.path_config_help"))
    for name in (*required, *optional):
        parser.add_argument("--" + name.replace("_", "-"), help=translator.text(_PATH_HELP[name]))
    parser.set_defaults(path_required=required, path_optional=optional)


def resolve_paths(args: argparse.Namespace) -> None:
    from .lib.io import explicit_path
    from .i18n import message

    required = args.path_required
    optional = args.path_optional
    values: dict[str, Path] = {}
    if args.config is not None:
        path = explicit_path(args.config)
        config = load_json(path)
        for key, value in config.items():
            if key not in _PATH_HELP or not isinstance(value, str) or not value.strip():
                raise ValueError(message("cli.path_config_key_invalid", key=key))
            values[key] = (path.parent / Path(value).expanduser()).resolve()
    for name in (*required, *optional):
        value = getattr(args, name)
        if value is not None and not value.strip():
            raise ValueError(message("cli.path_config_key_invalid", key=name))
        resolved = explicit_path(value) if value is not None else values.get(name)
        if resolved is None and name == "input_definition" and "portable" in values:
            from .lib.handoff import INPUT_DEFINITION
            resolved = values["portable"] / INPUT_DEFINITION
        if resolved is None and name in required:
            raise ValueError(message("cli.path_required", flag="--" + name.replace("_", "-")))
        setattr(args, name, resolved)


def _bootstrap_output_language(argv: Sequence[str] | None, commands: Sequence[Command]) -> str:
    values = list(sys.argv[1:] if argv is None else argv)
    bootstrap = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    bootstrap.add_argument("--root")
    bootstrap.add_argument("--output-language")
    bootstrap.add_argument("command", nargs="?")
    known, _unknown = bootstrap.parse_known_args(values)
    specification = next((command.workspace for command in commands if command.name == known.command),
                         known.command is None and (known.root is not None or all(command.workspace for command in commands)))
    path = Path(known.root or ".").resolve() / "decor2hl7.json"
    settings = load_json(path) if specification and path.is_file() else None
    return configured_output_language(settings, known.output_language)


@dataclass(frozen=True)
class Command:
    name: str
    help_id: str
    handler: Callable[[argparse.Namespace], int]
    options: Callable[[argparse.ArgumentParser, Translator], None] | None = None
    workspace: bool = False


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
    if any(command.workspace for command in commands):
        parser.add_argument("--root", help=help_text("cli.root_help"))
    parser.add_argument("--output-language", metavar="LANG", help=help_text("cli.output_language_help"))
    subparsers = parser.add_subparsers(dest="command", required=True)
    for command in commands:
        subparser = subparsers.add_parser(command.name, help=help_text(command.help_id))
        if command.options is not None:
            command.options(subparser, translator)
        subparser.set_defaults(func=command.handler, workspace=command.workspace)
    return parser


def run_cli(
    program: str, commands: Sequence[Command], argv: Sequence[str] | None = None,
) -> int:
    try:
        output_language = _bootstrap_output_language(argv, commands)
    except (OSError, ValueError) as error:
        _say(Translator().text("cli.error", message=error))
        return 2
    token = _OUTPUT_LANGUAGE.set(output_language)
    try:
        args = command_parser(program, commands, output_language).parse_args(argv)
        args.output_language = output_language
        translator = Translator(output_language)
        try:
            if not args.workspace and getattr(args, "root", None) is not None:
                raise ValueError(translator.text("cli.root_specification_only"))
            if hasattr(args, "path_required"):
                resolve_paths(args)
            return int(args.func(args))
        except KeyboardInterrupt:
            _say(translator.text("cli.aborted"))
            return 130
        except (OSError, RuntimeError, ValueError) as error:
            _say(translator.text("cli.error", message=error))
            return 2
    finally:
        _OUTPUT_LANGUAGE.reset(token)

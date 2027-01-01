"""Specification and portable mapping entry point."""

from __future__ import annotations

import argparse
from typing import Sequence

from ..cli_support import Command, add_mapping_override, run_cli
from ..i18n import Translator
from .build import cmd_build
from .template import cmd_compile_template
from .validation_commands import cmd_validate_cda, cmd_validate_dataset, cmd_validate_transformation
from .mapping.commands import (
    cmd_check_cda_mapping, cmd_init_cda_mapping, cmd_setup_test, cmd_test_cda_mapping,
)
from .selection import (
    cmd_fetch, cmd_init, cmd_list_transactions, cmd_list_versions, cmd_set_transaction,
    cmd_set_version,
)


def _add_network_override(
    parser: argparse.ArgumentParser, translator: Translator,
) -> None:
    parser.add_argument(
        "--ipv6", action="store_true",
        help=translator.text("cli.ipv6_help"),
    )


def _init_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--prefix", default="aktin-", help=help_text("cli.prefix_help"))
    parser.add_argument("--recovery", help=help_text("cli.recovery_init_help"))
    parser.add_argument(
        "--language", default="de-DE", help=help_text("cli.init_source_language_help")
    )


def _list_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("filter", nargs="?", help=help_text("cli.filter_help"))
    _add_network_override(parser, translator)


def _selection_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("identifier", help=help_text("cli.identifier_help"))
    _add_network_override(parser, translator)


def _fetch_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    fetch_network = parser.add_mutually_exclusive_group()
    fetch_network.add_argument(
        "--retry-missing", action="store_true", help=help_text("cli.retry_missing_help")
    )
    fetch_network.add_argument(
        "--offline", action="store_true",
        help=help_text("cli.offline_help"),
    )
    parser.add_argument(
        "--max-requests", type=int, default=1500,
        help=help_text("cli.max_requests_help"),
    )
    parser.add_argument(
        "--fail-on-degraded", action="store_true",
        help=help_text("cli.fetch_degraded_help"),
    )
    _add_network_override(parser, translator)


def _build_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument(
        "--fail-on-degraded", action="store_true",
        help=help_text("cli.build_degraded_help"),
    )
    parser.add_argument(
        "--strict-specializations", action="store_true",
        help=help_text("cli.strict_specializations_help"),
    )


def _init_cda_mapping_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    add_mapping_override(parser, translator)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--reset", action="store_true", help=help_text("cli.reset_help"))
    selection.add_argument("--recovery", help=help_text("cli.recovery_mapping_help"))


def _compile_template_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("--output", required=True, help=translator.text("cli.template_output_help"))
    parser.add_argument("--catalogue", action="store_true", help=translator.text("cli.catalogue_help"))
    add_mapping_override(parser, translator)


def _check_cda_mapping_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    add_mapping_override(parser, translator)


def _setup_test_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--test-dir", help=help_text("cli.test_dir_help"))
    parser.add_argument(
        "--scenario", required=True,
        help=help_text("cli.scenario_help"),
    )
    parser.add_argument("--force", action="store_true", help=help_text("cli.force_help"))
    add_mapping_override(parser, translator)


def _test_cda_mapping_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--test-dir", help=help_text("cli.test_dir_help"))
    parser.add_argument("--out", help=help_text("cli.out_help"))
    add_mapping_override(parser, translator)


def _validate_transformation_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("file", help=translator.text("cli.transformation_file_help"))


def _validate_cda_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    parser.add_argument("files", nargs="+", help=translator.text("cli.files_help"))
    parser.add_argument("--report", help=translator.text("cli.report_help"))


COMMANDS = (
    Command("init", "cli.init_help", cmd_init, _init_options),
    Command("list-versions", "cli.list_versions_help", cmd_list_versions, _list_options),
    Command("set-version", "cli.set_version_help", cmd_set_version, _selection_options),
    Command("list-transactions", "cli.list_transactions_help", cmd_list_transactions, _list_options),
    Command("set-transaction", "cli.set_transaction_help", cmd_set_transaction, _selection_options),
    Command("fetch", "cli.fetch_help", cmd_fetch, _fetch_options),
    Command("build", "cli.build_help", cmd_build, _build_options),
    Command("init-cda-mapping", "cli.init_mapping_help", cmd_init_cda_mapping, _init_cda_mapping_options),
    Command("check-cda-mapping", "cli.check_mapping_help", cmd_check_cda_mapping, _check_cda_mapping_options),
    Command("compile-template", "cli.compile_template_help", cmd_compile_template, _compile_template_options),
    Command("setup-test", "cli.setup_test_help", cmd_setup_test, _setup_test_options),
    Command("validate-dataset", "cli.validate_dataset_help", cmd_validate_dataset, _validate_transformation_options),
    Command("validate-transformation", "cli.validate_transformation_help", cmd_validate_transformation, _validate_transformation_options),
    Command("validate-cda", "cli.validate_cda_help", cmd_validate_cda, _validate_cda_options),
    Command("test-cda-mapping", "cli.test_mapping_help", cmd_test_cda_mapping, _test_cda_mapping_options),
)


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli("decor2hl7-spec", COMMANDS, argv, workspace=True)


if __name__ == "__main__":
    raise SystemExit(main())

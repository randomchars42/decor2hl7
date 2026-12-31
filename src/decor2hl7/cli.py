"""Combined command entry point and cross-stage command composition."""

from __future__ import annotations

import argparse
import json
from typing import Sequence

from .artifact_config import explicit_path
from .cli_support import (
    Command, add_configuration_overrides, command_parser, run_cli, workspace_root,
)
from .i18n import Translator, message as _msg
from .runtime.cli import COMMANDS as RUNTIME_COMMANDS
from .site.cli import COMMANDS as SITE_COMMANDS
from .specification.cli import COMMANDS as SPECIFICATION_COMMANDS
from .ui import say as _say


def cmd_setup_integration_test(args: argparse.Namespace) -> int:
    from .integration_testing import setup_integration_test

    output = explicit_path(args.output)
    result = setup_integration_test(
        workspace_root(args), output, scenario=args.scenario, written_at=args.written_at,
        cda_mapping_override=args.cda_mapping, receiver_url=args.receiver_url,
    )
    _say(_msg("cli.integration_created", path=output))
    _say(_msg("cli.integration_read_instructions", path=output / "README.md"))
    print(json.dumps({"workspace": str(output / "workspace"), "cases": result["cases"]}))
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    from . import validate
    from .artifact_config import site_paths
    from .site.configuration import load_reviewed_bundle
    from .bindings import required_unmapped_null_flavor
    from .cda.narrative import narrative_blocks
    from .ui import out as _out
    from .runtime.preflight import (
        configured_source_errors, print_build_degradation,
        report_configuration,
    )
    from .specification.build import _print_source_parity, _verify_compiled_sources
    from .specification.retrieval.fetch import verify_manifest
    from .workspace import release_spec_dir, selected_release, selected_transaction

    root = workspace_root(args)
    release = selected_release(root)
    bundle = load_reviewed_bundle(root, args.cda_mapping, args.site_config)
    errors = verify_manifest(release_spec_dir(root, release))
    errors.extend(validate.check_compiled_configuration(bundle))
    source_errors, parity = _verify_compiled_sources(root, bundle.cda)
    errors.extend(source_errors)
    query_dir, _, _, site_path = site_paths(root, release, selected_transaction(root), args.site_config)
    errors.extend(configured_source_errors(
        bundle.site, query_dir, site_path.parent, output_language=args.output_language,
        connection_allowed=not validate.check_site(bundle.site, bundle.cda),
    ))
    model, cda = bundle.model, bundle.cda
    csv_mapping, cda_mapping = bundle.csv_mapping, bundle.cda_mapping
    _out(f"{_msg('ui.model_datapoints')} {len(model.get('fields', {}))}")
    _out(f"CSV mapped: {sum(value is not None for value in csv_mapping.get('fields', {}).values())}")
    _out(f"CDA mapped: {sum(value is not None for value in cda_mapping.get('fields', {}).values())}")
    _out(f"CDA narrative-only mapped: {len(narrative_blocks(cda_mapping))}")
    _out(f"CDA target defaults: {len(cda_mapping.get('target_defaults', {}))}")
    try:
        completion_flavor = required_unmapped_null_flavor(cda_mapping)
    except ValueError:
        completion_flavor = "invalid"
    _out(f"{_msg('ui.required_unmapped_cda_leaves')} nullFlavor={completion_flavor}")
    _out(f"{_msg('ui.cda_unresolved_templates')} {len(cda.get('unresolved_templates', []))}")
    _print_source_parity(parity)
    print_build_degradation(bundle.model)
    return report_configuration(errors)


def _setup_integration_test_options(parser: argparse.ArgumentParser, translator: Translator) -> None:
    help_text = translator.text
    parser.add_argument("--output", required=True, help=help_text("cli.integration_output_help"))
    parser.add_argument("--scenario", default="valid-reference-cases", help=help_text("cli.integration_scenario_help"))
    parser.add_argument("--written-at", default="2026-06-01T12:00:00Z", help=help_text("cli.sqlite_fixture_written_at_help"))
    parser.add_argument("--receiver-url", help=help_text("cli.integration_receiver_help"))
    add_configuration_overrides(parser, translator, site=False)


_COMBINED_COMMANDS = (
    Command("check", "cli.check_help", cmd_check, add_configuration_overrides),
    Command("setup-integration-test", "cli.integration_help", cmd_setup_integration_test, _setup_integration_test_options),
)

# Retain the published command order in combined help and usage errors.
_LEGACY_ORDER = {name: index for index, name in enumerate((
        "init",
        "list-versions",
        "set-version",
        "list-transactions",
        "set-transaction",
        "fetch",
        "build",
        "propose-input",
        "init-cda-mapping",
        "init-site-config",
        "check",
        "check-cda-mapping",
        "setup-test",
        "setup-integration-test",
        "test-cda-mapping",
        "validate-cda",
        "check-input",
    "compile-deployment",
        "extract-source",
        "transform",
        "send",
        "run",
        "run-source",
        "status",
))}
_COMMANDS = sorted(
    (*SPECIFICATION_COMMANDS, *SITE_COMMANDS, *RUNTIME_COMMANDS, *_COMBINED_COMMANDS),
    key=lambda command: _LEGACY_ORDER.get(command.name, len(_LEGACY_ORDER)),
)


def parser(output_language: str = "en") -> argparse.ArgumentParser:
    return command_parser("decor2hl7", _COMMANDS, output_language)


def main(argv: Sequence[str] | None = None) -> int:
    return run_cli("decor2hl7", _COMMANDS, argv)

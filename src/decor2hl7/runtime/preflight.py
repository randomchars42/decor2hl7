"""Check a deployment using compiled models and reviewed configuration."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Mapping, Sequence

from .. import validate
from ..artifact_config import load_runtime_bundle, site_paths
from ..bindings import required_unmapped_null_flavor
from ..cda.narrative import narrative_blocks
from ..cli_support import workspace_root
from ..contracts import RuntimeBundle
from ..i18n import Translator, message as _msg
from ..ui import out as _out
from ..workspace import selected_release, selected_transaction
from . import source


def configured_source_errors(
    root: Path,
    release: Mapping[str, Any],
    bundle: RuntimeBundle,
    site_override: str | None,
    *,
    output_language: str,
) -> list[str]:
    errors: list[str] = []
    site = bundle.site
    source_config = site.get("source", {})
    if isinstance(source_config, Mapping) and source_config.get("adapter") in ("odbc", "sqlite"):
        site_dir, _, _, site_path = site_paths(
            root, release, selected_transaction(root), site_override
        )
        query_problems = source.query_errors(site, site_dir)
        errors.extend(query_problems)
        if not query_problems and not validate.check_site(site, bundle.cda):
            try:
                source.check_connection(
                    site, site_path.parent, output_language=output_language,
                )
                _out(Translator(output_language).text(
                    "cli.source_connection_ok", adapter=source_config["adapter"],
                ))
            except ValueError as error:
                errors.append(str(error))
    return errors


def print_bundle_summary(bundle: RuntimeBundle) -> None:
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


def print_build_degradation(bundle: RuntimeBundle) -> None:
    model = bundle.model
    closure = model.get("meta", {}).get("artifact_closure", {})
    unavailable = closure.get("unavailable_artifacts", []) if isinstance(closure, Mapping) else []
    if isinstance(unavailable, list) and unavailable:
        _out(f"build {_msg('ui.warning')} {len(unavailable)} {_msg('ui.unavailable_dependency_artifacts')}")


def report_configuration(errors: Sequence[str]) -> int:
    if errors:
        _out(_msg('ui.configuration_errors'))
        for message in errors:
            _out(f"  - {message}")
        return 1
    _out(_msg('ui.configuration_ok'))
    return 0


def cmd_check_deployment(args: argparse.Namespace) -> int:
    root = workspace_root(args)
    bundle = load_runtime_bundle(root, args.cda_mapping, args.site_config)
    errors = validate.check_compiled_configuration(bundle)
    errors.extend(configured_source_errors(
        root, selected_release(root), bundle,
        args.site_config, output_language=args.output_language,
    ))
    print_bundle_summary(bundle)
    print_build_degradation(bundle)
    return report_configuration(errors)

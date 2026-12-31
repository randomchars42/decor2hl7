"""Check compiled deployment integrity and local source access."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..cli_support import workspace_root
from ..contracts import SiteConfig
from ..i18n import Translator, message as _msg
from ..ui import out as _out
from .configuration import admit_deployment
from . import source


def configured_source_errors(
    site: SiteConfig,
    query_dir: Path,
    config_dir: Path,
    *,
    output_language: str,
    connection_allowed: bool = True,
) -> list[str]:
    errors: list[str] = []
    source_config = site.get("source", {})
    if isinstance(source_config, Mapping) and source_config.get("adapter") in ("odbc", "sqlite"):
        query_problems = source.query_errors(site, query_dir)
        errors.extend(query_problems)
        if not query_problems and connection_allowed:
            try:
                source.check_connection(
                    site, config_dir, output_language=output_language,
                )
                _out(Translator(output_language).text(
                    "cli.source_connection_ok", adapter=source_config["adapter"],
                ))
            except ValueError as error:
                errors.append(str(error))
    return errors


def print_build_degradation(model: Mapping[str, Any]) -> None:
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
    runtime = admit_deployment(root, args.deployment, args.site_config)
    bundle = runtime.compiled
    errors = configured_source_errors(
        runtime.site, runtime.directory, runtime.connection_dir,
        output_language=args.output_language,
    )
    _out(f"{runtime.release['key']} / {runtime.transaction['key']}")
    _out(f"{_msg('ui.model_datapoints')} {len(bundle.model.get('fields', {}))}")
    _out(f"CSV mapped: {sum(value is not None for value in bundle.csv_mapping.get('fields', {}).values())}")
    bindings = bundle.template.bindings
    _out(f"{_msg('ui.deployment_field_bindings')} {len(bindings.fields)}")
    _out(f"{_msg('ui.deployment_structure_bindings')} {len(bindings.structures)}")
    _out(f"CDA target defaults: {len(bindings.target_defaults)}")
    _out(f"{_msg('ui.required_unmapped_cda_leaves')} nullFlavor={bindings.required_null_flavor}")
    _out(f"{_msg('ui.cda_unresolved_templates')} {len(bundle.cda.get('unresolved_templates', []))}")
    print_build_degradation(bundle.model)
    return report_configuration(errors)

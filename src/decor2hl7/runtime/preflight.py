"""Load the execution products and check local source access."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Mapping, Sequence

from ..i18n import Translator, message as _msg
from ..ui import out as _out
from .configuration import load_execution
from . import source


def configured_source_errors(
    site: Mapping[str, Any],
    query_dir: Path,
    config_dir: Path,
    *,
    output_language: str,
) -> list[str]:
    errors: list[str] = []
    source_config = site.get("input", {})
    if isinstance(source_config, Mapping) and source_config.get("adapter") in ("odbc", "sqlite"):
        query_problems = source.query_errors(site, query_dir)
        errors.extend(query_problems)
        if not query_problems:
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


def report_configuration(errors: Sequence[str]) -> int:
    if errors:
        _out(_msg('ui.configuration_errors'))
        for message in errors:
            _out(f"  - {message}")
        return 1
    _out(_msg('ui.configuration_ok'))
    return 0


def cmd_check_runtime(args: argparse.Namespace) -> int:
    runtime = load_execution(args.template_dir, args.site_config, args.connections, source=True)
    errors = configured_source_errors(
        runtime.site, runtime.query_dir, runtime.connection_dir,
        output_language=args.output_language,
    )
    _out(f"{runtime.release['key']} / {runtime.transaction['key']}")
    _out(f"{_msg('ui.model_datapoints')} {len(runtime.model.get('fields', {}))}")
    _out(f"Input mapped: {len(runtime.site['input']['fields'])}")
    bindings = runtime.template.bindings
    _out(f"{_msg('ui.deployment_field_bindings')} {len(bindings.fields)}")
    _out(f"{_msg('ui.deployment_structure_bindings')} {len(bindings.structures)}")
    _out(f"CDA target defaults: {len(bindings.target_defaults)}")
    _out(f"{_msg('ui.required_unmapped_cda_leaves')} nullFlavor={bindings.required_null_flavor}")
    return report_configuration(errors)

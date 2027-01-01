"""Publish the site-independent execution artifacts after portable mapping review."""
from __future__ import annotations

import argparse
from pathlib import Path
import tempfile
from typing import Any, Mapping

from ..lib.io import require_path, load_json, write_json
from .bundle import cda_mapping_path, admit_mapping
from ..lib.handoff import INPUT_DEFINITION, TEMPLATE
from .handoff import compile_handoff
from ..cli_support import workspace_root
from .cda_contracts import cda_model
from .dataset_contract import dataset_model
from .contracts import target_mapping
from ..i18n import message as _msg
from .workspace import selected_release, selected_transaction
from .workspace import transaction_model_dir
from ..ui import out as _out


def portable_mapping_errors(
    model: Mapping[str, Any], cda: Mapping[str, Any], mapping: Mapping[str, Any],
) -> list[str]:
    from . import validation

    return [*validation.verify_compiled_cda(cda), *validation.check_mapping(model, cda, mapping)]


def compile_template(
    root: Path, destination: Path, *, cda_mapping_override: str | Path | None = None,
    catalogue: bool = False, output_language: str = "en",
) -> None:
    """Validate the portable mapping, then publish the canonical input definition and execution template."""
    if destination.exists() or destination.is_symlink():
        raise ValueError(_msg("ui.deployment_output_exists", path=destination))
    release, transaction = selected_release(root), selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    model = dataset_model(load_json(require_path(model_dir / "model.json")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json")))
    mapping_path = cda_mapping_path(root, release, transaction, cda_mapping_override)
    mapping = target_mapping(load_json(require_path(mapping_path)))
    admit_mapping(mapping_path, release, transaction, model, cda)
    errors = portable_mapping_errors(model, cda, mapping)
    if errors:
        raise ValueError("\n".join(errors))
    definition, template = compile_handoff(release, transaction, model, cda, mapping)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{destination.name}-", dir=destination.parent) as temp:
        staging = Path(temp)
        for name, value in ((INPUT_DEFINITION, definition), (TEMPLATE, template)):
            write_json(staging / name, value)
        if catalogue:
            from .catalogue import CATALOGUE, render_input_catalogue
            (staging / CATALOGUE).write_text(
                render_input_catalogue(definition, output_language=output_language), encoding="utf-8",
            )
        if destination.exists() or destination.is_symlink():
            raise ValueError(_msg("ui.deployment_output_exists", path=destination))
        staging.rename(destination)


def cmd_compile_template(args: argparse.Namespace) -> int:
    destination = Path(args.output).expanduser().resolve()
    compile_template(workspace_root(args), destination, cda_mapping_override=args.cda_mapping,
                     catalogue=args.catalogue, output_language=args.output_language)
    _out(_msg("cli.template_compiled", path=destination))
    return 0

"""Publish the site-independent execution artifacts after portable mapping review."""
from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import tempfile
from typing import Any, Mapping

from ..artifact_config import cda_mapping_path, require_path
from ..bindings import SITE_REQUIREMENT_CHANNELS, compile_bindings, site_requirement_targets
from ..bundle import admit_mapping
from ..cda.narrative import compile_narratives
from ..cda.render import compile_tree
from ..cda.template import PreparedTemplate, template_json
from ..cli_support import workspace_root
from ..contracts import cda_model, dataset_model, target_mapping
from ..hashing import json_digest
from ..i18n import message as _msg
from ..portable import read_identity
from ..workspace import load_json, selected_release, selected_transaction, transaction_model_dir, write_json
from ..ui import out as _out
from .execution_projection import execution_document, input_constraints, placeholder_constraints


def portable_mapping_errors(
    release: Mapping[str, Any], model: Mapping[str, Any], cda: Mapping[str, Any],
    mapping: Mapping[str, Any],
) -> list[str]:
    from . import validation
    from .mapping.fixtures import synthetic_site
    from ..code_mapping import code_mapping_defaults

    neutral_csv = {
        "version": 1, "join": {"column": "case_id"},
        "fields": {path: None for path in model.get("fields", {})},
    }
    errors = validation.verify_compiled_cda(cda)
    errors.extend(validation.check_config(
        model, cda, neutral_csv, mapping, code_mapping_defaults(model),
        synthetic_site(release, cda, mapping), require_site_configuration=False,
    ))
    return errors


def compile_template(
    root: Path, destination: Path, *, cda_mapping_override: str | Path | None = None,
) -> None:
    """Validate the portable mapping, then publish only execution constraints and the template."""
    if destination.exists() or destination.is_symlink():
        raise ValueError(_msg("ui.deployment_output_exists", path=destination))
    release, transaction = selected_release(root), selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    model = dataset_model(load_json(require_path(model_dir / "model.json")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json")))
    mapping_path = cda_mapping_path(root, release, transaction, cda_mapping_override)
    mapping = target_mapping(load_json(require_path(mapping_path)))
    admit_mapping(mapping_path, release, transaction, model, cda)
    errors = portable_mapping_errors(release, model, cda, mapping)
    if errors:
        raise ValueError("\n".join(errors))
    constraints = {
        "release": {key: release.get(key) for key in ("key", "date")},
        "transaction": {key: transaction.get(key) for key in ("key", "id", "effective_date")},
        "mapping_sha256": json_digest(mapping),
        "site_requirements": {
            name: channel for channel in sorted(SITE_REQUIREMENT_CHANNELS)
            for name in sorted(site_requirement_targets(cda, mapping, channels={channel}))
        },
        "dataset": input_constraints(model),
        "placeholders": placeholder_constraints(cda),
    }
    read_identity(constraints)
    tree = replace(compile_tree(cda), cda={"document": execution_document(cda)})
    template = template_json(PreparedTemplate(
        compile_bindings(model, cda, mapping), tree,
        compile_narratives(model, cda, mapping),
    ))
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{destination.name}-", dir=destination.parent) as temp:
        staging = Path(temp)
        for name, value in (("constraints.json", constraints), ("template.json", template)):
            write_json(staging / name, value)
        if destination.exists() or destination.is_symlink():
            raise ValueError(_msg("ui.deployment_output_exists", path=destination))
        staging.rename(destination)


def cmd_compile_template(args: argparse.Namespace) -> int:
    destination = Path(args.output).expanduser().resolve()
    compile_template(workspace_root(args), destination, cda_mapping_override=args.cda_mapping)
    _out(_msg("cli.template_compiled", path=destination))
    return 0

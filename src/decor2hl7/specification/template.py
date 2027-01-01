"""Publish the site-independent execution artifacts after portable mapping review."""
from __future__ import annotations

import argparse
from pathlib import Path
import tempfile
from typing import Any, Mapping

from ..lib.io import require_path
from .bundle import cda_mapping_path
from ..lib.portable import SITE_REQUIREMENT_CHANNELS, read_identity
from .bindings import compile_bindings, site_requirement_targets
from .bundle import admit_mapping
from .narrative import compile_narratives
from .tree import compile_tree
from ..cda.plans import PreparedTemplate, StructureSource
from ..cli_support import workspace_root
from ..cda.contracts import cda_model
from ..lib.contracts import dataset_model
from .contracts import target_mapping
from ..i18n import message as _msg
from ..lib.io import load_json, write_json
from ..lib.paths import selected_release, selected_transaction
from .workspace import transaction_model_dir
from ..ui import out as _out
from .execution_projection import input_constraints, placeholder_constraints, project_template
from ..lib.tree import Location
from ..cda.model import ValueRepresentationKind


def portable_mapping_errors(
    model: Mapping[str, Any], cda: Mapping[str, Any], mapping: Mapping[str, Any],
) -> list[str]:
    from . import validation

    return [*validation.verify_compiled_cda(cda), *validation.check_mapping(model, cda, mapping)]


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
    errors = portable_mapping_errors(model, cda, mapping)
    if errors:
        raise ValueError("\n".join(errors))
    site_requirements = {
        name: channel for channel in sorted(SITE_REQUIREMENT_CHANNELS)
        for name in sorted(site_requirement_targets(cda, mapping, channels={channel}))
    }
    prepared = project_template(PreparedTemplate(
        compile_bindings(model, cda, mapping), compile_tree(cda),
        compile_narratives(model, cda, mapping),
    ), site_requirements)
    identifier_targets = {
        rule.name for field in prepared.bindings.fields for rule in field.rules
        if rule.mode != "presence"
    }
    for structure in prepared.bindings.structures:
        if structure.kind != "for_each":
            identifier_targets.add(structure.target_name)
            for constants in structure.branch_constants:
                identifier_targets.update(constants)
    identifier_roots = sorted(
        name for name in identifier_targets
        if (prepared.bindings.targets[name].get("value_representation") or {}).get("kind") == ValueRepresentationKind.IDENTIFIER.value
        and not (prepared.bindings.targets[name].get("fixed") or {}).get("root")
    )
    constraints = {
        "release": {key: release.get(key) for key in ("key", "date")},
        "transaction": {key: transaction.get(key) for key in ("key", "id", "effective_date")},
        "site_requirements": site_requirements,
        "identifier_roots": identifier_roots,
        "dataset": input_constraints(model),
        "placeholders": placeholder_constraints(prepared.tree.cda),
    }
    read_identity(constraints)
    template = template_json(prepared)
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


def _source_row(source: StructureSource) -> dict[str, Any]:
    return {"path": source.path, "transform": source.transform}


def _location_key(location: Location) -> str:
    return ".".join(str(index) for index in location)


def template_json(template: PreparedTemplate) -> dict[str, Any]:
    """Encode the existing plans, preserving all execution-significant order."""
    binding, tree, narrative = template.bindings, template.tree, template.narratives
    target_names = {id(target): name for name, target in binding.targets.items()}

    def target_ref(target: Mapping[str, Any] | None) -> str | None:
        return target_names[id(target)] if target else None

    return {
        "bindings": {
            "fields": [
                {"path": field.path, "rules": [
                    {**vars(rule), "target": target_ref(rule.target)} for rule in field.rules
                ]}
                for field in binding.fields
            ],
            "structures": [
                {**vars(rule), "sources": [_source_row(source) for source in rule.sources],
                 "branch_constants": list(rule.branch_constants)}
                for rule in binding.structures
            ],
            "target_defaults": binding.target_defaults,
            "required_null_flavor": binding.required_null_flavor,
        },
        "tree": {
            "document": tree.cda["document"],
            "nodes": {
                _location_key(location): {
                    **{key: item for key, item in vars(node).items() if key != "subtree_targets"},
                    "ordered_children": [index for index, _ in node.ordered_children],
                    "representation_target": target_ref(node.representation_target),
                    "represented_attributes": sorted(node.represented_attributes),
                }
                for location, node in tree.nodes.items()
            },
            "repeat_sources": {
                _location_key(location): sources
                for location, sources in tree.repeat_sources.items()
            },
            "namespaces": tree.namespaces,
            "system_targets": tree.system_targets,
            "physical_roles": [
                (location, role, target_ref(target))
                for location, role, target in tree.physical_roles
            ],
            "companions": tree.companions,
            "replacement_following_names": (
                sorted(tree.replacement_following_names)
                if tree.replacement_following_names is not None else None
            ),
        },
        "narratives": {
            "sections": [vars(section) for section in narrative.sections],
            "activation_targets": narrative.activation_targets,
            "sources": [
                {key: value for key, value in {
                    **vars(source), "used_indices": sorted(source.used_indices),
                }.items() if key != "field"}
                for source in narrative.sources
            ],
            "coalesces": {
                name: (policy, [_source_row(source) for source in sources])
                for name, (policy, sources) in narrative.coalesces.items()
            },
            "links": [
                {**vars(link), "owner_targets": sorted(link.owner_targets)}
                for link in narrative.links
            ],
        },
    }

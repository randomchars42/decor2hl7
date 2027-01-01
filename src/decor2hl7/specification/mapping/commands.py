"""Review and rehearse the portable CDA mapping."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping

from ...lib.io import explicit_path, require_path
from ..bundle import cda_mapping_path
from ..bundle import admit_mapping, mapping_lock as _mapping_lock
from ...cli_support import workspace_root
from ..cda_contracts import cda_model
from ..dataset_contract import dataset_model
from ..contracts import target_mapping
from ...i18n import localized, message as _msg
from ...ui import out as _out, say as _say
from ...lib.io import load_json, write_json
from ..workspace import selected_release, selected_transaction
from ..workspace import transaction_model_dir, transaction_test_dir
from ..build import _print_source_parity, _report_coverage, _verify_compiled_sources


def _write_mapping_guides(
    destination: Path,
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    mapping: Mapping[str, Any],
    proposal: Mapping[str, Any],
    audit: Mapping[str, Any],
    *,
    output_language: str = "en",
) -> None:
    """Write guides for the actual reviewed mapping, retaining proposal evidence."""
    from .reports import (
        render_cda_mapping_extended_trees_markdown,
        render_cda_mapping_markdown,
        render_cda_mapping_trees_markdown,
    )

    rendered = {
        "cda-mapping.md": render_cda_mapping_markdown(
            model, cda, mapping, audit, output_language=output_language
        ),
        "cda-mapping-trees.md": render_cda_mapping_trees_markdown(
            model, cda, mapping, audit, output_language=output_language
        ),
        "cda-mapping-trees-extended.md": render_cda_mapping_extended_trees_markdown(
            model, cda, mapping, audit, output_language=output_language
        ),
    }
    from .review_report import render_mapping_details
    rendered["cda-mapping-details.md"] = render_mapping_details(
        model, cda, proposal, audit, mapping=mapping, output_language=output_language,
    )

    for guide_name, content in rendered.items():
        target = destination.parent / guide_name
        target.write_text(content, encoding="utf-8")
        _say((_msg('ui.updated')) + str(target))


def _merge_mapping_configuration_notes(
    source: Path,
    destination: Path,
    *,
    generated_notes: list[dict[str, Any]] | None = None,
) -> int:
    """Refresh generated provenance notes without changing reviewed mappings."""
    proposed = load_json(source)
    current = load_json(destination)
    proposed_notes = (
        generated_notes
        if generated_notes is not None
        else proposed.get("configuration_notes", [])
    )
    current_notes = current.get("configuration_notes", [])
    generated = [
        dict(item) for item in proposed_notes
        if isinstance(item, Mapping) and item.get("generated") is True
    ] if isinstance(proposed_notes, list) else []
    retained = [
        item for item in current_notes
        if not (isinstance(item, Mapping) and item.get("generated") is True)
    ] if isinstance(current_notes, list) else []
    merged = retained + generated
    if merged != current_notes:
        current["configuration_notes"] = merged
        write_json(destination, current, bom=True)
    return len(generated)


def cmd_init_cda_mapping(args: argparse.Namespace) -> int:
    root = workspace_root(args)
    release = selected_release(root)
    transaction = selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    source = require_path(
        model_dir / "cda-mapping.proposed.json", "run `decor2hl7-spec build` first"
    )
    model = dataset_model(load_json(require_path(model_dir / "model.json")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json")))
    destination = cda_mapping_path(
        root, release, transaction, getattr(args, "cda_mapping", None)
    )
    recovery_path = getattr(args, "recovery", None)
    if recovery_path:
        from ..recovery import read_recovery, restore_mapping
        from ..template import portable_mapping_errors

        lock = destination.parent / "mapping-lock.json"
        for path in (destination, lock):
            if path.exists() or path.is_symlink():
                raise ValueError(_msg("ui.recovery_output_exists", path=path))
        mapping = restore_mapping(read_recovery(explicit_path(recovery_path)), release, transaction,
                                  model, cda, load_json(source))
        errors = portable_mapping_errors(model, cda, target_mapping(mapping))
        if errors:
            raise ValueError("\n".join(errors))
        destination.parent.mkdir(parents=True, exist_ok=True)
        write_json(destination, mapping, bom=True)
        _say(_msg("ui.recovery_restored", path=destination))
    destination.parent.mkdir(parents=True, exist_ok=True)
    reset = bool(getattr(args, "reset", False))
    if recovery_path:
        created = False
    elif reset:
        write_json(destination, load_json(source), bom=True)
        created = False
        _say((_msg('ui.reset')) + str(destination))
    else:
        created = not destination.exists()
        if created:
            write_json(destination, load_json(source), bom=True)
    if created:
        _say((_msg('ui.created')) + str(destination))
    elif not reset and not recovery_path:
        from .analysis import _mapping_configuration_notes
        audit = load_json(require_path(model_dir / "mapping-audit.json"))
        notes = _merge_mapping_configuration_notes(
            source,
            destination,
            generated_notes=_mapping_configuration_notes(
                load_json(destination), audit, model, cda
            ),
        )
        changes = []
        if notes:
            changes.append(f"refreshed {notes} configuration note(s)")
        suffix = f" ({'; '.join(changes)})" if changes else ""
        _say((_msg('ui.kept')) + str(destination) + suffix)
        from .analysis import mapping_field_delta
        delta = mapping_field_delta(load_json(destination), load_json(source))
        _report_coverage(
            model, cda, audit, load_json(source), load_json(destination)
        )
        for path in delta["lost"]:
            _say((_msg('ui.review')) + str(path))
    mapping = load_json(destination)
    proposal = load_json(source)
    audit = load_json(require_path(model_dir / "mapping-audit.json"))
    _write_mapping_guides(
        destination, model, cda, mapping, proposal, audit,
        output_language=args.output_language,
    )
    lock = destination.parent / "mapping-lock.json"
    if reset or not lock.exists():
        write_json(lock, _mapping_lock(release, transaction, model, cda, mapping))
        _say(((_msg('ui.updated')) if reset else (_msg('ui.created'))) + str(lock))
    else:
        _say((_msg('ui.kept')) + str(lock))
    return 0


def cmd_check_cda_mapping(args: argparse.Namespace) -> int:
    """Validate the shareable dataset-to-CDA bundle without site CSV input."""
    from ..template import portable_mapping_errors
    from ..bindings import required_unmapped_null_flavor
    from ..narrative import narrative_blocks

    root = workspace_root(args)
    release = selected_release(root)
    transaction = selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    model = dataset_model(load_json(require_path(model_dir / "model.json", "run `decor2hl7-spec build`")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json", "run `decor2hl7-spec build`")))
    mapping_path = cda_mapping_path(root, release, transaction, args.cda_mapping)
    cda_mapping = target_mapping(load_json(require_path(mapping_path, "run `decor2hl7-spec init-cda-mapping`")))
    from ..retrieval.cache import verify_manifest
    from ..workspace import release_spec_dir

    errors = portable_mapping_errors(model, cda, cda_mapping)
    errors.extend(verify_manifest(release_spec_dir(root, release)))
    source_errors, parity = _verify_compiled_sources(root, cda)
    errors.extend(source_errors)
    try:
        admit_mapping(mapping_path, release, transaction, model, cda)
    except ValueError as error:
        errors.append(str(error))
    _out(f"CDA mapped: {sum(value is not None for value in cda_mapping.get('fields', {}).values())}")
    _out(f"CDA narrative-only mapped: {len(narrative_blocks(cda_mapping))}")
    _out(f"CDA target defaults: {len(cda_mapping.get('target_defaults', {}))}")
    _print_source_parity(parity)
    site_requirements = cda_mapping.get("site_requirements", {})
    site_requirements = (
        site_requirements if isinstance(site_requirements, Mapping) else {}
    )
    _out(f"{_msg('ui.cda_site_requirements')} {len(site_requirements)}")
    for name, rule in sorted(site_requirements.items()):
        channel = (
            str(rule.get("channel") or "?")
            if isinstance(rule, Mapping) else "?"
        )
        _out(f"{_msg('ui.site_config_required')} site.values[{name!r}] ({channel})")
    try:
        completion_flavor = required_unmapped_null_flavor(cda_mapping)
    except ValueError:
        completion_flavor = "invalid"
    _out(f"{_msg('ui.required_unmapped_cda_leaves')} nullFlavor={completion_flavor}")
    _out(f"mapping: {mapping_path}")
    if errors:
        _out((_msg('ui.cda_mapping_errors')))
        for message in errors:
            _out(f"  - {message}")
        return 1
    _out((_msg('ui.cda_mapping_ok')))
    return 0


def cmd_setup_test(args: argparse.Namespace) -> int:
    from .fixtures import setup_fixture
    from ..scenario import packaged_scenario

    root = workspace_root(args)
    release = selected_release(root)
    transaction = selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    model = dataset_model(load_json(require_path(model_dir / "model.json", "run `decor2hl7-spec build`")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json", "run `decor2hl7-spec build`")))
    mapping_path = cda_mapping_path(root, release, transaction, args.cda_mapping)
    cda_mapping = target_mapping(load_json(require_path(mapping_path, "run `decor2hl7-spec init-cda-mapping`")))
    test_dir = (
        explicit_path(args.test_dir) if args.test_dir
        else transaction_test_dir(root, release, transaction)
    )
    expected = setup_fixture(
        test_dir, release, transaction, model, cda, cda_mapping,
        force=args.force,
        scenario_dir=(
            explicit_path(args.scenario) if Path(args.scenario).expanduser().is_dir()
            else packaged_scenario(release["key"], transaction["key"], args.scenario)
        ),
    )
    _say(f"{_msg('ui.test_fixture')} {test_dir}")
    _say(f"{_msg('ui.authored_scenario_set')} {expected['scenario']['name']}")
    _say(f"{_msg('markdown.model_fields_represented_in_records')} {len(expected['represented_fields'])}")
    _say(f"{_msg('ui.cda_mapped_fields_covered_by_input')} {len(expected['mapped_fields'])}")
    return 0


def cmd_test_cda_mapping(args: argparse.Namespace) -> int:
    from .fixtures import run_fixture

    root = workspace_root(args)
    release = selected_release(root)
    transaction = selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    model = dataset_model(load_json(require_path(model_dir / "model.json", "run `decor2hl7-spec build`")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json", "run `decor2hl7-spec build`")))
    mapping_path = cda_mapping_path(root, release, transaction, args.cda_mapping)
    cda_mapping = target_mapping(load_json(require_path(mapping_path, "run `decor2hl7-spec init-cda-mapping`")))
    test_dir = (
        explicit_path(args.test_dir) if args.test_dir
        else transaction_test_dir(root, release, transaction)
    )
    require_path(test_dir / "expected.json", "run `decor2hl7-spec setup-test` first")
    out_dir = explicit_path(args.out) if args.out else test_dir / "out"
    result, status = run_fixture(
        root, mapping_path, test_dir, out_dir, model, cda, cda_mapping,
        output_language=args.output_language,
    )
    print(json.dumps({
        "status": result["status"],
        "documents": len(result["documents"]),
        "results": str(out_dir / "results.md"),
    }, ensure_ascii=False))
    return status

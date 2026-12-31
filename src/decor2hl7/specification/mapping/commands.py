"""Review and rehearse the portable CDA mapping."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Mapping

from ...artifact_config import cda_mapping_path, explicit_path, require_path
from ...bundle import admit_mapping, mapping_lock as _mapping_lock
from ...cli_support import workspace_root
from ...contracts import cda_model, dataset_model, target_mapping
from ...i18n import localized, message as _msg
from ...ui import copy_generated_guide, out as _out, say as _say
from ...workspace import (
    copy_if_missing, load_json, selected_release, selected_transaction,
    transaction_model_dir, transaction_test_dir, write_json,
)
from ..build import _print_source_parity, _report_coverage, _verify_compiled_sources


def _mapping_decisions_differ(
    current: Mapping[str, Any], proposed: Mapping[str, Any],
) -> bool:
    """Return whether reviewer-owned executable choices differ from proposal."""
    return any(
        current.get(key, {}) != proposed.get(key, {})
        for key in (
            "fields", "structures", "defaults", "target_defaults",
            "site_requirements", "field_reviews", "narratives",
        )
    )


def _write_mapping_guides(
    model_dir: Path,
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
    if not _mapping_decisions_differ(mapping, proposal):
        guide_sources = {
            "cda-mapping.md": "cda-mapping.proposed.md",
            "cda-mapping-details.md": "cda-mapping-details.md",
            "cda-mapping-trees.md": "cda-mapping-trees.md",
            "cda-mapping-trees-extended.md": "cda-mapping-trees-extended.md",
        }
        for guide_name, source_name in guide_sources.items():
            source = model_dir / source_name
            copy_generated_guide(source, destination.parent / guide_name)
        return

    from .reports import (
        render_accepted_cda_mappings_markdown,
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
    generated_details = require_path(
        model_dir / "cda-mapping-details.md"
    ).read_text(encoding="utf-8")
    accepted_start = max(
        generated_details.find((_msg('markdown.accepted_mappings') + '\n')),
        generated_details.find("# Akzeptierte mappings\n"),
    )
    analysis_candidates = [
        generated_details.find((_msg('markdown.datapoint_analysis') + '\n')),
        generated_details.find("# Datapoint-Analyse\n"),
    ]
    analysis_start = next(
        (index for index in analysis_candidates if index >= 0), -1
    )
    if 0 <= accepted_start < analysis_start:
        accepted = render_accepted_cda_mappings_markdown(
            model, cda, mapping, output_language=output_language
        ).rstrip()
        rendered["cda-mapping-details.md"] = (generated_details[:accepted_start]
                + accepted
                + "\n\n# Generated proposal evidence\n\n"
                + ('The following audit explains what the compiler could establish without reviewer decisions. It may therefore show a reviewed mapping above as unselected or non-executable in the ' + _msg('ui.generated') + 'proposal.\n\n')
                + generated_details[analysis_start:])
    else:
        rendered["cda-mapping-details.md"] = generated_details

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
        write_json(destination, current)
    return len(generated)


def cmd_init_cda_mapping(args: argparse.Namespace) -> int:
    root = workspace_root(args)
    release = selected_release(root)
    transaction = selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    source = require_path(
        model_dir / "cda-mapping.proposed.json", "run `decor2hl7 build` first"
    )
    model = dataset_model(load_json(require_path(model_dir / "model.json")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json")))
    destination = cda_mapping_path(
        root, release, transaction, getattr(args, "cda_mapping", None)
    )
    destination.parent.mkdir(parents=True, exist_ok=True)
    reset = bool(getattr(args, "reset", False))
    if reset:
        write_json(destination, load_json(source))
        created = False
        _say((_msg('ui.reset')) + str(destination))
    else:
        created = copy_if_missing(source, destination)
    if created:
        _say((_msg('ui.created')) + str(destination))
    elif not reset:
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
    audit = (
        load_json(require_path(model_dir / "mapping-audit.json"))
        if _mapping_decisions_differ(mapping, proposal)
        else {"fields": {}, "groups": {}}
    )
    _write_mapping_guides(
        model_dir, destination, model, cda, mapping, proposal, audit,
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
    from .. import validation as validate
    from ...bindings import required_unmapped_null_flavor
    from ...code_mapping import code_mapping_defaults
    from ...cda.narrative import narrative_blocks
    from .fixtures import synthetic_site

    root = workspace_root(args)
    release = selected_release(root)
    transaction = selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    model = dataset_model(load_json(require_path(model_dir / "model.json", "run `decor2hl7 build`")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json", "run `decor2hl7 build`")))
    mapping_path = cda_mapping_path(root, release, transaction, args.cda_mapping)
    cda_mapping = target_mapping(load_json(require_path(mapping_path, "run `decor2hl7 init-cda-mapping`")))
    neutral_csv = {
        "version": 1,
        "join": {"column": "case_id"},
        "fields": {path: None for path in model.get("fields", {})},
    }
    site = synthetic_site(release, cda, cda_mapping)
    errors = validate.verify_compiled_cda(cda)
    errors.extend(validate.check_config(
        model, cda, neutral_csv, cda_mapping, code_mapping_defaults(model), site,
        require_site_configuration=False,
    ))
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
        _out(f"{_msg('ui.site_config_required')} cda.{channel}[{name!r}]")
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
    model = dataset_model(load_json(require_path(model_dir / "model.json", "run `decor2hl7 build`")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json", "run `decor2hl7 build`")))
    mapping_path = cda_mapping_path(root, release, transaction, args.cda_mapping)
    cda_mapping = target_mapping(load_json(require_path(mapping_path, "run `decor2hl7 init-cda-mapping`")))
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
        ) if args.scenario else None,
    )
    _say(f"{_msg('ui.test_fixture')} {test_dir}")
    if args.scenario:
        _say(f"{_msg('ui.authored_scenario_set')} {expected['scenario']['name']}")
    _say(f"{_msg('ui.generated')}{len(expected['generated_fields'])} {_msg('ui.model_datapoint_columns')}")
    _say(f"{_msg('ui.cda_mapped_fields_covered_by_input')} {len(expected['mapped_fields'])}")
    return 0


def cmd_test_cda_mapping(args: argparse.Namespace) -> int:
    from .fixtures import run_fixture

    root = workspace_root(args)
    release = selected_release(root)
    transaction = selected_transaction(root)
    model_dir = transaction_model_dir(root, release, transaction)
    model = dataset_model(load_json(require_path(model_dir / "model.json", "run `decor2hl7 build`")))
    cda = cda_model(load_json(require_path(model_dir / "cda.json", "run `decor2hl7 build`")))
    mapping_path = cda_mapping_path(root, release, transaction, args.cda_mapping)
    cda_mapping = target_mapping(load_json(require_path(mapping_path, "run `decor2hl7 init-cda-mapping`")))
    test_dir = (
        explicit_path(args.test_dir) if args.test_dir
        else transaction_test_dir(root, release, transaction)
    )
    require_path(test_dir / "expected.json", "run `decor2hl7 setup-test` first")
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

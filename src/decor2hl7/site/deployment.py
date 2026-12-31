"""Compile one admitted site configuration into an immutable deployment directory."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any, Mapping

from .. import __version__, validate
from ..artifact_config import site_paths
from .configuration import load_reviewed_bundle
from ..bindings import compile_bindings
from ..cda.conformance import (
    VALIDATION_ARCHIVES, cda_core_dir, decor_core_dir, package_archive_path,
    validation_package_problems,
)
from ..cda.narrative import compile_narratives
from ..cda.render import compile_tree
from ..cda.template import PreparedTemplate, template_json
from ..deployment import MANIFEST, VERSION, file_checksums
from ..hashing import json_digest, sha256_file
from ..i18n import message as _msg
from ..source_config import query_path
from ..workspace import (
    load_json, release_spec_dir, selected_release, selected_transaction,
    transaction_model_dir, write_json,
)


def _site_policy(
    site: Mapping[str, Any], site_dir: Path, destination: Path,
) -> dict[str, Any]:
    """Freeze transformation policy and SQL, not private connection settings."""
    policy = {
        key: site[key] for key in (
            "version", "release", "timezone", "organization", "identifiers",
            "null_flavor", "input", "cda", "operation",
        ) if key in site
    }
    source = site.get("source")
    if isinstance(source, Mapping):
        source_policy = {
            key: source[key] for key in (
                "adapter", "written_at_column", "window_days", "require_snapshot_advance",
            ) if key in source
        }
        if source.get("adapter") in ("odbc", "sqlite"):
            queries = {}
            for index, (name, configured) in enumerate(source["queries"].items()):
                path = query_path(site_dir, name, configured)
                if not path.is_file():
                    raise ValueError(_msg("ui.deployment_query_missing", path=path))
                # No dependence on original SQL paths or source names as filenames.
                relative = f"sql/{index:04d}.sql"
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                # Read as extraction does (including UTF-8 BOM), check decoding,
                # and preserve exact bytes for provenance.
                contents = path.read_bytes()
                contents.decode("utf-8-sig")
                target.write_bytes(contents)
                queries[name] = relative
            source_policy["queries"] = queries
        policy["source"] = source_policy
    elif "source" in site:
        policy["source"] = source
    if "transport" in site:
        transport = site["transport"]
        policy["transport"] = {
            key: transport[key] for key in ("adapter", "timeout") if key in transport
        }
    return policy


def _copy_conformance(
    release_dir: Path, model_dir: Path, transaction: Mapping[str, Any], destination: Path,
) -> bool:
    """Keep the separate XSD/Schematron gate available when built assets exist."""
    validator_dir = model_dir / "conformance-validation"
    validator = validator_dir / "cda-template.xsl"
    if not validator.is_file() or not (release_dir / "validation").is_dir():
        # In-process dataset, CDA and assertion checks are always in the models.
        return False
    errors = validation_package_problems(release_dir)
    if errors:
        raise ValueError(_msg("ui.deployment_conformance_invalid", errors="\n".join(errors)))
    manifest_path = validator_dir / "validator-manifest.json"
    manifest = load_json(manifest_path)
    if manifest.get("transaction") != {
        key: transaction.get(key) for key in ("id", "effective_date")
    } or manifest.get("validator_sha256") != sha256_file(validator):
        raise ValueError(_msg("ui.deployment_validator_mismatch"))

    def copy(path: Path, relative: Path) -> None:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)

    # Reuse the pinned validation package layout and lock, without the
    # acquisition cache, compiler input or conformance diagnostic reports.
    lock_path = release_dir / "validation" / "package-lock.json"
    lock = load_json(lock_path)
    for path in (lock_path, *(package_archive_path(release_dir, package) for package in VALIDATION_ARCHIVES)):
        copy(path, path.relative_to(release_dir))
    for group, base in (("decor_core", decor_core_dir(release_dir)), ("cda_core", cda_core_dir(release_dir))):
        for relative in lock["extracted"][group]:
            path = base / relative
            copy(path, path.relative_to(release_dir))
    assets = destination / "conformance-validation"
    assets.mkdir()
    for path in (validator, manifest_path, *validator_dir.glob("DECOR-supported-datatypes*.xml")):
        shutil.copyfile(path, assets / path.name)
    if (validator_dir / "include").is_dir():
        if (validator_dir / "include").is_symlink():
            raise ValueError(_msg("ui.deployment_symlink", name="conformance-validation/include"))
        shutil.copytree(validator_dir / "include", assets / "include", symlinks=True)
    return True


def compile_deployment(
    root: Path, destination: Path,
    *, cda_mapping_override: str | Path | None = None,
    site_config_override: str | Path | None = None,
) -> None:
    """Admit and prepare once, then publish a new, checked set of products."""
    if destination.exists() or destination.is_symlink():
        raise ValueError(_msg("ui.deployment_output_exists", path=destination))
    release, transaction = selected_release(root), selected_transaction(root)
    if not isinstance(transaction.get("effective_date"), str) or not transaction["effective_date"]:
        raise ValueError(_msg("ui.deployment_transaction_date_required"))
    bundle = load_reviewed_bundle(root, cda_mapping_override, site_config_override)
    errors = validate.check_compiled_configuration(bundle)
    if errors:
        raise ValueError("\n".join(errors))
    # No database connection, input snapshot, clinical data or delivery state.
    template = PreparedTemplate(
        compile_bindings(bundle.model, bundle.cda, bundle.cda_mapping),
        compile_tree(bundle.cda),
        compile_narratives(bundle.model, bundle.cda, bundle.cda_mapping, bundle.site),
    )
    site_dir, _, _, _ = site_paths(root, release, transaction, site_config_override)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{destination.name}-", dir=destination.parent) as temp:
        staging = Path(temp)
        for name, product in (
            ("model.json", bundle.model), ("cda.json", bundle.cda),
            ("csv-mapping.json", bundle.csv_mapping), ("codes-mapping.json", bundle.codes_mapping),
            ("site.json", _site_policy(bundle.site, site_dir, staging)),
            ("template.json", template_json(template)),
        ):
            write_json(staging / name, product)
        conformance = _copy_conformance(
            release_spec_dir(root, release), transaction_model_dir(root, release, transaction),
            transaction, staging,
        )
        manifest = {
            "version": VERSION,
            "compiler": __version__,
            "release": {key: release.get(key) for key in ("key", "date")},
            "transaction": {key: transaction.get(key) for key in ("key", "id", "effective_date")},
            "mapping_sha256": json_digest(bundle.cda_mapping),
            "conformance": conformance,
            "files": file_checksums(staging),
        }
        write_json(staging / MANIFEST, manifest)
        # Directory rename publishes all products or none. Never replace a
        # reviewed or previously compiled deployment.
        if destination.exists() or destination.is_symlink():
            raise ValueError(_msg("ui.deployment_output_exists", path=destination))
        staging.rename(destination)

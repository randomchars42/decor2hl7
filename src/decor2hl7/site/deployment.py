"""Compile one admitted site configuration into an immutable deployment directory."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Mapping

from .. import __version__
from ..site_checks import check_site_configuration
from ..artifact_config import site_paths
from .configuration import load_reviewed_bundle
from ..bindings import compile_bindings
from ..cda.narrative import compile_narratives
from ..cda.render import compile_tree
from ..cda.template import PreparedTemplate, template_json
from ..deployment import MANIFEST, VERSION, file_checksums
from ..hashing import json_digest
from ..i18n import message as _msg
from ..source_config import query_path
from ..workspace import (
    selected_release, selected_transaction, write_json,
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
    errors = check_site_configuration(bundle)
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
        manifest = {
            "version": VERSION,
            "compiler": __version__,
            "release": {key: release.get(key) for key in ("key", "date")},
            "transaction": {key: transaction.get(key) for key in ("key", "id", "effective_date")},
            "mapping_sha256": json_digest(bundle.cda_mapping),
            "files": file_checksums(staging),
        }
        write_json(staging / MANIFEST, manifest)
        # Directory rename publishes all products or none. Never replace a
        # reviewed or previously compiled deployment.
        if destination.exists() or destination.is_symlink():
            raise ValueError(_msg("ui.deployment_output_exists", path=destination))
        staging.rename(destination)

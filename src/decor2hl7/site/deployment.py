"""Compile one admitted site configuration into an immutable deployment directory."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any, Mapping

from .. import __version__
from ..site_checks import check_site_configuration
from ..artifact_config import site_paths
from .configuration import load_site_bundle
from ..portable import PORTABLE_FILES, portable_directory
from ..deployment import MANIFEST, VERSION, file_checksums
from ..i18n import message as _msg
from ..source_config import query_path
from ..workspace import (
    write_json,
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
    *, portable_override: str | Path | None = None,
    site_config_override: str | Path | None = None,
) -> None:
    """Combine the already compiled portable files with checked site policy."""
    if destination.exists() or destination.is_symlink():
        raise ValueError(_msg("ui.deployment_output_exists", path=destination))
    portable = portable_directory(root, portable_override)
    bundle = load_site_bundle(root, portable, site_config_override)
    release, transaction = bundle.constraints["release"], bundle.constraints["transaction"]
    errors = check_site_configuration(
        bundle.model, bundle.placeholders, bundle.csv_mapping, bundle.codes_mapping,
        bundle.site, bundle.constraints["site_requirements"],
    )
    if errors:
        raise ValueError("\n".join(errors))
    site_dir, _, _, _ = site_paths(root, release, transaction, site_config_override)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{destination.name}-", dir=destination.parent) as temp:
        staging = Path(temp)
        for name in PORTABLE_FILES:
            shutil.copyfile(portable / name, staging / name)
        for name, product in (
            ("csv-mapping.json", bundle.csv_mapping), ("codes-mapping.json", bundle.codes_mapping),
            ("site.json", _site_policy(bundle.site, site_dir, staging)),
        ):
            write_json(staging / name, product)
        manifest = {
            "version": VERSION,
            "compiler": __version__,
            "release": release,
            "transaction": transaction,
            "mapping_sha256": bundle.constraints["mapping_sha256"],
            "files": file_checksums(staging),
        }
        write_json(staging / MANIFEST, manifest)
        if destination.exists() or destination.is_symlink():
            raise ValueError(_msg("ui.deployment_output_exists", path=destination))
        staging.rename(destination)

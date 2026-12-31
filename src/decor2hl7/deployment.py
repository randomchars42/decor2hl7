"""Checked on-disk contract for a site-compiled deployment.

Loading needs neither editable mapping review files nor setup packages.
Checksums establish integrity, not authenticity; use a trusted deployment.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Mapping

from .cda.template import PreparedTemplate, read_template
from .contracts import (
    CdaModel, CodeMapping, DatasetModel, InputMapping, SiteConfig,
    cda_model, code_mapping, dataset_model, input_mapping, site_config,
)
from .hashing import sha256_file
from .i18n import message as _msg
from .workspace import load_json

MANIFEST = "deployment.json"
VERSION = 1
PRODUCTS = frozenset({
    "model.json", "cda.json", "csv-mapping.json", "codes-mapping.json",
    "site.json", "template.json",
})


@dataclass(frozen=True)
class Deployment:
    manifest: Mapping[str, Any]
    model: DatasetModel
    cda: CdaModel
    csv_mapping: InputMapping
    codes_mapping: CodeMapping
    site: SiteConfig
    template: PreparedTemplate


def deployment_file(path: Path, name: str) -> Path:
    """Resolve a portable, in-bundle filename without following symlinks."""
    relative = PurePosixPath(name)
    if (
        not name or relative.is_absolute() or "\\" in name or ":" in name
        or ".." in relative.parts or relative.as_posix() != name
    ):
        raise ValueError(_msg("ui.deployment_path_invalid", name=repr(name)))
    candidate = path
    for part in relative.parts:
        candidate = candidate / part
        if candidate.is_symlink():
            raise ValueError(_msg("ui.deployment_symlink", name=name))
    return candidate


def file_checksums(directory: Path) -> dict[str, str]:
    files: dict[str, str] = {}
    for path in sorted(directory.rglob("*")):
        name = path.relative_to(directory).as_posix()
        if path.is_symlink():
            raise ValueError(_msg("ui.deployment_symlink", name=name))
        if path.is_file() and name != MANIFEST:
            files[name] = sha256_file(path)
        elif not path.is_dir() and name != MANIFEST:
            raise ValueError(_msg("ui.deployment_not_regular", name=name))
    return files


def _digest(value: object) -> bool:
    return (
        isinstance(value, str) and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def read_manifest(directory: Path) -> dict[str, Any]:
    manifest = load_json(deployment_file(directory, MANIFEST))
    if type(manifest.get("version")) is not int or manifest["version"] != VERSION:
        raise ValueError(_msg("ui.deployment_version"))
    for identity, keys in (
        ("release", ("key", "date")),
        ("transaction", ("key", "id", "effective_date")),
    ):
        selected = manifest.get(identity)
        if not isinstance(selected, dict) or set(selected) != set(keys) or not all(
            isinstance(selected.get(key), str) and selected[key] for key in keys
        ):
            raise ValueError(_msg("ui.deployment_identity", identity=identity))
        if selected["key"] in (".", "..") or any(char in selected["key"] for char in ("/", "\\", ":")):
            raise ValueError(_msg("ui.deployment_identity", identity=identity))
    if not _digest(manifest.get("mapping_sha256")):
        raise ValueError(_msg("ui.deployment_mapping_digest"))
    files = manifest.get("files")
    if not isinstance(files, dict) or not PRODUCTS <= files.keys():
        raise ValueError(_msg("ui.deployment_products_missing"))
    if type(manifest.get("conformance")) is not bool or not isinstance(manifest.get("compiler"), str):
        raise ValueError(_msg("ui.deployment_manifest_invalid"))
    if manifest["conformance"] and not {
        "validation/package-lock.json", "conformance-validation/cda-template.xsl",
        "conformance-validation/validator-manifest.json",
    } <= files.keys():
        raise ValueError(_msg("ui.deployment_products_missing"))
    for name, digest in files.items():
        if name == MANIFEST or not _digest(digest):
            raise ValueError(_msg("ui.deployment_checksum_invalid", name=repr(name)))
        deployment_file(directory, name)
    actual = file_checksums(directory)
    if files != actual:
        changed = sorted(name for name in set(files) | set(actual) if files.get(name) != actual.get(name))
        raise ValueError(_msg("ui.deployment_checksum_mismatch", names=", ".join(changed)))
    return manifest


def load_deployment(directory: Path) -> Deployment:
    """Read the exact products and restore the executable plan; do not recompile."""
    manifest = read_manifest(directory)
    model = dataset_model(load_json(directory / "model.json"), directory / "model.json")
    cda = cda_model(load_json(directory / "cda.json"), directory / "cda.json")
    csv_mapping = input_mapping(load_json(directory / "csv-mapping.json"))
    codes_mapping = code_mapping(load_json(directory / "codes-mapping.json"))
    site = site_config(load_json(directory / "site.json"))
    meta: Mapping[str, Any] = model.get("meta", {})
    for key, selected in (
        ("transaction_id", manifest["transaction"]["id"]),
        ("transaction_effective_date", manifest["transaction"]["effective_date"]),
    ):
        if key in meta and meta[key] != selected:
            raise ValueError(_msg("ui.deployment_model_mismatch", key=key))
    source = site.get("source") or {}
    if source.get("adapter") in ("odbc", "sqlite"):
        queries = source.get("queries")
        if not isinstance(queries, dict) or any(
            not isinstance(name, str) or name not in manifest["files"]
            or not name.startswith("sql/") for name in queries.values()
        ):
            raise ValueError(_msg("ui.deployment_queries_invalid"))
    template = read_template(load_json(directory / "template.json"), model, cda)
    return Deployment(manifest, model, cda, csv_mapping, codes_mapping, site, template)

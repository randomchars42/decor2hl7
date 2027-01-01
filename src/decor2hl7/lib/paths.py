"""Read workspace selection and resolve shared handoff directories."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping
from .io import load_json, explicit_path

SETTINGS = "decor2hl7.json"


def settings_path(root: Path) -> Path:
    return root / SETTINGS


def load_settings(root: Path) -> dict[str, Any]:
    path = settings_path(root)
    if not path.exists():
        raise ValueError(f"workspace is not initialized: missing {path}; run `decor2hl7 init`")
    return load_json(path)


def selected_release(root: Path) -> dict[str, Any]:
    release = load_settings(root).get("release")
    if not isinstance(release, dict) or not release.get("key") or not release.get("date"):
        raise ValueError("no release selected; run `decor2hl7 list-versions` and `decor2hl7 set-version <KEY>`")
    return dict(release)


def selected_transaction(root: Path) -> dict[str, Any]:
    transaction = load_settings(root).get("transaction")
    if not isinstance(transaction, dict) or not transaction.get("key") or not transaction.get("id"):
        raise ValueError("no transaction selected; run `decor2hl7 list-transactions` and `decor2hl7 set-transaction <KEY>`")
    return dict(transaction)


def release_site_dir(root: Path, release: Mapping[str, Any] | None = None) -> Path:
    release = dict(release or selected_release(root))
    return root / "site" / str(release["key"])


def transaction_site_dir(
    root: Path,
    release: Mapping[str, Any] | None = None,
    transaction: Mapping[str, Any] | None = None,
) -> Path:
    transaction = dict(transaction or selected_transaction(root))
    return release_site_dir(root, release) / str(transaction["key"])


def transaction_out_dir(
    root: Path,
    release: Mapping[str, Any] | None = None,
    transaction: Mapping[str, Any] | None = None,
) -> Path:
    release = dict(release or selected_release(root))
    transaction = dict(transaction or selected_transaction(root))
    return root / "out" / str(release["key"]) / str(transaction["key"])


def site_paths(
    root: Path,
    release: Mapping[str, Any],
    transaction: Mapping[str, Any],
    override: str | Path | None = None,
) -> tuple[Path, Path, Path, Path]:
    """Return bundle dir, CSV mapping, code mapping and site JSON paths.

    The default workspace keeps release-wide site.json one level above the
    transaction-specific CSV/code mappings.  An explicit bundle path keeps all
    three files together, which makes a local or test configuration portable.
    """
    if override is None:
        bundle = transaction_site_dir(root, release, transaction)
        return (
            bundle,
            bundle / "csv-mapping.json",
            bundle / "codes-mapping.json",
            release_site_dir(root, release) / "site.json",
        )
    path = explicit_path(override)
    if path.suffix:
        bundle = path.parent
        site = path
    else:
        bundle = path
        site = bundle / "site.json"
    return bundle, bundle / "csv-mapping.json", bundle / "codes-mapping.json", site

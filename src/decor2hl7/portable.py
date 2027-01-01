"""Contract for the specification-compiled, site-independent execution files."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .i18n import message as _msg
from .workspace import load_json

PORTABLE_FILES = ("constraints.json", "template.json")
SITE_REQUIREMENT_CHANNELS = frozenset({"values", "fallback_if_active"})


def portable_directory(root: Path, override: str | Path | None = None) -> Path:
    return Path(override).expanduser().resolve() if override is not None else root / "portable"


def read_identity(value: Mapping[str, Any]) -> None:
    for identity, keys in (
        ("release", ("key", "date")),
        ("transaction", ("key", "id", "effective_date")),
    ):
        selected = value.get(identity)
        if not isinstance(selected, dict) or set(selected) != set(keys) or not all(
            isinstance(selected.get(key), str) and selected[key] for key in keys
        ):
            raise ValueError(_msg("ui.deployment_identity", identity=identity))
        if selected["key"] in (".", "..") or any(char in selected["key"] for char in ("/", "\\", ":")):
            raise ValueError(_msg("ui.deployment_identity", identity=identity))


def read_constraints(directory: Path) -> dict[str, Any]:
    """Read identity, input definitions and placeholder constraints, not the tree."""
    value = load_json(directory / "constraints.json")
    read_identity(value)
    requirements = value.get("site_requirements")
    roots = value.get("identifier_roots")
    dataset, placeholders = value.get("dataset"), value.get("placeholders")
    if (
        not isinstance(roots, list)
        or any(not isinstance(root, str) or not root for root in roots)
        or not isinstance(dataset, dict)
        or not all(isinstance(dataset.get(key), dict) for key in ("meta", "fields", "groups"))
        or not isinstance(placeholders, dict)
        or not all(isinstance(placeholders.get(key), dict) for key in ("targets", "terminology_constraints"))
        or not isinstance(requirements, dict)
        or any(
            not isinstance(channel, str) or channel not in SITE_REQUIREMENT_CHANNELS
            for channel in requirements.values()
        )
    ):
        raise ValueError(_msg("ui.template_metadata_invalid"))
    meta = dataset["meta"]
    for key, identity_key in (
        ("transaction_id", "id"),
        ("transaction_effective_date", "effective_date"),
    ):
        if key in meta and meta[key] != value["transaction"][identity_key]:
            raise ValueError(_msg("ui.deployment_model_mismatch", key=key))
    return value

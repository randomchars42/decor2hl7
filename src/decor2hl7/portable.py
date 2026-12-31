"""Contract for the specification-compiled, site-independent execution files."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from .bindings import SITE_REQUIREMENT_CHANNELS
from .i18n import message as _msg
from .workspace import load_json

PORTABLE_FILES = ("model.json", "cda.json", "template.json")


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
    digest = value.get("mapping_sha256")
    if not isinstance(digest, str) or len(digest) != 64 or any(
        c not in "0123456789abcdef" for c in digest
    ):
        raise ValueError(_msg("ui.deployment_mapping_digest"))


def read_portable(directory: Path) -> dict[str, Any]:
    """Read identity, site placeholder names and the executable plan."""
    value = load_json(directory / "template.json")
    read_identity(value)
    requirements = value.get("site_requirements")
    if not isinstance(value.get("plans"), dict) or not isinstance(requirements, dict) or any(
        not isinstance(channel, str) or channel not in SITE_REQUIREMENT_CHANNELS for channel in requirements.values()
    ):
        raise ValueError(_msg("ui.template_metadata_invalid"))
    return value

"""Locate exact scenario data and define safe fixture filenames."""
from __future__ import annotations
import re
from pathlib import Path
from ..i18n import message as _msg

def packaged_scenario(release: str, transaction: str, name: str) -> Path:
    """Locate exact installed scenario data, without a nearest-version fallback."""
    for part in (release, transaction, name):
        if part in {".", ".."} or re.fullmatch(r"[A-Za-z0-9_.-]+", part) is None:
            raise ValueError(_msg("cli.integration_scenario_name", name=part))
    path = Path(__file__).parent / "scenarios" / release / transaction / name
    if not (path / "scenario.json").is_file():
        raise ValueError(_msg(
            "cli.integration_scenario_missing", name=name,
            release=release, transaction=transaction,
        ))
    return path


def case_filename_key(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower() or "repeat"
    return text[:56]

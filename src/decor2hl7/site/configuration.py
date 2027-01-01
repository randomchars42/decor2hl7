"""Read the canonical input definition and one authored site configuration."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from ..lib.handoff import read_input_definition, input_index
from ..lib.io import load_json, explicit_path
from ..lib.site_config import check_site_shape


def load_site_bundle(root: Path, portable: Path, site_override: str | Path | None = None) -> tuple[dict[str, Any], Path]:
    definition = read_input_definition(portable)
    spec = definition["specification"]
    path = explicit_path(site_override) if site_override is not None else root / "site" / spec["release"]["key"] / spec["transaction"]["key"] / "site.json"
    site = load_json(path)
    check_site_shape(site, definition, input_index(definition)["fields"])
    if site["input"]["adapter"] != "csv":
        for source in site["input"]["sources"].values():
            query = path.parent / source["path"]
            if not query.is_file():
                raise ValueError(f"source query file does not exist: {query}")
            query.read_bytes().decode("utf-8-sig")
    return site, path.parent

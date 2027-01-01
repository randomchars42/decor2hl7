"""Package the unchanged portable files and a single authored site mapping."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from .configuration import load_site_bundle
from ..lib.handoff import PORTABLE_FILES, portable_directory
from ..i18n import message as _msg
from ..lib.io import write_json


def compile_deployment(root: Path, destination: Path, *, portable_override: str | Path | None = None,
                       site_config_override: str | Path | None = None) -> None:
    if destination.exists() or destination.is_symlink():
        raise ValueError(_msg("ui.deployment_output_exists", path=destination))
    portable = portable_directory(root, portable_override)
    site, query_dir = load_site_bundle(root, portable, site_config_override)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{destination.name}-", dir=destination.parent) as temp:
        staging = Path(temp)
        for name in PORTABLE_FILES:
            shutil.copyfile(portable / name, staging / name)
        if site["input"]["adapter"] != "csv":
            for index, source in enumerate(site["input"]["sources"].values()):
                relative = f"sql/{index:04d}.sql"
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(query_dir / source["path"], target)
                source["path"] = relative
        write_json(staging / "site.json", site)
        if destination.exists() or destination.is_symlink():
            raise ValueError(_msg("ui.deployment_output_exists", path=destination))
        staging.rename(destination)

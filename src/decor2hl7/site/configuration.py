"""Load only the portable execution files and site-owned inputs."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..lib.io import require_path
from ..lib.paths import site_paths
from ..lib.contracts import (
    DatasetModel,
    InputMapping,
    CodeMapping,
    SiteConfig,
    input_mapping,
    code_mapping,
    site_config,
)
from ..lib.handoff import read_input_definition, input_model
from ..lib.io import load_json
from .validation import check_site_configuration
from ..lib.source_config import query_path
from ..i18n import message as _msg


@dataclass(frozen=True)
class SiteBundle:
    definition: dict[str, Any]
    model: DatasetModel
    csv_mapping: InputMapping
    codes_mapping: CodeMapping
    site: SiteConfig
    query_dir: Path


def load_site_bundle(root: Path, portable: Path, site_override: str | Path | None = None) -> SiteBundle:
    definition = read_input_definition(portable)
    query_dir, csv_path, codes_path, site_path = site_paths(
        root, definition["specification"]["release"], definition["specification"]["transaction"], site_override,
    )
    return SiteBundle(
        definition,
        input_model(definition),
        input_mapping(load_json(require_path(csv_path))),
        code_mapping(load_json(require_path(codes_path))),
        site_config(load_json(require_path(site_path))),
        query_dir,
    )

def validate_site_bundle(bundle: SiteBundle) -> None:
    errors = check_site_configuration(
        bundle.model, bundle.definition, bundle.csv_mapping, bundle.codes_mapping, bundle.site,
    )
    if errors:
        raise ValueError("\n".join(errors))
    source: Any = bundle.site.get("source", {})
    if source.get("adapter") in ("odbc", "sqlite"):
        for name, configured in source["queries"].items():
            path = query_path(bundle.query_dir, name, configured)
            if not path.is_file():
                raise ValueError(_msg("ui.deployment_query_missing", path=path))
            path.read_bytes().decode("utf-8-sig")

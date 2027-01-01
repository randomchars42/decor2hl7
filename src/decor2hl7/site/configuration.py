"""Load only the portable execution files and site-owned inputs."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..lib.io import require_path
from ..lib.paths import site_paths
from ..cda.contracts import CdaModel, cda_model
from ..lib.contracts import (
    DatasetModel,
    InputMapping,
    CodeMapping,
    SiteConfig,
    dataset_model,
    input_mapping,
    code_mapping,
    site_config,
)
from ..lib.portable import read_constraints
from ..lib.io import load_json
from .validation import check_site_configuration
from ..lib.source_config import query_path
from ..i18n import message as _msg


@dataclass(frozen=True)
class SiteBundle:
    constraints: dict[str, Any]
    model: DatasetModel
    placeholders: CdaModel
    csv_mapping: InputMapping
    codes_mapping: CodeMapping
    site: SiteConfig
    query_dir: Path


def load_site_bundle(root: Path, portable: Path, site_override: str | Path | None = None) -> SiteBundle:
    constraints = read_constraints(portable)
    query_dir, csv_path, codes_path, site_path = site_paths(
        root, constraints["release"], constraints["transaction"], site_override,
    )
    return SiteBundle(
        constraints,
        dataset_model(constraints["dataset"]),
        cda_model(constraints["placeholders"]),
        input_mapping(load_json(require_path(csv_path))),
        code_mapping(load_json(require_path(codes_path))),
        site_config(load_json(require_path(site_path))),
        query_dir,
    )

def validate_site_bundle(bundle: SiteBundle) -> None:
    errors = check_site_configuration(
        bundle.model, bundle.placeholders, bundle.csv_mapping, bundle.codes_mapping,
        bundle.site, bundle.constraints["site_requirements"],
        identifier_roots=bundle.constraints["identifier_roots"],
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

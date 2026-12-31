"""Load only the portable execution files and site-owned inputs."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..artifact_config import require_path, site_paths
from ..contracts import CdaModel, DatasetModel, InputMapping, CodeMapping, SiteConfig, cda_model, dataset_model, input_mapping, code_mapping, site_config
from ..portable import read_constraints
from ..workspace import load_json


@dataclass(frozen=True)
class SiteBundle:
    constraints: dict[str, Any]
    model: DatasetModel
    placeholders: CdaModel
    csv_mapping: InputMapping
    codes_mapping: CodeMapping
    site: SiteConfig


def load_site_bundle(root: Path, portable: Path, site_override: str | Path | None = None) -> SiteBundle:
    constraints = read_constraints(portable)
    _, csv_path, codes_path, site_path = site_paths(
        root, constraints["release"], constraints["transaction"], site_override,
    )
    return SiteBundle(
        constraints,
        dataset_model(constraints["dataset"]),
        cda_model(constraints["placeholders"]),
        input_mapping(load_json(require_path(csv_path))),
        code_mapping(load_json(require_path(codes_path))),
        site_config(load_json(require_path(site_path))),
    )

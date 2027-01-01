"""Load the named execution products of a trusted site deployment."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ..cda.plans import PreparedTemplate
from .template import read_template
from ..lib.contracts import (
    CodeMapping,
    DatasetModel,
    InputMapping,
    SiteConfig,
    code_mapping,
    dataset_model,
    input_mapping,
    site_config,
)
from ..lib.io import json_digest
from ..i18n import message as _msg
from ..lib.portable import read_constraints
from ..lib.source_config import query_path
from ..lib.io import load_json


@dataclass(frozen=True)
class Deployment:
    release: Mapping[str, Any]
    transaction: Mapping[str, Any]
    model: DatasetModel
    csv_mapping: InputMapping
    codes_mapping: CodeMapping
    site: SiteConfig
    template: PreparedTemplate
    execution_digest: str


def load_deployment(directory: Path) -> Deployment:
    """Load execution products directly, without recompilation or an inventory."""
    constraints = read_constraints(directory)
    model = dataset_model(constraints["dataset"], directory / "constraints.json")
    csv_mapping = input_mapping(load_json(directory / "csv-mapping.json"))
    codes_mapping = code_mapping(load_json(directory / "codes-mapping.json"))
    site = site_config(load_json(directory / "site.json"))
    source = site.get("source") or {}
    if source.get("adapter") in ("odbc", "sqlite"):
        queries = source.get("queries")
        if not isinstance(queries, dict):
            raise ValueError(_msg("ui.deployment_queries_invalid"))
        sql_dir = directory.resolve() / "sql"
        for name, configured in queries.items():
            if not isinstance(configured, str) or not configured.startswith("sql/"):
                raise ValueError(_msg("ui.deployment_queries_invalid"))
            path = query_path(directory, name, configured)
            if not path.is_relative_to(sql_dir):
                raise ValueError(_msg("ui.deployment_queries_invalid"))
            if not path.is_file():
                raise ValueError(_msg("ui.deployment_query_missing", path=path))
    template_data = load_json(directory / "template.json")
    template = read_template(template_data, model, constraints["placeholders"])
    # Used only for document change detection, not for admitting or verifying
    # a deployment. Fingerprint the actual data loaded for execution.
    execution_digest = json_digest({"constraints": constraints, "template": template_data})
    return Deployment(
        constraints["release"], constraints["transaction"], model, csv_mapping,
        codes_mapping, site, template, execution_digest,
    )

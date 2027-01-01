"""Load the named execution products of a trusted site deployment."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .plans import PreparedTemplate
from .template import read_template
from ..lib.io import json_digest
from ..i18n import message as _msg
from ..lib.handoff import input_index, read_input_definition, TEMPLATE
from ..lib.site_config import check_site_shape
from ..lib.io import load_json


@dataclass(frozen=True)
class Deployment:
    release: Mapping[str, Any]
    transaction: Mapping[str, Any]
    model: dict[str, Any]
    site: dict[str, Any]
    template: PreparedTemplate
    execution_digest: str


def load_deployment(directory: Path) -> Deployment:
    """Load execution products directly, without recompilation or an inventory."""
    definition = read_input_definition(directory)
    model = input_index(definition)
    site = load_json(directory / "site.json")
    check_site_shape(site, definition, model["fields"])
    check_query_paths(directory, site)
    template_data = load_json(directory / TEMPLATE)
    template = read_template(definition, template_data, model)
    # Used only for document change detection, not for admitting or verifying
    # a deployment. Fingerprint the actual data loaded for execution.
    execution_digest = json_digest({"input_definition": definition, "template": template_data})
    return Deployment(
        definition["specification"]["release"], definition["specification"]["transaction"], model, site, template, execution_digest,
    )


def check_query_paths(directory: Path, site: Mapping[str, Any]) -> None:
    """Require query paths to remain inside the deployment SQL directory."""
    if site["input"]["adapter"] != "csv":
        sql_dir = directory.resolve() / "sql"
        for source in site["input"]["sources"].values():
            path = (directory / source["path"]).resolve()
            if not path.is_relative_to(sql_dir):
                raise ValueError(_msg("ui.deployment_queries_invalid"))
            if not path.is_file():
                raise ValueError(_msg("ui.deployment_query_missing", path=path))

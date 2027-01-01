"""Read explicit execution files and only the applicable local connections."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, TYPE_CHECKING

from ..lib.handoff import INPUT_DEFINITION, TEMPLATE, read_input_definition, input_index, shape, object_at
from ..lib.io import load_json, json_digest
from ..lib.site_config import check_site_shape, check_site_input, check_query_files
from ..i18n import message
from .source_config import ODBC_LOGIN_FIELDS
from .transport_config import configuration_error

if TYPE_CHECKING:
    from .plans import PreparedTemplate


def outside_artifacts(path: Path, directory: Path) -> None:
    if path.resolve().is_relative_to(directory.resolve()):
        raise ValueError(message("ui.output_inside_artifacts", path=path))


def local_connections(path: Path | None) -> dict[str, Any]:
    local = load_json(path) if path is not None else {}
    shape(local, "connections.json", "", "source transport")
    return local


def source_connection(site: Mapping[str, Any], local: Mapping[str, Any]) -> dict[str, Any]:
    adapter = site["input"]["adapter"]
    value = object_at(local.get("source", {}), "connections.source")
    fields = "database" if adapter == "sqlite" else "database dsn_env " + " ".join(ODBC_LOGIN_FIELDS) if adapter == "odbc" else ""
    shape(value, "connections.source", "", fields)
    return dict(value)


def transport_policy(site: dict[str, Any], local: Mapping[str, Any], directory: Path) -> None:
    pinned = site.get("transport", {})
    value = object_at(local.get("transport", {}), "connections.transport")
    shape(value, "connections.transport", "", "url headers directory")
    if value and not pinned:
        raise ValueError("a local transport requires a declared site adapter")
    if pinned:
        site["transport"] = {**value, **pinned}
        if error := configuration_error(site, require_destination=False):
            raise ValueError(error)
        if pinned["adapter"] == "spool" and value.get("directory"):
            site["transport"]["directory"] = str((directory / Path(value["directory"]).expanduser()).resolve())


@dataclass(frozen=True)
class ExecutionInputs:
    release: Mapping[str, Any]
    transaction: Mapping[str, Any]
    model: dict[str, Any]
    site: dict[str, Any]
    template: PreparedTemplate
    execution_digest: str
    template_dir: Path
    query_dir: Path
    connection_dir: Path


def load_execution(template_dir: Path, site_config: Path, connections: Path | None = None, *,
                   source: bool = False) -> ExecutionInputs:
    from .template import read_template

    definition = read_input_definition(template_dir / INPUT_DEFINITION)
    model = input_index(definition)
    site = load_json(site_config)
    check_site_shape(site, definition, model["fields"])
    template_data = load_json(template_dir / TEMPLATE)
    template = read_template(definition, template_data, model)
    local = local_connections(connections)
    connection_dir = connections.parent if connections is not None else site_config.parent
    if source:
        check_query_files(site, site_config.parent)
        site["source"] = source_connection(site, local)
    transport_policy(site, local, connection_dir)
    return ExecutionInputs(
        definition["specification"]["release"], definition["specification"]["transaction"],
        model, site, template, json_digest({"input_definition": definition, "template": template_data}),
        template_dir, site_config.parent, connection_dir,
    )


def check_runtime_paths(root: Path, artifacts: Path, site: Mapping[str, Any],
                        release: Mapping[str, Any], transaction: Mapping[str, Any]) -> None:
    from .state import transaction_out_dir
    outside_artifacts(root, artifacts)
    outside_artifacts(root / "state", artifacts)
    outside_artifacts(transaction_out_dir(root, release, transaction), artifacts)
    transport = site.get("transport", {})
    if transport.get("adapter") == "spool" and transport.get("directory"):
        outside_artifacts(Path(transport["directory"]), artifacts)


def extraction_settings(input_definition: Path, site_config: Path, connections: Path) -> dict[str, Any]:
    definition = read_input_definition(input_definition)
    site = load_json(site_config)
    check_site_input(site, definition, input_index(definition)["fields"])
    check_query_files(site, site_config.parent)
    site["source"] = source_connection(site, local_connections(connections))
    return site


def delivery_settings(input_definition: Path, site_config: Path, connections: Path
                      ) -> tuple[Mapping[str, Any], Mapping[str, Any], dict[str, Any]]:
    definition = read_input_definition(input_definition)
    site = load_json(site_config)
    check_site_shape(site, definition, input_index(definition)["fields"])
    transport_policy(site, local_connections(connections), connections.parent)
    return definition["specification"]["release"], definition["specification"]["transaction"], site

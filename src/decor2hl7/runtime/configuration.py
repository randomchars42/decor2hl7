"""Admit a compiled deployment and attach only local connection settings."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ..lib.io import explicit_path
from .deployment import Deployment, load_deployment, check_query_paths
from ..i18n import message as _msg
from .source_config import ODBC_LOGIN_FIELDS
from .transport_config import configuration_error
from ..lib.io import load_json
from .state import state_dir
from ..lib.paths import transaction_out_dir


def deployment_directory(root: Path, override: str | Path | None = None) -> Path:
    directory = explicit_path(override) if override is not None else (root / "deployment").resolve()
    # The operational workspace must not write state/output into the immutable
    # product directory.
    outside_deployment(root, directory)
    return directory


def outside_deployment(path: Path, directory: Path) -> None:
    if path.resolve().is_relative_to(directory.resolve()):
        raise ValueError(_msg("ui.deployment_output_inside", path=path))


@dataclass(frozen=True)
class RuntimeDeployment:
    directory: Path
    compiled: Deployment
    site: dict[str, Any]
    connection_dir: Path
    input_directory: str | None

    @property
    def release(self) -> Mapping[str, Any]:
        return self.compiled.release

    @property
    def transaction(self) -> Mapping[str, Any]:
        return self.compiled.transaction


def _source_connection(compiled: Mapping[str, Any], local: Mapping[str, Any]) -> dict[str, Any]:
    from ..lib.handoff import shape, object_at
    adapter = compiled["input"]["adapter"]
    local_source = object_at(local.get("source", {}), "connections.source")
    fields = "database" if adapter == "sqlite" else "database dsn_env " + " ".join(ODBC_LOGIN_FIELDS) if adapter == "odbc" else ""
    shape(local_source, "connections.source", "", fields)
    return dict(local_source)


def _connection_policy(compiled: Mapping[str, Any], local: Mapping[str, Any]) -> dict[str, Any]:
    """Attach only local connections, never static mappings or policy overrides."""
    from ..lib.handoff import shape, object_at
    shape(local, "connections.json", "", "source transport input_directory")
    site = dict(compiled)
    site["source"] = _source_connection(compiled, local)
    pinned = compiled.get("transport", {})
    local_transport = object_at(local.get("transport", {}), "connections.transport")
    shape(local_transport, "connections.transport", "", "url headers directory")
    if local_transport and not pinned:
        raise ValueError("a local transport requires a declared deployment adapter")
    if pinned:
        site["transport"] = {**local_transport, **pinned}
        if error := configuration_error(site, require_destination=False):
            raise ValueError(error)
    return site


def admit_deployment(
    root: Path, deployment_override: str | Path | None = None,
    connection_override: str | Path | None = None,
) -> RuntimeDeployment:
    directory = deployment_directory(root, deployment_override)
    compiled = load_deployment(directory)
    local_path = explicit_path(connection_override) if connection_override is not None else root / "connections.json"
    local = load_json(local_path) if local_path.exists() or connection_override is not None else {}
    site = _connection_policy(compiled.site, local)
    outside_deployment(state_dir(root), directory)
    outside_deployment(transaction_out_dir(root, compiled.release, compiled.transaction), directory)
    transport = site.get("transport", {})
    if transport.get("adapter") == "spool" and transport.get("directory"):
        outside_deployment(root / Path(str(transport["directory"])).expanduser(), directory)
    input_directory = local.get("input_directory")
    if input_directory is not None and not isinstance(input_directory, str):
        raise ValueError("connections.input_directory must be text")
    return RuntimeDeployment(directory, compiled, site, local_path.parent, input_directory)


def extraction_settings(
    root: Path, deployment_override: str | Path | None, connection_override: str | Path | None,
) -> tuple[Path, dict[str, Any], Path]:
    """Admit only input and source-connection policy for standalone extraction."""
    from ..lib.handoff import read_input_definition, input_index, shape
    from ..lib.site_config import check_site_input

    directory = deployment_directory(root, deployment_override)
    definition = read_input_definition(directory)
    site = load_json(directory / "site.json")
    check_site_input(site, definition, input_index(definition)["fields"])
    check_query_paths(directory, site)
    local_path = explicit_path(connection_override) if connection_override is not None else root / "connections.json"
    local = load_json(local_path) if local_path.exists() or connection_override is not None else {}
    shape(local, "connections.json", "", "source transport input_directory")
    site["source"] = _source_connection(site, local)
    outside_deployment(state_dir(root), directory)
    return directory, site, local_path.parent

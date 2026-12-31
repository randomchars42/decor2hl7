"""Admit a compiled deployment and attach only local connection settings."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from ..artifact_config import explicit_path, site_paths
from ..contracts import SiteConfig, site_config
from ..deployment import Deployment, load_deployment
from ..i18n import message as _msg
from ..source_config import ODBC_LOGIN_FIELDS
from ..transport_config import configuration_error
from ..workspace import load_json, state_dir, transaction_out_dir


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
    site: SiteConfig
    connection_dir: Path

    @property
    def release(self) -> Mapping[str, Any]:
        return dict(self.compiled.manifest["release"])

    @property
    def transaction(self) -> Mapping[str, Any]:
        return dict(self.compiled.manifest["transaction"])


def _connection_policy(
    compiled: SiteConfig, local: Mapping[str, Any],
) -> SiteConfig:
    """Only connection fields remain live; all transformation policy is frozen."""
    site: dict[str, Any] = dict(compiled)
    source = dict(compiled.get("source") or {})
    adapter = source.get("adapter")
    local_source = local.get("source", {})
    if local_source is None:
        local_source = {}
    if not isinstance(local_source, Mapping):
        raise ValueError(_msg("ui.deployment_local_object", field="source"))
    if "adapter" in local_source and local_source["adapter"] != adapter:
        raise ValueError(_msg("ui.deployment_adapter_mismatch", field="source"))
    if adapter in ("sqlite", "odbc"):
        fields = ("database",) if adapter == "sqlite" else ("database", "dsn_env", *ODBC_LOGIN_FIELDS)
        source.update({key: local_source[key] for key in fields if key in local_source})
        site["source"] = source

    pinned_transport = dict(compiled.get("transport", {}))
    local_transport = local.get("transport", {})
    if not isinstance(local_transport, Mapping):
        raise ValueError(_msg("ui.deployment_local_object", field="transport"))
    if "adapter" in local_transport and local_transport["adapter"] != pinned_transport.get("adapter", "http-post"):
        raise ValueError(_msg("ui.deployment_adapter_mismatch", field="transport"))
    # Retain unknown local transport keys for the existing closed contract to
    # reject, but do not let local data change the compiled adapter or timeout.
    site["transport"] = {
        **{key: value for key, value in local_transport.items() if key not in ("adapter", "timeout")},
        **pinned_transport,
    }
    result = site_config(site)
    error = configuration_error(result, require_destination=False)
    if error:
        raise ValueError(error)
    return result


def admit_deployment(
    root: Path, deployment_override: str | Path | None = None,
    site_config_override: str | Path | None = None,
) -> RuntimeDeployment:
    directory = deployment_directory(root, deployment_override)
    compiled = load_deployment(directory)
    _, _, _, local_path = site_paths(
        root, compiled.manifest["release"], compiled.manifest["transaction"], site_config_override,
    )
    local = load_json(local_path) if local_path.exists() or site_config_override is not None else {}
    site = _connection_policy(compiled.site, local)
    outside_deployment(state_dir(root), directory)
    outside_deployment(transaction_out_dir(root, compiled.manifest["release"], compiled.manifest["transaction"]), directory)
    transport = site.get("transport", {})
    if transport.get("adapter") == "spool" and transport.get("directory"):
        outside_deployment(root / Path(str(transport["directory"])).expanduser(), directory)
    return RuntimeDeployment(directory, compiled, site, local_path.parent)

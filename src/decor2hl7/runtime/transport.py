"""Transport emitted documents through a bounded, site-selected adapter."""

from __future__ import annotations

import datetime as dt
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, Callable, Mapping

from .. import __version__
from ..workspace import load_json
from ..i18n import Translator
from ..transport_config import adapter_names as adapter_names, configured_name, transport_configuration


SendResult = tuple[bool, str]
SendAdapter = Callable[[Path, Mapping[str, Any]], SendResult]


def _http_post(path: Path, config: Mapping[str, Any]) -> SendResult:
    payload = path.read_bytes()
    headers = {
        "Content-Type": "application/xml; charset=utf-8",
        "User-Agent": f"decor2hl7/{__version__}",
    }
    headers.update({str(key): str(value) for key, value in config["headers"].items()})
    request = urllib.request.Request(
        str(config["url"]), data=payload, headers=headers, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=int(config["timeout"])) as response:
            status = getattr(response, "status", 200)
            return 200 <= status < 300, f"HTTP {status}"
    except OSError as error:
        return False, str(error)


def _spool_destination(path: Path, config: Mapping[str, Any]) -> Path:
    root = Path(str(config["directory"]))
    sidecar = path.with_suffix(".json")
    try:
        timestamp = load_json(sidecar)["prepared_at"]
        prepared = dt.datetime.fromisoformat(timestamp)
        if prepared.tzinfo is None:
            raise ValueError("missing timezone")
    except (KeyError, TypeError, ValueError, OSError) as error:
        raise ValueError(Translator().text("ui.spool_invalid_prepared_at", path=sidecar)) from error
    return root / prepared.astimezone(dt.timezone.utc).strftime("%Y-%m") / path.stem


def _identical_publication(final: Path, files: list[Path]) -> bool:
    return final.is_dir() and all(
        (final / item.name).is_file()
        and (final / item.name).read_bytes() == item.read_bytes()
        for item in files
    ) and sorted(item.name for item in final.iterdir()) == sorted(item.name for item in files)


def _spool(path: Path, config: Mapping[str, Any]) -> SendResult:
    try:
        final = _spool_destination(path, config)
    except (ValueError, OSError) as error:
        return False, str(error)
    sidecar = path.with_suffix(".json")
    files = [path, *([sidecar] if sidecar.is_file() else [])]
    if final.exists():
        if _identical_publication(final, files):
            return True, f"already published at {final}"
        return False, f"spool destination already exists with different content: {final}"

    final.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=f".{path.stem}-", dir=final.parent))
    try:
        for item in files:
            destination = temporary / item.name
            with destination.open("wb") as handle:
                handle.write(item.read_bytes())
                handle.flush()
                os.fsync(handle.fileno())
        temporary.rename(final)
        return True, f"published at {final}"
    except OSError as error:
        shutil.rmtree(temporary, ignore_errors=True)
        return False, str(error)


_SEND_ADAPTERS: dict[str, SendAdapter] = {"http-post": _http_post, "spool": _spool}


def _configured_adapter(
    site: Mapping[str, Any],
) -> tuple[SendAdapter | None, Mapping[str, Any] | None, str]:
    config, error = transport_configuration(site)
    if config is None:
        return None, None, error
    return _SEND_ADAPTERS[config["adapter"]], config, ""


def send(
    path: Path, site: Mapping[str, Any], *, workspace: Path | None = None,
) -> SendResult:
    """Send one document through the configured, built-in adapter."""
    adapter, config, error = _configured_adapter(site)
    if adapter is None or config is None:
        return False, error
    if configured_name(site) == "spool" and workspace is not None:
        configured = Path(str(config["directory"])).expanduser()
        if not configured.is_absolute():
            configured = workspace / configured
        config = {**config, "directory": str(configured.resolve())}
    return adapter(path, config)


def is_published(path: Path, site: Mapping[str, Any], *, workspace: Path) -> bool:
    """Inspect an existing local handover without publishing anything new."""
    if configured_name(site) != "spool":
        return False
    _, config, error = _configured_adapter(site)
    if config is None:
        raise ValueError(error)
    directory = Path(str(config["directory"])).expanduser()
    if not directory.is_absolute():
        directory = workspace / directory
    config = {**config, "directory": str(directory.resolve())}
    final = _spool_destination(path, config)
    sidecar = path.with_suffix(".json")
    return _identical_publication(final, [path, *([sidecar] if sidecar.is_file() else [])])

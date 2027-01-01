"""Shared source settings and query paths, without opening a connection."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from ..i18n import Translator


ODBC_SERVER_FIELDS = ("server", "driver")
ODBC_LOGIN_FIELDS = ("dsn", "username", "password", *ODBC_SERVER_FIELDS)


def _uses_odbc_login(config: Mapping[str, Any]) -> bool:
    return any(field in config for field in ODBC_LOGIN_FIELDS)


def _uses_odbc_server(config: Mapping[str, Any]) -> bool:
    return any(field in config for field in ODBC_SERVER_FIELDS)


def odbc_config_error(config: Mapping[str, Any], translator: Translator) -> str | None:
    fields: tuple[str, ...] = ("dsn_env",)
    if _uses_odbc_login(config):
        if config.get("dsn_env") is not None:
            return translator.text("ui.odbc_login_conflicts_with_env")
        if _uses_odbc_server(config):
            if config.get("dsn") is not None:
                return translator.text("ui.odbc_server_conflicts_with_dsn")
            fields = ("server", "database", "username", "password")
            if "driver" in config:
                fields += ("driver",)
        else:
            fields = ("dsn", "username", "password")
    for field in fields:
        value = config.get(field)
        if (
            not isinstance(value, str) or not value or "\0" in value
            or (field != "password" and not value.strip())
        ):
            return translator.text("ui.odbc_setting_requires_text", field=field)
    return None


def query_path(site_dir: Path, name: str, configured: Any) -> Path:
    value = str(configured or f"sql/{name}.sql")
    path = Path(value).expanduser()
    return path.resolve() if path.is_absolute() else (site_dir / path).resolve()

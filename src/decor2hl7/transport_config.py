"""Check the closed configuration contracts for the built-in transports."""

from __future__ import annotations

from typing import Any, Callable, Mapping
from urllib.parse import urlsplit


ConfigResult = tuple[dict[str, Any] | None, str]
ConfigValidator = Callable[[Mapping[str, Any], bool], ConfigResult]


def _http_post_config(config: Mapping[str, Any], require_destination: bool) -> ConfigResult:
    url = config.get("url")
    if require_destination and (not isinstance(url, str) or not url.strip()):
        return None, "transport.url is not configured"
    try:
        parsed = urlsplit(url if isinstance(url, str) else "")
        scheme = parsed.scheme
        hostname = parsed.hostname
    except ValueError:
        scheme = ""
        hostname = None
    if (require_destination or url not in (None, "")) and (scheme not in {"http", "https"} or not hostname):
        return None, "transport.url must be an absolute HTTP or HTTPS URL"

    timeout = config.get("timeout", 60)
    if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout < 1:
        return None, "transport.timeout must be a positive integer"

    headers = config.get("headers", {})
    if not isinstance(headers, Mapping):
        return None, "transport.headers must be an object"
    normalized_headers: dict[str, str] = {}
    for key, value in headers.items():
        if not isinstance(key, str) or not key or "\r" in key or "\n" in key:
            return None, "transport header names must be non-empty single-line strings"
        if not isinstance(value, (str, int, float, bool)):
            return None, f"transport.headers.{key} must be a scalar value"
        text = str(value)
        if "\r" in text or "\n" in text:
            return None, f"transport.headers.{key} must be a single-line value"
        normalized_headers[key] = text

    return {
        "adapter": "http-post",
        "url": url,
        "timeout": timeout,
        "headers": normalized_headers,
    }, ""


def _spool_config(config: Mapping[str, Any], require_destination: bool) -> ConfigResult:
    directory = config.get("directory")
    if (require_destination or directory not in (None, "")) and (not isinstance(directory, str) or not directory.strip()):
        return None, "transport.directory is not configured"
    return {"adapter": "spool", "directory": directory}, ""


_ADAPTERS: dict[
    str, tuple[frozenset[str], ConfigValidator]
] = {
    "http-post": (
        frozenset({"adapter", "url", "timeout", "headers"}),
        _http_post_config,
    ),
    "spool": (
        frozenset({"adapter", "directory"}),
        _spool_config,
    ),
}


def adapter_names() -> tuple[str, ...]:
    """Return the closed set of configured adapter names."""
    return tuple(sorted(_ADAPTERS))


def transport_configuration(
    site: Mapping[str, Any], *, require_destination: bool = True,
) -> ConfigResult:
    value = site.get("transport", {})
    if not isinstance(value, Mapping):
        return None, "transport must be an object"
    name = value.get("adapter", "http-post")
    if not isinstance(name, str) or name not in _ADAPTERS:
        available = ", ".join(adapter_names())
        return None, f"unknown transport.adapter {name!r}; available: {available}"

    allowed, validate = _ADAPTERS[name]
    unknown = sorted(str(key) for key in value if key not in allowed)
    if unknown:
        return (
            None,
            f"unsupported transport option(s) for {name}: {', '.join(unknown)}",
        )
    return validate(value, require_destination)


def configured_name(site: Mapping[str, Any]) -> str:
    value = site.get("transport", {})
    return str(value.get("adapter") or "http-post") if isinstance(value, Mapping) else ""


def configuration_error(site: Mapping[str, Any], *, require_destination: bool = True) -> str:
    """Validate the selected closed adapter contract without performing I/O."""
    _, error = transport_configuration(site, require_destination=require_destination)
    return error

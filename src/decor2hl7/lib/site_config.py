"""The single, source-neutral site input contract; no source access or credentials."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping
import re

from .handoff import shape, object_at, dataset_index, reference
from .transforms import validate_input_transform
from .domain import accepted_values, admitted_logical_values
from .site_values import construction_configuration_errors


def _text(value: Any, where: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{where}: expected non-empty text")


def _path(value: Any, where: str) -> None:
    _text(value, where)
    path = Path(value)
    if path.is_absolute() or '..' in path.parts or path == Path('.'):
        raise ValueError(f"{where}: expected a relative file path")


def check_aliases(path: str, aliases: Mapping[str, Any], field: Mapping[str, Any]) -> None:
    choices = set(accepted_values(field)) | set(admitted_logical_values(field))
    formal = field.get("formal_terminology", {}).get("status", "")
    coded = field.get("coded_domain", {}).get("status", "")
    for raw, value in aliases.items():
        explicit_code = (
            not choices and field.get("type") == "code"
            and formal in {"", "unbound", "unconstrained"}
            and coded not in {"referenced", "unresolved"}
            and isinstance(value, dict) and set(value) <= {"code", "codeSystem", "displayName"}
            and all(isinstance(item, str) for item in value.values())
            and value.get("code") and value.get("codeSystem")
        )
        if value is not None and str(value) not in choices and not explicit_code:
            raise ValueError(f"{path}: alias {raw!r} maps to unknown canonical value {value!r}")


def check_site_input(site: Mapping[str, Any], definition: Mapping[str, Any], fields: Mapping[str, Any]) -> None:
    """Validate the authored source mapping and parsing settings alone."""
    cfg = shape(site["input"], "input", "adapter case_source record_key sources fields",
                "extraction encoding delimiter decimal_separator empty_is_null null_values unit_aliases")
    adapter = cfg["adapter"]
    if adapter not in {"csv", "odbc", "sqlite"}:
        raise ValueError("unknown input adapter")
    _text(cfg["record_key"], "input.record_key")
    sources = object_at(cfg["sources"], "sources")
    reference(cfg["case_source"], sources, "case source")
    nodes, repeats = dataset_index(definition)
    for name, source in sources.items():
        if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise ValueError(f"invalid source name {name!r}")
        row = shape(source, name, "path cardinality", "record_key occurrences primary order_by")
        _path(row["path"], name)
        if row["cardinality"] not in {"1:1", "1:n"}:
            raise ValueError(f"{name}: invalid cardinality")
        _text(row.get("record_key", cfg["record_key"]), name)
        for group, column in object_at(row.get("occurrences", {}), "occurrences").items():
            reference(group, nodes, name)
            if "children" not in nodes[group] or not repeats[group] or repeats[group][-1] != group:
                raise ValueError(f"{name}: invalid occurrence key {group}")
            _text(column, group)
        if "primary" in row:
            primary = shape(row["primary"], name + '.primary', "column", "true_values required")
            _text(primary["column"], name)
            if "true_values" in primary and (not isinstance(primary["true_values"], list) or not all(isinstance(item, (str, bool, int, float)) for item in primary["true_values"])):
                raise ValueError(f"{name}: primary.true_values must be an array")
            if "required" in primary and type(primary["required"]) is not bool:
                raise ValueError(f"{name}: primary.required must be boolean")
        if not isinstance(row.get("order_by", []), list) or not all(isinstance(column, str) and column.strip() for column in row.get("order_by", [])):
            raise ValueError(f"{name}: order_by must be an array of column names")
    if sources[cfg["case_source"]]["cardinality"] != "1:1":
        raise ValueError("case source must have cardinality 1:1")
    if adapter == "csv" and "extraction" in cfg:
        raise ValueError("CSV input has no extraction policy")
    if adapter != "csv":
        extraction = shape(cfg.get("extraction"), "input.extraction", "written_at_column", "window_days require_snapshot_advance")
        _text(extraction["written_at_column"], "written_at_column")
        days = extraction.get("window_days", 90)
        if type(days) is not int or days < 1:
            raise ValueError("input.extraction.window_days must be a positive integer")
        if type(extraction.get("require_snapshot_advance", True)) is not bool:
            raise ValueError("input.extraction.require_snapshot_advance must be boolean")
    for name, raw in object_at(cfg["fields"], "field mappings").items():
        reference(name, fields, "field mapping")
        locator = shape(raw, name, "source column", "aliases parse_as transform")
        reference(locator["source"], sources, name)
        _text(locator["column"], name)
        if not set(repeats[name]) <= set(sources[locator["source"]].get("occurrences", {})):
            raise ValueError(f"{name}: missing explicit occurrence keys")
        if locator.get("parse_as") not in {None, "string", "text", "identifier", "datetime", "date", "boolean", "code", "quantity", "decimal", "integer", "count", "ordinal", "duration"}:
            raise ValueError(f"{name}: unknown parse_as")
        if reasons := validate_input_transform(locator.get("transform")):
            raise ValueError(f"{name}: {', '.join(reasons)}")
        check_aliases(name, object_at(locator.get("aliases", {}), name), fields[name])
    if "delimiter" in cfg and (not isinstance(cfg["delimiter"], str) or len(cfg["delimiter"]) != 1):
        raise ValueError("input.delimiter must be one character")
    if "encoding" in cfg:
        _text(cfg["encoding"], "input.encoding")
    if "decimal_separator" in cfg and cfg["decimal_separator"] not in (".", ","):
        raise ValueError("input.decimal_separator must be '.' or ','")
    if "empty_is_null" in cfg and type(cfg["empty_is_null"]) is not bool:
        raise ValueError("input.empty_is_null must be boolean")
    if "null_values" in cfg and (not isinstance(cfg["null_values"], list) or not all(isinstance(item, str) for item in cfg["null_values"])):
        raise ValueError("input.null_values must be an array of strings")
    for key, target in object_at(cfg.get("unit_aliases", {}), "unit_aliases").items():
        _text(key, "unit alias")
        _text(target, "unit alias")
    if "timezone" in site:
        _text(site["timezone"], "timezone")
    object_at(site.get("null_flavor", {}), "null_flavor")


def check_site_shape(value: Any, definition: Mapping[str, Any], fields: Mapping[str, Any]) -> None:
    """Admit all deployment policy; source-only checks use check_site_input."""
    site = shape(value, "site.json", "input", "timezone identifiers organization null_flavor operation values transport")
    check_site_input(site, definition, fields)
    for key in ("identifiers", "organization", "values"):
        object_at(site.get(key, {}), key)
    operation = shape(site.get("operation", {}), "operation", "", "failure_threshold")
    if type(operation.get("failure_threshold", 0)) is not int or operation.get("failure_threshold", 0) < 0:
        raise ValueError("operation.failure_threshold must be a non-negative integer")
    if "transport" in site:
        transport = shape(site["transport"], "transport", "adapter", "timeout")
        if transport["adapter"] not in {"spool", "http-post"}:
            raise ValueError("unknown transport adapter")
        if "timeout" in transport and (transport["adapter"] != "http-post" or type(transport["timeout"]) is not int or transport["timeout"] <= 0):
            raise ValueError("transport.timeout must be a positive integer for http-post")
    if errors := construction_configuration_errors(site, definition):
        raise ValueError("\n".join(errors))


def check_query_files(site: Mapping[str, Any], directory: Path) -> None:
    """Check user-authored SQL paths relative to site.json, not source data."""
    if site["input"]["adapter"] == "csv":
        return
    from ..i18n import message
    for source in site["input"]["sources"].values():
        path = (directory / source["path"]).resolve()
        if not path.is_relative_to(directory.resolve()):
            raise ValueError(message("ui.site_query_outside", path=path))
        if not path.is_file():
            raise ValueError(message("ui.deployment_query_missing", path=path))
        path.read_bytes().decode("utf-8-sig")

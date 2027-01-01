"""Checks of site-owned input mappings and configuration only."""
from __future__ import annotations

from typing import Any, Mapping, Iterable
from ..cda.site_values import construction_configuration_errors, construction_site_errors

from ..i18n import Translator
from ..lib.domain import accepted_values, admitted_logical_values
from ..lib.mapping import mapping_locator, model_mapping_errors
from ..lib.source_config import ODBC_LOGIN_FIELDS, odbc_config_error
from ..lib.transforms import validate_transform

def check_site(
    site: Mapping[str, Any], cda: Mapping[str, Any] | None = None,
    *, requirements: Mapping[str, str] | None = None,
) -> list[str]:
    errors: list[str] = []
    if "transport" in site:
        from ..lib.transport_config import configuration_error
        error = configuration_error(site, require_destination=False)
        if error:
            errors.append(error)
    errors.extend(construction_configuration_errors(site, cda, requirements=requirements))
    input_cfg = site.get("input", {})
    if isinstance(input_cfg, Mapping):
        unit_aliases = input_cfg.get("unit_aliases", {})
        if unit_aliases is not None and not isinstance(unit_aliases, Mapping):
            errors.append("site: input.unit_aliases must be an object")
        elif isinstance(unit_aliases, Mapping):
            for source, target in unit_aliases.items():
                if not str(source).strip() or not str(target).strip():
                    errors.append(
                        "site: input.unit_aliases must map non-empty unit "
                        "spellings to non-empty UCUM units"
                    )
        sources = input_cfg.get("sources", {})
        if sources is not None and not isinstance(sources, Mapping):
            errors.append("site: input.sources must be an object")
        elif isinstance(sources, Mapping):
            for name, spec in sources.items():
                if isinstance(spec, Mapping):
                    cardinality = str(spec.get("cardinality") or "1:1")
                    if cardinality not in {"1:1", "1:n"}:
                        errors.append(f"site: input.sources.{name}.cardinality must be 1:1 or 1:n")
                    occurrence_keys = spec.get("occurrence_keys", {})
                    if occurrence_keys is not None and not isinstance(occurrence_keys, Mapping):
                        errors.append(f"site: input.sources.{name}.occurrence_keys must be an object")
                    elif isinstance(occurrence_keys, Mapping):
                        for repeat, column in occurrence_keys.items():
                            if not str(repeat).strip() or not str(column).strip():
                                errors.append(f"site: input.sources.{name}.occurrence_keys must map non-empty repeat paths to columns")
                    order_by = spec.get("order_by", [])
                    if not isinstance(order_by, list) or not all(
                        isinstance(column, str) and column.strip()
                        for column in order_by
                    ):
                        errors.append(
                            f"site: input.sources.{name}.order_by must be a list of non-empty column names"
                        )
    source_cfg = site.get("source", {})
    if source_cfg is not None and not isinstance(source_cfg, Mapping):
        errors.append("site: source must be an object")
    elif isinstance(source_cfg, Mapping):
        adapter = source_cfg.get("adapter")
        allowed_source_keys = {
            "adapter", "dsn_env", "database", "written_at_column", "window_days",
            "queries", "require_snapshot_advance",
        }
        if adapter == "odbc":
            allowed_source_keys.update(ODBC_LOGIN_FIELDS)
        unknown = sorted(str(key) for key in source_cfg if key not in allowed_source_keys)
        if unknown:
            errors.append("site: unsupported source option(s): " + ", ".join(unknown))
        if adapter not in (None, "odbc", "sqlite"):
            errors.append(Translator().text("ui.source_adapter_invalid"))
        if adapter in ("odbc", "sqlite"):
            # Connection settings are optional here and required only during runtime preflight.
            if adapter == "sqlite" and "database" in source_cfg and (
                not isinstance(source_cfg["database"], str)
                or not source_cfg["database"].strip()
            ):
                errors.append(Translator().text("ui.sqlite_database_required"))
            if adapter == "odbc" and any(key in source_cfg for key in (*ODBC_LOGIN_FIELDS, "dsn_env")):
                odbc_error = odbc_config_error(source_cfg, Translator())
                if odbc_error:
                    errors.append(odbc_error)
            written_at_column = source_cfg.get("written_at_column")
            if not isinstance(written_at_column, str) or not written_at_column.strip():
                errors.append("site: source.written_at_column must be a non-empty string")
            days = source_cfg.get("window_days", 90)
            if isinstance(days, bool) or not isinstance(days, int) or days < 1:
                errors.append("site: source.window_days must be a positive integer")
            queries = source_cfg.get("queries")
            if not isinstance(queries, Mapping):
                errors.append("site: source.queries must be an object")
            else:
                configured_sources = (
                    input_cfg.get("sources", {})
                    if isinstance(input_cfg, Mapping) else {}
                )
                expected = set(configured_sources) if isinstance(configured_sources, Mapping) else set()
                actual = set(queries)
                for name in sorted(expected - actual):
                    errors.append(f"site: source.queries is missing {name!r}")
                for name in sorted(actual - expected):
                    errors.append(f"site: source.queries references unknown input source {name!r}")
                for name, path in queries.items():
                    if not isinstance(path, str) or not path.strip():
                        errors.append(f"site: source.queries[{name!r}] must be a non-empty path")
            advance = source_cfg.get("require_snapshot_advance", True)
            if not isinstance(advance, bool):
                errors.append("site: source.require_snapshot_advance must be boolean")
    operation = site.get("operation", {})
    if operation is not None and not isinstance(operation, Mapping):
        errors.append("site: operation must be an object")
    elif isinstance(operation, Mapping):
        threshold = operation.get("failure_threshold", 0)
        if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold < 0:
            errors.append("site: operation.failure_threshold must be a non-negative integer")
    return errors


def input_mapping_errors(
    model: Mapping[str, Any], csv_mapping: Mapping[str, Any],
    codes_mapping: Mapping[str, Any] | None,
) -> list[str]:
    errors: list[str] = []
    fields = set(model.get("fields", {}))
    if not isinstance(csv_mapping.get("fields", {}), Mapping):
        return ["csv-mapping: fields must be an object"]
    for path, value in csv_mapping.get("fields", {}).items():
        try:
            locator = mapping_locator(value)
        except ValueError as error:
            errors.append(f"csv-mapping: {path}: {error}")
            continue
        if locator is not None:
            parse_as = locator.get("parse_as")
            if parse_as and parse_as not in {
                "string", "text", "identifier", "datetime", "date", "boolean",
                "code", "quantity", "decimal", "integer", "count", "ordinal", "duration",
            }:
                errors.append(f"csv-mapping: {path} has unknown parse_as {parse_as!r}")
            for reason in validate_transform(locator.get("transform")):
                errors.append(f"csv-mapping: {path}: {reason}")
    if codes_mapping is not None:
        for path in sorted(set(codes_mapping.get("fields", {})) - fields):
            errors.append(f"codes-mapping: unknown model field {path}")
        for path, translations in codes_mapping.get("fields", {}).items():
            field = model.get("fields", {}).get(path, {})
            canonical = set(accepted_values(field)) | set(admitted_logical_values(field))
            formal = field.get("formal_terminology", {})
            formal_status = (
                str(formal.get("status") or "")
                if isinstance(formal, Mapping) else ""
            )
            coded_domain = field.get("coded_domain", {})
            coded_status = (
                str(coded_domain.get("status") or "")
                if isinstance(coded_domain, Mapping) else ""
            )
            if not isinstance(translations, Mapping):
                errors.append(f"codes-mapping: {path} must contain a JSON object")
                continue
            for raw, value in translations.items():
                explicit_unbound_code = (
                    not canonical
                    and field.get("type") == "code"
                    and formal_status in {"", "unbound", "unconstrained"}
                    and coded_status not in {"referenced", "unresolved"}
                    and isinstance(value, Mapping)
                    and isinstance(value.get("code"), str)
                    and bool(value.get("code"))
                    and isinstance(value.get("codeSystem"), str)
                    and bool(value.get("codeSystem"))
                    and all(
                        key in {"code", "codeSystem", "displayName"}
                        and isinstance(item, str)
                        for key, item in value.items()
                    )
                )
                if (
                    value is not None
                    and str(value) not in canonical
                    and not explicit_unbound_code
                ):
                    errors.append(f"codes-mapping: {path} maps {raw!r} to unknown canonical value {value!r}")
    return errors


def check_site_configuration(
    model: Mapping[str, Any], cda: Mapping[str, Any],
    csv_mapping: Mapping[str, Any], codes_mapping: Mapping[str, Any],
    site: Mapping[str, Any], requirements: Mapping[str, str],
    *, identifier_roots: Iterable[str] = (),
) -> list[str]:
    """Check site settings against the input and prepared placeholder contracts."""
    errors = model_mapping_errors(model, "csv-mapping", csv_mapping)
    errors.extend(input_mapping_errors(model, csv_mapping, codes_mapping))
    errors.extend(check_site(site, cda, requirements=requirements))
    sources = site.get("input", {}).get("sources", {})
    case_source = site.get("input", {}).get("case_source")
    if any(value is not None for value in csv_mapping.get("fields", {}).values()) and (not case_source or case_source not in sources):
        errors.append("site: input.case_source must name a configured source")
    for path, value in csv_mapping.get("fields", {}).items():
        locator = mapping_locator(value)
        if locator is not None and locator["source"] not in sources:
            errors.append(f"csv-mapping: {path} references unknown source {locator['source']!r}")
    errors.extend(construction_site_errors(cda, site, requirements, identifier_roots))
    return errors

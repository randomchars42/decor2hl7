"""Target-neutral scalar parsing and value normalization."""
from __future__ import annotations

import datetime as dt
import math
from decimal import Decimal, InvalidOperation
import re
from typing import Any, Mapping
from zoneinfo import ZoneInfo
from ..i18n import message as _msg
from ..lib.domain import accepted_values, admitted_logical_values
from ..lib.transforms import OMIT, validate_input_transform
from .transforms import apply_transform

def _null(flavor: str, raw: Any = None) -> dict[str, Any]:
    value: dict[str, Any] = {"nullFlavor": flavor}
    if raw not in (None, ""):
        value["raw"] = raw
    return value


def is_null(raw: Any, site: Mapping[str, Any]) -> bool:
    if raw is None:
        return True
    text = str(raw).strip()
    options = site.get("input", {})
    if options.get("empty_is_null", True) and not text:
        return True
    literals = {str(value).casefold() for value in options.get("null_values", ["NULL", "NA", "N/A"])}
    return text.casefold() in literals


def _parse_datetime(raw: str, field: Mapping[str, Any], site: Mapping[str, Any]) -> str:
    source = raw.strip()
    precision = str(field.get("precision") or "")
    minimum = precision.rstrip("!")
    if minimum in {"YMDHM", "YMDHMS"} and len(source) <= 10:
        raise ValueError(f"datetime value {raw!r} has no time of day")
    if len(source) <= 10:
        value = dt.date.fromisoformat(source)
        return value.isoformat()
    text = source.replace(" ", "T", 1)
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    value = dt.datetime.fromisoformat(text)
    if value.tzinfo is None:
        zone = str(site.get("timezone") or "Europe/Berlin")
        value = value.replace(tzinfo=ZoneInfo(zone))
    if precision == "YMD!":
        return value.date().isoformat()
    # Precision values without ``!`` are minima in the owner schema. Preserve
    # seconds/fractions supplied by the source instead of truncating them to
    # the minimum accepted precision.
    time_part = text.split("T", 1)[1] if "T" in text else ""
    clock = re.split(r"Z|[+-]\d\d:\d\d$", time_part, maxsplit=1)[0]
    timespec = (
        "microseconds" if "." in clock else
        "seconds" if clock.count(":") >= 2 else
        "minutes"
    )
    return value.isoformat(timespec=timespec)


def _parse_date(raw: str) -> str:
    return dt.date.fromisoformat(raw.strip()).isoformat()


def _parse_number(raw: str, site: Mapping[str, Any], integer: bool = False) -> int | float:
    text = raw.strip()
    separator = str(site.get("input", {}).get("decimal_separator") or ".")
    if separator == ",":
        text = text.replace(",", ".")
    try:
        number = Decimal(text)
    except InvalidOperation as error:
        raise ValueError(_msg('ui.numeric_invalid', raw=raw)) from error
    if not number.is_finite():
        raise ValueError(_msg('ui.numeric_finite', raw=raw))
    if integer and number != number.to_integral_value():
        raise ValueError(_msg('ui.numeric_integral', raw=raw))
    if number == number.to_integral_value():
        return int(number)
    result = float(number)
    if not math.isfinite(result) or (result == 0 and number != 0):
        raise ValueError(_msg('ui.numeric_range', raw=raw))
    return result


_NUMBER_TOKEN = r"[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:[eE][+-]?\d+)?"
_QUANTITY_RANGE = re.compile(
    rf"^\s*({_NUMBER_TOKEN})\s*(?:\.\.|[-–—])\s*({_NUMBER_TOKEN})(?:\s*(.*?))?\s*$"
)
_QUANTITY_SCALAR = re.compile(
    rf"^\s*({_NUMBER_TOKEN})(?:(?:\s+|(?=[A-Za-zµμ%{{]))(.*?))?\s*$"
)


def _quantity_number(raw: Any, site: Mapping[str, Any], label: str) -> int | float:
    if isinstance(raw, bool):
        raise ValueError(f"quantity {label} must be numeric")
    if isinstance(raw, (int, float)):
        return _parse_number(str(raw), site)
    text = str(raw).strip()
    if not re.fullmatch(_NUMBER_TOKEN, text):
        raise ValueError(f"quantity {label} {raw!r} is not numeric")
    return _parse_number(text, site)


def _normalize_unit(raw: Any, site: Mapping[str, Any]) -> str | None:
    if raw in (None, ""):
        return None
    unit = str(raw).strip()
    aliases = site.get("input", {}).get("unit_aliases", {})
    if isinstance(aliases, Mapping):
        replacement = aliases.get(unit)
        if replacement not in (None, ""):
            return str(replacement).strip()
    return unit


def _quantity_unit(
    raw: Any,
    fixed: Any,
    allowed: Any,
    site: Mapping[str, Any],
) -> str | None:
    unit = _normalize_unit(raw, site)
    fixed_unit = _normalize_unit(fixed, site)
    if unit and fixed_unit and unit != fixed_unit:
        raise ValueError(
            f"quantity unit {unit!r} conflicts with fixed dataset unit {fixed_unit!r}"
        )
    result = unit or fixed_unit
    allowed_units = (
        [_normalize_unit(item, site) for item in allowed]
        if isinstance(allowed, list) else []
    )
    admitted = {item for item in allowed_units if item}
    if result and admitted and result not in admitted:
        raise ValueError(
            f"quantity unit {result!r} is outside the dataset units "
            f"{sorted(admitted)!r}"
        )
    if not result and len(admitted) > 1:
        raise ValueError(
            "quantity unit is required because the dataset admits several units"
        )
    return result or (next(iter(admitted)) if len(admitted) == 1 else None)


def _quantity_bound(
    raw: Any,
    shared_unit: str | None,
    fixed_unit: Any,
    allowed_units: Any,
    site: Mapping[str, Any],
    label: str,
) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        extra = set(raw) - {"value", "unit"}
        if extra or "value" not in raw:
            raise ValueError(
                f"quantity {label} must contain only value and optional unit"
            )
        value = _quantity_number(raw["value"], site, label)
        unit = _quantity_unit(
            raw.get("unit") or shared_unit, fixed_unit, allowed_units, site
        )
    else:
        value = _quantity_number(raw, site, label)
        unit = _quantity_unit(shared_unit, fixed_unit, allowed_units, site)
    return {"value": value, **({"unit": unit} if unit else {})}


def _parse_quantity(
    raw: Any, field: Mapping[str, Any], site: Mapping[str, Any]
) -> dict[str, Any]:
    """Return the target-neutral scalar/range quantity representation."""
    fixed_unit = field.get("unit")
    allowed_units = field.get("units")
    if isinstance(raw, Mapping):
        if raw.get("nullFlavor"):
            return dict(raw)
        if "low" in raw or "high" in raw:
            extra = set(raw) - {"low", "high", "unit"}
            if extra or "low" not in raw or "high" not in raw:
                raise ValueError(
                    "quantity range must contain low, high, and optional unit"
                )
            shared = _quantity_unit(
                raw.get("unit"), fixed_unit, allowed_units, site
            )
            low = _quantity_bound(
                raw["low"], shared, fixed_unit, allowed_units, site, "low"
            )
            high = _quantity_bound(
                raw["high"], shared, fixed_unit, allowed_units, site, "high"
            )
            low_unit = low.get("unit")
            high_unit = high.get("unit")
            if low_unit and high_unit and low_unit != high_unit:
                raise ValueError(
                    f"quantity range units differ: {low_unit!r} and {high_unit!r}"
                )
            common = low_unit or high_unit
            if common:
                low.setdefault("unit", common)
                high.setdefault("unit", common)
            if low["value"] > high["value"]:
                raise ValueError("quantity range low exceeds high")
            return {"low": low, "high": high}
        extra = set(raw) - {"value", "unit"}
        if extra or "value" not in raw:
            raise ValueError(
                "quantity must contain value and optional unit, or low and high"
            )
        return _quantity_bound(
            raw, None, fixed_unit, allowed_units, site, "value"
        )
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return _quantity_bound(
            raw, None, fixed_unit, allowed_units, site, "value"
        )

    text = str(raw).strip()
    match = _QUANTITY_RANGE.fullmatch(text)
    if match:
        unit = _quantity_unit(
            match.group(3), fixed_unit, allowed_units, site
        )
        low = _quantity_bound(
            match.group(1), unit, fixed_unit, allowed_units, site, "low"
        )
        high = _quantity_bound(
            match.group(2), unit, fixed_unit, allowed_units, site, "high"
        )
        if low["value"] > high["value"]:
            raise ValueError("quantity range low exceeds high")
        return {"low": low, "high": high}
    match = _QUANTITY_SCALAR.fullmatch(text)
    if match:
        return _quantity_bound(
            match.group(1), match.group(2), fixed_unit, allowed_units, site,
            "value",
        )
    raise ValueError(
        f"quantity value {raw!r} is neither a scalar nor a low-high range"
    )


def _parse_boolean(raw: str, site: Mapping[str, Any]) -> bool:
    options = site.get("input", {})
    true_values = {str(value).casefold() for value in options.get("true_values", ["1", "true", "yes", "ja", "j"])}
    false_values = {str(value).casefold() for value in options.get("false_values", ["0", "false", "no", "nein", "n"])}
    value = raw.strip().casefold()
    if value in true_values:
        return True
    if value in false_values:
        return False
    raise ValueError(f"unrecognized boolean value {raw!r}")


def _canonical_code(
    raw: str,
    field: Mapping[str, Any],
    translations: Mapping[str, Any],
    site: Mapping[str, Any],
) -> Any:
    """Normalize one dataset code without choosing a target missing-data rule.

    Complete finite domains reject values that are not admitted. Open source
    domains retain their wording so a reviewed target transform can decide how
    to represent it. In particular, input normalization never manufactures a
    CDA ``nullFlavor`` for an unrecognized code.
    """
    values = accepted_values(field)
    logical = admitted_logical_values(field)
    formal = field.get("formal_terminology", {})
    status = (
        str(formal.get("status") or "")
        if isinstance(formal, Mapping) else ""
    )
    coded_domain = field.get("coded_domain", {})
    if not status and isinstance(coded_domain, Mapping):
        status = str(coded_domain.get("status") or "")
    closed_or_unresolved = bool(values) or status in {
        "bound", "logical", "enumerated", "unresolved", "referenced",
    }
    canonical = translations.get(raw)
    if canonical is None:
        # Raw data that already uses a canonical dataset label or code does not
        # require an explicit translation entry.
        if raw in values:
            canonical = raw
        elif raw in logical:
            canonical = raw
        else:
            for key, info in values.items():
                if str(info.get("code") or "") == raw or str(info.get("display_name") or "").casefold() == raw.casefold():
                    canonical = key
                    break
    if canonical is None:
        if closed_or_unresolved:
            identity = str(field.get("name") or field.get("concept") or "coded field")
            raise ValueError(
                f"code {raw!r} is not admitted by the executable domain of {identity}"
            )
        return {"raw": raw}
    if isinstance(canonical, Mapping):
        # Explicit code/system objects are admitted only for an unbound/open
        # source field; configuration validation applies the same boundary.
        if closed_or_unresolved:
            raise ValueError(
                f"coded translation for {raw!r} cannot extend a finite dataset domain"
            )
        return {"raw": raw, **dict(canonical)}
    info = values.get(str(canonical))
    if not info:
        if str(canonical) in logical:
            # An exact owner-defined concept-list member is executable source
            # evidence even when it has several formal codifications. Keep it
            # target-neutral for a target-scoped transform to disambiguate.
            return {"raw": raw, "canonical": canonical}
        if not closed_or_unresolved:
            return {"raw": raw, "canonical": canonical}
        raise ValueError(
            f"code translation for {raw!r} selects unknown canonical value {canonical!r}"
        )
    if info.get("code"):
        return {
            "raw": raw,
            "canonical": canonical,
            "code": info.get("code"),
            "codeSystem": info.get("code_system"),
            "displayName": info.get("display_name") or canonical,
        }
    # A logical concept-list option is target-neutral until an explicit enum,
    # ordinal, code-system, or target-governed fallback transform consumes it.
    return {"raw": raw, "canonical": canonical}


def _canonical_ordinal(
    raw: str,
    field: Mapping[str, Any],
    translations: Mapping[str, Any],
    site: Mapping[str, Any],
) -> Any:
    """Normalize a numeric ordinal while preserving user code translations.

    DECOR often expresses GCS-like ordinals as labels such as ``"3 auf
    Aufforderung"`` without a terminology code.  The leading integer is the
    payload expected by numeric CDA value targets.  Coded ordinal value sets
    continue through the ordinary canonical-code path.
    """
    values = accepted_values(field)
    if any(isinstance(info, Mapping) and info.get("code") for info in values.values()):
        return _canonical_code(raw, field, translations, site)
    canonical = translations.get(raw, raw)
    text = str(canonical).strip()
    info = values.get(text)
    if info is None:
        for key, candidate in values.items():
            if str(candidate.get("display_name") or "").casefold() == text.casefold():
                text = str(key)
                break
    match = re.match(r"^\s*([+-]?\d+(?:[.,]\d+)?)", text)
    if match:
        return _parse_number(match.group(1), site, integer=True)
    return _parse_number(text, site, integer=True)


def normalize_value(
    raw: Any,
    field: Mapping[str, Any],
    translations: Mapping[str, Any],
    site: Mapping[str, Any],
) -> Any:
    if is_null(raw, site):
        return None
    kind = str(field.get("type") or "text")
    if kind == "quantity":
        return _parse_quantity(raw, field, site)
    text = str(raw).strip()
    if kind == "code":
        return _canonical_code(text, field, translations, site)
    if kind == "ordinal":
        return _canonical_ordinal(text, field, translations, site)
    if kind == "datetime":
        return _parse_datetime(text, field, site)
    if kind == "date":
        return _parse_date(text)
    if kind in {"decimal", "duration"}:
        return _parse_number(text, site)
    if kind == "integer":
        return _parse_number(text, site, integer=True)
    if kind == "boolean":
        return _parse_boolean(text, site)
    return text


def _normalize_transformed(
    value: Any,
    field: Mapping[str, Any],
    translations: Mapping[str, Any],
    site: Mapping[str, Any],
) -> Any:
    if value is OMIT or value is None:
        return None
    kind = str(field.get("type") or "text")
    if kind == "quantity":
        return _parse_quantity(value, field, site)
    if isinstance(value, Mapping):
        if value.get("nullFlavor") or value.get("null_flavor"):
            raise ValueError(
                "input transforms cannot create a target-specific nullFlavor"
            )
        if kind != "code":
            raise ValueError(_msg('ui.input_transform_object', kind=kind))
        allowed = {"raw", "canonical", "code", "codeSystem", "displayName"}
        if set(value) - allowed:
            raise ValueError(_msg('ui.input_transform_unknown_keys'))
        if not all(isinstance(item, str) for item in value.values()):
            raise ValueError(_msg('ui.input_transform_string_values'))
        code = value.get("code")
        system = value.get("codeSystem")
        domain = accepted_values(field)
        formal = field.get("formal_terminology", {})
        status = str(formal.get("status") or "") if isinstance(formal, Mapping) else ""
        if not status:
            status = str(field.get("coded_domain", {}).get("status") or "")
        closed = bool(domain) or status in {"bound", "logical", "enumerated", "unresolved", "referenced"}
        if closed:
            matches = [
                (key, item) for key, item in domain.items()
                if item.get("code") == code and item.get("code_system") == system
                and code and system
            ]
            if len(matches) != 1:
                raise ValueError(_msg('ui.input_transform_domain'))
            normalized = _canonical_code(str(matches[0][0]), field, {}, site)
            if isinstance(normalized, dict) and value.get("raw") is not None:
                normalized["raw"] = value["raw"]
            return normalized
        if not isinstance(code, str) or not code or not isinstance(system, str) or not system:
            raise ValueError(_msg('ui.input_transform_code_identity'))
        return dict(value)
    if kind == "boolean" and isinstance(value, bool):
        return value
    if kind == "integer" and isinstance(value, int) and not isinstance(value, bool):
        return value
    if kind in {"decimal", "duration"} and isinstance(value, (int, float)) and not isinstance(value, bool):
        return _parse_number(str(value), site)
    return normalize_value(value, field, translations, site)


def normalize_input_value(
    raw: Any,
    field: Mapping[str, Any],
    translations: Mapping[str, Any],
    site: Mapping[str, Any],
    locator: Mapping[str, Any] | None = None,
) -> Any:
    """Parse a source value, optionally transform it, then validate its model shape."""
    locator = locator or {}
    parse_as = str(locator.get("parse_as") or "")
    transform = locator.get("transform")
    if not parse_as and not transform:
        return normalize_value(raw, field, translations, site)
    source_field = dict(field)
    if parse_as:
        source_field["type"] = parse_as
    parsed = normalize_value(raw, source_field, {}, site)
    if parsed is None:
        return None
    for reason in validate_input_transform(transform):
        raise ValueError(f"invalid input transform: {reason}")
    transformed = apply_transform(parsed, transform)
    return _normalize_transformed(transformed, field, translations, site)

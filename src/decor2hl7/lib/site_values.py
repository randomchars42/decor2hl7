"""Checks of configured CDA construction values; no source or transport policy."""
from __future__ import annotations

from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from .values import valid_oid, identifier_root_for_target
from .terminology import required_binding_value_error


def construction_configuration_errors(
    site: Mapping[str, Any], definition: Mapping[str, Any] | None = None,
) -> list[str]:
    errors: list[str] = []
    timezone = str(site.get("timezone") or "")
    if timezone:
        try:
            ZoneInfo(timezone)
        except ZoneInfoNotFoundError:
            errors.append(f"site: unknown timezone {timezone!r}")
    identifiers = site.get("identifiers", {})
    if isinstance(identifiers, Mapping):
        for key in ("document_root", "patient_root", "encounter_root"):
            value = identifiers.get(key)
            if value not in (None, "") and not valid_oid(value):
                errors.append(f"site: identifiers.{key} is not a valid OID: {value!r}")
        roots = identifiers.get("roots", {})
        if roots is not None and not isinstance(roots, Mapping):
            errors.append("site: identifiers.roots must be an object")
        elif isinstance(roots, Mapping):
            for name, value in roots.items():
                if not valid_oid(value):
                    errors.append(f"site: identifiers.roots[{name!r}] is not a valid OID: {value!r}")
    organization = site.get("organization", {})
    if isinstance(organization, Mapping) and organization.get("oid") not in (None, ""):
        if not valid_oid(organization.get("oid")):
            errors.append(f"site: organization.oid is not a valid OID: {organization.get('oid')!r}")
    if definition is not None:
        requirements = definition["site_values"]
        values = site.get("values", {})
        if not isinstance(values, Mapping):
            errors.append("site.values must be an object")
            values = {}
        for name in values.keys() - requirements.keys():
            errors.append(f"site.values[{name!r}] is not a declared site requirement")
        for name in definition["identifier_roots"]:
            if not valid_oid(identifier_root_for_target(name, {}, site)):
                errors.append(f"site: identifier {name!r} requires a fixed/configured root")
        for name, spec in requirements.items():
            value = values.get(name)
            if value in (None, ""):
                errors.append(f"site.values[{name!r}] is required")
            elif error := required_binding_value_error(value, spec, definition["domains"]):
                errors.append(f"site.values[{name!r}]: {error}")
    return errors

"""Checks of configured CDA construction values; no source or transport policy."""
from __future__ import annotations

from typing import Any, Mapping
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from ..i18n import Translator
from .values import valid_oid, identifier_root_for_target
from .terminology import required_binding_value_error
from .handoff import SITE_REQUIREMENT_CHANNELS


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
        cda_config = site.get("cda", {})
        for key in ("values", "fallback_if_active"):
            values = (
                cda_config.get(key, {})
                if isinstance(cda_config, Mapping) else {}
            )
            if values is not None and not isinstance(values, Mapping):
                errors.append(f"site: cda.{key} must be an object")
            elif isinstance(values, Mapping):
                for name in values:
                    if requirements.get(name, {}).get("channel") != key:
                        errors.append(Translator().text(
                            "ui.site_placeholder_undeclared", channel=key, target=repr(name),
                        ))
        for name in definition["identifier_roots"]:
            if not valid_oid(identifier_root_for_target(name, {}, site)):
                errors.append(f"site: identifier {name!r} requires a fixed/configured root")
        if not isinstance(cda_config, Mapping):
            cda_config = {}
        for name, spec in requirements.items():
            errors.extend(_site_requirement_value_errors(
                name, spec["channel"], spec, definition["domains"], cda_config,
            ))
    return errors


def _site_requirement_value_errors(
    name: str, channel: str, target: Mapping[str, Any],
    terminology: Mapping[str, Any], site_cda: Mapping[str, Any],
) -> list[str]:
    """Check that the site provides an executable value for a prepared placeholder."""
    errors: list[str] = []
    configured_values = site_cda.get(channel, {})
    configured_values = (
        configured_values if isinstance(configured_values, Mapping) else {}
    )
    configured_key = name if name in configured_values else None
    if configured_key is None or configured_values.get(configured_key) in (None, ""):
        other_channel = next(
            (
                candidate for candidate in SITE_REQUIREMENT_CHANNELS
                if candidate != channel
                and isinstance(site_cda.get(candidate), Mapping)
                and name in site_cda[candidate]
            ),
            None,
        )
        if other_channel:
            errors.append(
                f"site: cda.{channel}[{name!r}] is required; the value is "
                f"configured under cda.{other_channel}"
            )
        else:
            errors.append(f"site: cda.{channel}[{name!r}] is required")
        return errors
    value = configured_values[configured_key]
    binding_error = required_binding_value_error(
        value, target, terminology,
    )
    if binding_error:
        errors.append(
            f"site: cda.{channel}[{name!r}]: {binding_error}"
        )
    return errors

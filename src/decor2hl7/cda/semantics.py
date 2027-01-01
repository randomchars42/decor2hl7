"""Shared CDA identifier and unit conversion semantics."""

from __future__ import annotations

import re
from typing import Any, Mapping


def _unit_key(value: Any) -> str:
    text = str(value or "").strip().casefold().replace(" ", "")
    aliases = {
        "mmhg": "mm[hg]", "mm[hg]": "mm[hg]",
        "°c": "cel", "degc": "cel", "cel": "cel",
        "1/min": "/min", "min-1": "/min",
        "stunde": "h", "stunden": "h",
    }
    return aliases.get(text, text)


def units_equivalent(left: Any, right: Any) -> bool:
    """Compare source and CDA units using the reviewed spelling aliases."""
    return _unit_key(left) == _unit_key(right)


_OID_RE = re.compile(r"^(?:0|1|2)(?:\.(?:0|[1-9][0-9]*))+$")


def valid_oid(value: Any) -> bool:
    return bool(_OID_RE.fullmatch(str(value or "").strip()))


def identifier_root_for_target(name: str, target: Mapping[str, Any], site: Mapping[str, Any]) -> str | None:
    fixed = target.get("fixed", {})
    if isinstance(fixed, Mapping) and fixed.get("root"):
        return str(fixed["root"])
    identifiers = site.get("identifiers", {})
    explicit = identifiers.get("roots", {}) if isinstance(identifiers, Mapping) else {}
    if isinstance(explicit, Mapping) and explicit.get(name):
        return str(explicit[name])
    if name.startswith("PatientIdentifier."):
        value = identifiers.get("patient_root") if isinstance(identifiers, Mapping) else None
        return str(value) if value else None
    if name.startswith("CDAEncompassingEncounter.id"):
        value = identifiers.get("encounter_root") if isinstance(identifiers, Mapping) else None
        return str(value) if value else None
    return None

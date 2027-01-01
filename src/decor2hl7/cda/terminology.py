"""Executable CDA value-set and nullFlavor checks."""

from __future__ import annotations

from typing import Any, Mapping
from ..lib.transforms import reviewed_coded_map_binding


NULL_FLAVOR_CODE_SYSTEM = "2.16.840.1.113883.5.1008"
NULL_FLAVORS = frozenset({
    "NI", "INV", "DER", "OTH", "NINF", "PINF", "UNC", "MSK", "NA",
    "UNK", "ASKU", "NAV", "NASK", "TRC",
})

# These null flavors describe an alternate value that can be carried in the
# coded datatype's originalText companion. This is datatype semantics, not a
# transaction-specific fallback table.
NULL_FLAVORS_WITH_ORIGINAL_TEXT = frozenset({"OTH", "UNC"})
ORIGINAL_TEXT_NULL_FLAVOR_PREFERENCE = ("OTH", "UNC")


def resolve_required_unmapped_null_flavor(
    target: Mapping[str, Any], configured: str,
) -> str:
    """Resolve the actual legal nullFlavor used for one required target."""
    legal_values = [
        str(value)
        for value in target.get("null_flavor_exceptions", [])
        if str(value) in NULL_FLAVORS
    ]
    return next(
        (
            value for value in (configured, "UNK", "NAV", "NI", "OTH")
            if value in legal_values
        ),
        legal_values[0] if legal_values else configured,
    )


def null_flavor(value: Any) -> str:
    """Return the HL7 null flavor represented by a normalized CDA value."""
    if not isinstance(value, Mapping):
        return ""
    direct = str(value.get("nullFlavor") or value.get("null_flavor") or "")
    if direct:
        return direct
    system = str(value.get("codeSystem") or value.get("code_system") or "")
    code = str(value.get("code") or "")
    if system == NULL_FLAVOR_CODE_SYSTEM and code in NULL_FLAVORS:
        return code
    return ""


def required_binding_allows_null_flavor(
    target: Mapping[str, Any], flavor: str,
) -> bool:
    """Apply required-binding semantics to one datatype-legal null flavor.

    ART-DECOR's generated vocabulary assertion tests a code against the bound
    ValueSet *or* accepts ``@nullFlavor``. Ordinary no-information flavors do
    not claim an alternate coded member and are therefore not ValueSet
    extensions. OTH and UNC do carry an alternate value through originalText;
    those remain restricted to an explicit binding exception (or the separate
    exact reviewed-map authorization).
    """
    if flavor not in NULL_FLAVORS or not target.get("permits_null_flavor"):
        return False
    if flavor not in NULL_FLAVORS_WITH_ORIGINAL_TEXT:
        return True
    required = list(target.get("required_binding_constraints", []))
    if not required:
        return True
    return flavor in {
        str(value) for value in target.get("null_flavor_exceptions", [])
    }


def complete_required_binding_code(
    value: Any,
    target: Mapping[str, Any],
    terminology_constraints: Mapping[str, Any] | None,
) -> Any:
    """Attach the one code system proven by a required target binding.

    Site and mapping configuration may use a scalar code when the compiled
    target ValueSet proves exactly one formal identity for it. Ambiguous or
    unresolved identities remain untouched and are rejected by conformance.
    """
    if null_flavor(value):
        return value
    required_keys = [
        str(key) for key in target.get("required_binding_constraints", [])
        if str(key)
    ]
    if not required_keys:
        return value
    if isinstance(value, Mapping):
        code = str(value.get("code") or "")
        supplied_system = str(
            value.get("codeSystem") or value.get("code_system") or ""
        )
        if not code or supplied_system:
            return value
    else:
        code = str(value or "")
        if not code:
            return value
    registry = terminology_constraints or {}
    systems = {
        str(member[1])
        for key in required_keys
        for binding in [
            registry.get(key, {}) if isinstance(registry, Mapping) else {}
        ]
        if isinstance(binding, Mapping) and binding.get("resolved")
        for member in binding.get("members", [])
        if str(member[0]) == code and str(member[1])
    }
    if len(systems) != 1:
        return value
    if isinstance(value, Mapping):
        completed = dict(value)
        completed["codeSystem"] = next(iter(systems))
        return completed
    return {"code": code, "codeSystem": next(iter(systems))}


def required_binding_value_error(
    value: Any,
    target: Mapping[str, Any],
    terminology_constraints: Mapping[str, Any] | None,
) -> str | None:
    """Return a required-binding violation for one CDA coded value, if any."""
    value = complete_required_binding_code(
        value, target, terminology_constraints,
    )
    flavor = null_flavor(value)
    required_keys = [
        str(key) for key in target.get("required_binding_constraints", [])
        if str(key)
    ]
    reviewed_binding = reviewed_coded_map_binding(value)
    registry = terminology_constraints or {}
    reviewed_unresolved = bool(
        reviewed_binding
        and set(required_keys) == {reviewed_binding}
        and isinstance(registry, Mapping)
        and isinstance(registry.get(reviewed_binding), Mapping)
        and not registry[reviewed_binding].get("resolved")
    )
    if flavor:
        if flavor not in NULL_FLAVORS:
            return f"invalid HL7 nullFlavor {flavor!r}"
        if not target.get("permits_null_flavor"):
            return f"CDA target does not permit nullFlavor {flavor!r}"
        if reviewed_unresolved and flavor in NULL_FLAVORS_WITH_ORIGINAL_TEXT:
            return None
        if required_keys and not required_binding_allows_null_flavor(target, flavor):
            identities = ", ".join(required_keys)
            return (
                f"nullFlavor {flavor!r} is not an explicit exception of "
                f"required ART-DECOR binding(s) {identities}"
            )
        return None

    if not required_keys:
        return None
    bindings = [
        registry.get(key, {}) if isinstance(registry, Mapping) else {}
        for key in required_keys
    ]
    resolved = [
        binding for binding in bindings
        if isinstance(binding, Mapping) and binding.get("resolved")
    ]
    if not resolved:
        if reviewed_unresolved:
            return None
        return (
            "required ART-DECOR binding membership is unavailable for "
            + ", ".join(required_keys)
        )

    if isinstance(value, Mapping):
        code = str(value.get("code") or "")
        system = str(value.get("codeSystem") or value.get("code_system") or "")
    else:
        code = str(value or "")
        system = ""
    if not code:
        return "required ART-DECOR coded binding needs a code or legal nullFlavor"

    admitted = any(
        any(
            code == str(member[0])
            and (
                not str(member[1])
                or system == str(member[1])
            )
            for member in binding.get("members", [])
        )
        for binding in resolved
    )
    if admitted:
        return None
    identities = ", ".join(
        str(binding.get("id") or key)
        for key, binding in zip(required_keys, bindings)
    )
    rendered = f"code {code!r}"
    if system:
        rendered += f" in code system {system!r}"
    return f"{rendered} is outside required ART-DECOR binding(s) {identities}"

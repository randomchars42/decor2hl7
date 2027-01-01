"""Required CDA value and datatype companion completion."""

from __future__ import annotations
import xml.etree.ElementTree as ET
from typing import Any, Mapping
from .bindings import authorizes_coded_original_text
from .plans import PreparedNode, TreePlan
from ..lib.terminology import resolve_required_unmapped_null_flavor, NULL_FLAVORS, NULL_FLAVORS_WITH_ORIGINAL_TEXT, ORIGINAL_TEXT_NULL_FLAVOR_PREFERENCE, null_flavor as coded_null_flavor
from .representations import write_value


def _coded_original_text(
    value: Any, *, required: bool,
) -> Any:
    """Preserve occurrence shape while extracting a coded value's wording."""
    if isinstance(value, list):
        return [
            _coded_original_text(
                item, required=required,
            )
            for item in value
        ]
    if not isinstance(value, Mapping):
        return None
    flavor = coded_null_flavor(value)
    # Only null flavors whose datatype meaning carries an alternate value may
    # gain originalText. Other flavors describe why no concept is known.
    if (
        flavor
        and flavor not in NULL_FLAVORS_WITH_ORIGINAL_TEXT
        and not authorizes_coded_original_text(value)
    ):
        return None
    for key in ("raw", "canonical", "displayName", "display"):
        if value.get(key) not in (None, ""):
            wording = value[key]
            if not required and not flavor and value.get("code") not in (None, ""):
                # The coded value retains its formal meaning. Optional text
                # requires an explicit mapping; source input stays replayable.
                return None
            return wording
    return None


def complete_value_companions(tree: TreePlan, assignments: dict[str, Any]) -> None:
    """Complete prepared datatype companion relationships for this record."""
    for names, companions in tree.companions:
        parent_value = next((assignments[name] for name in names if name in assignments), None)
        if parent_value is None:
            continue
        for name, required in companions:
            value = _coded_original_text(parent_value, required=required)
            if value is not None:
                assignments.setdefault(name, value)


def _permits_null_flavor(node: Mapping[str, Any]) -> bool:
    """Return whether the compiled representation exposes legal nullFlavor."""
    if node.get("mandatory") or str(node.get("conformance") or "").upper() == "M":
        return False
    return any(
        str(attr.get("name") or "").split(":", 1)[-1] == "nullFlavor"
        and attr.get("optional") is not False
        for attr in node.get("attributes", [])
    )


def complete_required_value(
    element: ET.Element, node: Mapping[str, Any], prepared: PreparedNode, tree: TreePlan, *,
    required: bool, assigned: Any, default: Any, child_count: int,
    null_flavor: str, node_identity: str, problems: list[str],
) -> None:
    completion_target = prepared.representation_target
    if (
        required
        and assigned is None
        and default is None
        and node.get("fixed_code") is None
        and child_count
        and completion_target is not None
        and completion_target.get("permits_null_flavor")
    ):
        legal = {
            str(value)
            for value in completion_target.get("null_flavor_exceptions", [])
            if str(value) in NULL_FLAVORS
        }
        # OTH and UNC are the nullFlavors whose datatype rules can retain
        # originalText-like payload. Prefer OTH because it denotes locally
        # described content; never invent a payload-bearing fallback unless
        # the bound profile explicitly admits it.
        compatible = next(
            (
                value for value in ORIGINAL_TEXT_NULL_FLAVOR_PREFERENCE
                if value in legal
            ),
            None,
        )
        if compatible is not None:
            write_value(
                element,
                {"nullFlavor": compatible},
                completion_target,
                node,
                problems,
                tree.domains,
            )

    if (
        required and assigned is None and default is None
        and not child_count and not element.attrib and not element.text
    ):
        if node.get("mandatory") or str(node.get("conformance") or "").upper() == "M":
            raise ValueError(
                f"mandatory CDA element {node_identity} has no fixed, mapped, "
                "or default value and cannot use nullFlavor"
            )
        if (node.get("children") or node.get("complex")) and not _permits_null_flavor(node):
            raise ValueError(
                f"required complex CDA element {node_identity} has no fixed, "
                "mapped, or child value; configure a required leaf instead"
            )
        # Scalar CDA values have always used the configured required-value
        # nullFlavor fallback.  A complex structural value is stricter: its
        # compiled datatype/model expansion must expose @nullFlavor before the
        # renderer may use it in place of required child content.
        target = completion_target
        if target is not None:
            selected_flavor = resolve_required_unmapped_null_flavor(
                target, null_flavor,
            )
            write_value(
                element, {"nullFlavor": selected_flavor}, target, node,
                problems,
                tree.domains,
            )
        else:
            element.set("nullFlavor", null_flavor)

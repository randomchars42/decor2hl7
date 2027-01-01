"""Compiled CDA datatype representation and value checks."""

from __future__ import annotations
import re
import xml.etree.ElementTree as ET
from decimal import Decimal, InvalidOperation
from typing import Any, Mapping
from ..lib.terminology import NULL_FLAVOR_CODE_SYSTEM, NULL_FLAVORS, complete_required_binding_code, null_flavor as coded_null_flavor, required_binding_value_error
from ..lib.values import units_equivalent
from ..lib.value_representation import ValueRepresentationKind
from ..lib.xmlnames import HL7, XSI


def _cda_timestamp(value: str) -> str:
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return value.replace("-", "")
    value = value.replace("-", "").replace(":", "").replace("T", "")
    return value.replace("Z", "+0000")


def _set_xsi_type(element: ET.Element, representation: Mapping[str, Any]) -> None:
    xsi_type = representation.get("xsi_type")
    if xsi_type:
        element.set(f"{{{XSI}}}type", str(xsi_type))


def _constraint_scalar(value: Any) -> Any:
    if isinstance(value, Mapping):
        return value.get("value")
    return value


def _fraction_digits(value: Any) -> int | None:
    try:
        decimal = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None
    exponent = decimal.as_tuple().exponent
    return max(0, -exponent) if isinstance(exponent, int) else None


def _property_hard_match(rule: Mapping[str, Any], value: Any) -> bool:
    scalar = _constraint_scalar(value)
    if rule.get("value") is not None and str(scalar) != str(rule["value"]):
        return False
    for key in ("unit", "currency"):
        if rule.get(key) is not None and (
            not isinstance(value, Mapping)
            or str(value.get(key) or "") != str(rule[key])
        ):
            return False
    length = len(str(scalar)) if scalar is not None else 0
    if rule.get("min_length") is not None and length < int(rule["min_length"]):
        return False
    if rule.get("max_length") is not None and length > int(rule["max_length"]):
        return False
    return True


def _property_advisory_match(rule: Mapping[str, Any], value: Any) -> bool:
    scalar = _constraint_scalar(value)
    try:
        number = Decimal(str(scalar))
    except (InvalidOperation, ValueError):
        return False
    if rule.get("min_include") is not None and number < Decimal(
        str(rule["min_include"])
    ):
        return False
    if rule.get("max_include") is not None and number > Decimal(
        str(rule["max_include"])
    ):
        return False
    raw_digits = str(rule.get("fraction_digits") or "")
    if raw_digits:
        digits = _fraction_digits(scalar)
        if digits is None:
            return False
        wanted = int(re.sub(r"\D", "", raw_digits))
        if raw_digits.endswith("!") and digits != wanted:
            return False
        if raw_digits.endswith(".") and digits > wanted:
            return False
        if not raw_digits.endswith(("!", ".")) and digits < wanted:
            return False
    return True


def _formal_property_companions(
    target: Mapping[str, Any], node: Mapping[str, Any],
) -> dict[str, str]:
    """Return unambiguous output attributes fixed by ART-DECOR properties."""
    raw_properties = node.get("properties")
    if raw_properties is None:
        raw_properties = target.get("properties") or []
    properties = [
        rule for rule in raw_properties if isinstance(rule, Mapping)
    ]
    companions: dict[str, str] = {}
    for name in ("unit", "currency"):
        values = {
            str(rule[name]) for rule in properties
            if rule.get(name) is not None
        }
        if len(values) == 1:
            companions[name] = next(iter(values))
    if node.get("unit") is not None:
        companions.setdefault("unit", str(node["unit"]))
    return companions


def _with_formal_property_companions(
    value: Any, target: Mapping[str, Any], node: Mapping[str, Any],
) -> Any:
    companions = _formal_property_companions(target, node)
    if not companions or isinstance(value, Mapping) and value.get("nullFlavor"):
        return value
    if isinstance(value, Mapping):
        completed = dict(value)
        for name, companion in companions.items():
            supplied = completed.get(name)
            if supplied is None:
                completed[name] = companion
            elif name == "unit" and units_equivalent(supplied, companion):
                # The mapping compatibility rule has already established the
                # semantic equivalence.  Serialize the exact target spelling.
                completed[name] = companion
        return completed
    return {"value": value, **companions}


def validate_compiled_value(
    value: Any, target: Mapping[str, Any], node: Mapping[str, Any],
    problems: list[str] | None,
    terminology_constraints: Mapping[str, Any] | None = None,
) -> None:
    """Enforce executable ART-DECOR datatype and property constraints."""
    binding_error = required_binding_value_error(
        value, target, terminology_constraints,
    )
    if binding_error:
        identity = str(target.get("path") or node.get("name") or "CDA value")
        raise ValueError(f"CDA target {identity}: {binding_error}")
    if coded_null_flavor(value):
        return
    datatype = str(node.get("datatype") or target.get("datatype") or "").upper()
    scalar = _constraint_scalar(value)
    if datatype == "INT.POS":
        try:
            valid = Decimal(str(scalar)) > 0
        except InvalidOperation:
            valid = False
        if not valid:
            raise ValueError("INT.POS value must be greater than zero")
    elif datatype in {"TS.DATE.MIN", "TS.DATETIME.MIN"}:
        rendered = _cda_timestamp(str(scalar))
        minimum = 8 if datatype == "TS.DATE.MIN" else 14
        if not re.match(rf"^[0-9]{{{minimum}}}", rendered):
            raise ValueError(
                f"{datatype} value must have at least {minimum} timestamp digits"
            )
    elif datatype == "CS.LANG":
        code = value.get("code") if isinstance(value, Mapping) else scalar
        if code and not re.fullmatch(
            r"(?:[a-z]{2,3}(?:-[a-z]{2})?|[ix](?:-[a-z\d]{2,8})+)",
            str(code), re.I,
        ):
            raise ValueError(f"CS.LANG code {code!r} is not an RFC 3066 tag")

    raw_properties = node.get("properties")
    if raw_properties is None:
        raw_properties = target.get("properties") or []
    properties = [
        rule for rule in raw_properties
        if isinstance(rule, Mapping)
    ]
    hard = [
        rule for rule in properties
        if any(rule.get(key) is not None for key in (
            "unit", "currency", "value", "min_length", "max_length",
        ))
    ]
    if hard and not any(_property_hard_match(rule, value) for rule in hard):
        identity = str(target.get("path") or node.get("name") or "CDA value")
        raise ValueError(
            f"CDA target {identity} value {value!r} violates ART-DECOR "
            f"property constraints {hard!r}"
        )
    advisory = [
        rule for rule in properties
        if any(rule.get(key) is not None for key in (
            "min_include", "max_include", "fraction_digits",
        ))
    ]
    if advisory and not any(
        _property_advisory_match(rule, value) for rule in advisory
    ) and problems is not None:
        problems.append(
            "CDA value is outside the ART-DECOR recommended range or fraction digits"
        )


def _write_section_narrative(
    element: ET.Element, value: Mapping[str, Any], target: Mapping[str, Any]
) -> None:
    """Write the portable section-narrative intermediate representation."""
    paragraphs = [
        item for item in value.get("paragraphs", [])
        if isinstance(item, Mapping) and item.get("text") not in (None, "")
    ]
    facts = [
        item for item in value.get("facts", [])
        if isinstance(item, Mapping) and item.get("value") not in (None, "")
    ]
    repeated = [
        item for item in value.get("repeated_facts", [])
        if isinstance(item, Mapping) and item.get("value") not in (None, "")
    ]
    links = [
        item for item in value.get("entry_links", [])
        if isinstance(item, Mapping) and item.get("id")
        and item.get("text") not in (None, "")
    ]
    structured = str(target.get("datatype") or "").upper() == "SD.TEXT"
    if not structured:
        parts = [str(item["text"]) for item in paragraphs]
        parts.extend(f"{item.get('label')}: {item['value']}" for item in facts)
        parts.extend(
            f"{'.'.join(str(int(index) + 1) for index in item.get('occurrence', []))} "
            f"{item.get('label')}: {item['value']}"
            for item in repeated
        )
        parts.extend(str(item["text"]) for item in links)
        element.text = "; ".join(part for part in parts if part) or None
        return

    for item in paragraphs:
        paragraph = ET.SubElement(element, f"{{{HL7}}}paragraph")
        paragraph.text = str(item["text"])

    consumed_links: set[int] = set()

    def value_cell(
        row: ET.Element, item: Mapping[str, Any], occurrence: tuple[int, ...]
    ) -> None:
        cell = ET.SubElement(row, f"{{{HL7}}}td")
        link_index = next((
            index for index, link in enumerate(links)
            if index not in consumed_links
            and tuple(link.get("occurrence", [])) == occurrence
        ), None)
        if link_index is None:
            cell.text = str(item["value"])
            return
        consumed_links.add(link_index)
        content = ET.SubElement(cell, f"{{{HL7}}}content")
        content.set("ID", str(links[link_index]["id"]))
        content.text = str(item["value"])

    if facts:
        table = ET.SubElement(element, f"{{{HL7}}}table")
        head = ET.SubElement(table, f"{{{HL7}}}thead")
        row = ET.SubElement(head, f"{{{HL7}}}tr")
        for heading in ("Merkmal", "Wert"):
            cell = ET.SubElement(row, f"{{{HL7}}}th")
            cell.text = heading
        body = ET.SubElement(table, f"{{{HL7}}}tbody")
        for item in facts:
            row = ET.SubElement(body, f"{{{HL7}}}tr")
            label = ET.SubElement(row, f"{{{HL7}}}td")
            label.text = str(item.get("label") or "Merkmal")
            value_cell(row, item, ())

    repeated_groups: dict[tuple[str, ...], list[Mapping[str, Any]]] = {}
    for item in repeated:
        repeated_groups.setdefault(
            tuple(str(part) for part in item.get("repeat_chain", [])), []
        ).append(item)
    for repeated_rows in repeated_groups.values():
        table = ET.SubElement(element, f"{{{HL7}}}table")
        head = ET.SubElement(table, f"{{{HL7}}}thead")
        row = ET.SubElement(head, f"{{{HL7}}}tr")
        for heading in ("Vorkommen", "Merkmal", "Wert"):
            cell = ET.SubElement(row, f"{{{HL7}}}th")
            cell.text = heading
        body = ET.SubElement(table, f"{{{HL7}}}tbody")
        ordered_rows = sorted(
            enumerate(repeated_rows),
            key=lambda pair: (tuple(pair[1].get("occurrence", [])), pair[0]),
        )
        for _index, item in ordered_rows:
            occurrence = tuple(int(index) for index in item.get("occurrence", []))
            row = ET.SubElement(body, f"{{{HL7}}}tr")
            ordinal = ET.SubElement(row, f"{{{HL7}}}td")
            ordinal.text = ".".join(str(index + 1) for index in occurrence) or "1"
            label = ET.SubElement(row, f"{{{HL7}}}td")
            label.text = str(item.get("label") or "Merkmal")
            value_cell(row, item, occurrence)

    remaining = [
        item for index, item in enumerate(links) if index not in consumed_links
    ]
    if remaining:
        listing = ET.SubElement(element, f"{{{HL7}}}list")
        for item in remaining:
            list_item = ET.SubElement(listing, f"{{{HL7}}}item")
            content = ET.SubElement(list_item, f"{{{HL7}}}content")
            content.set("ID", str(item["id"]))
            content.text = str(item["text"])


def write_value(
    element: ET.Element,
    value: Any,
    target: Mapping[str, Any],
    node: Mapping[str, Any],
    problems: list[str] | None = None,
    terminology_constraints: Mapping[str, Any] | None = None,
) -> None:
    representation = target.get("value_representation")
    if not isinstance(representation, Mapping) or not representation.get("kind"):
        raise ValueError(
            f"CDA value target {target.get('path') or node.get('name')} has no compiled value representation"
        )
    value = complete_required_binding_code(
        value, target, terminology_constraints,
    )
    value = _with_formal_property_companions(value, target, node)
    validate_compiled_value(
        value, target, node, problems, terminology_constraints
    )
    _set_xsi_type(element, representation)
    if (
        isinstance(value, Mapping)
        and str(value.get("codeSystem") or value.get("code_system") or "")
        == NULL_FLAVOR_CODE_SYSTEM
        and str(value.get("code") or "") in NULL_FLAVORS
        and target.get("permits_null_flavor")
    ):
        value = {"nullFlavor": str(value["code"])}
    if isinstance(value, Mapping) and value.get("__section_narrative__"):
        _write_section_narrative(element, value, target)
        return
    if isinstance(value, Mapping) and value.get("nullFlavor"):
        element.set("nullFlavor", str(value["nullFlavor"]))
        return
    if target.get("narrative_link"):
        # The mapped scalar is rendered once in the containing section's
        # structured narrative. This entry text carries only the compiled
        # fragment reference emitted by its required child.
        return
    kind = ValueRepresentationKind(str(representation["kind"]))
    if kind == ValueRepresentationKind.ELEMENT_TEXT:
        element.text = str(value)
        return
    if kind in {
        ValueRepresentationKind.ATTRIBUTE,
        ValueRepresentationKind.TIMESTAMP,
        ValueRepresentationKind.BOOLEAN,
    }:
        attribute = str(representation.get("attribute") or "value")
        rendered = (
            _cda_timestamp(str(value))
            if kind == ValueRepresentationKind.TIMESTAMP else
            "true" if kind == ValueRepresentationKind.BOOLEAN and bool(value) else
            "false" if kind == ValueRepresentationKind.BOOLEAN else str(value)
        )
        element.set(attribute, rendered)
        return
    attributes = [str(item) for item in representation.get("attributes", [])]
    scalar_attribute = str(
        representation.get("scalar_attribute") or representation.get("attribute") or ""
    )
    if isinstance(value, Mapping):
        for key in attributes:
            item = value.get(key)
            if item is not None:
                element.set(key, str(item))
    elif scalar_attribute:
        element.set(scalar_attribute, str(value))
    else:
        raise ValueError(
            f"compiled representation {kind.value!r} cannot write a scalar value"
        )
    for key, item in _formal_property_companions(target, node).items():
        element.set(key, item)

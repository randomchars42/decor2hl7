"""Serialized CDA value-representation kinds."""

from __future__ import annotations

from enum import Enum


class ValueRepresentationKind(str, Enum):
    ELEMENT_TEXT = "element_text"
    ATTRIBUTE = "attribute"
    XML_ATTRIBUTE = "xml_attribute"
    IDENTIFIER = "identifier"
    TIMESTAMP = "timestamp"
    QUANTITY = "quantity"
    CODED = "coded"
    BOOLEAN = "boolean"

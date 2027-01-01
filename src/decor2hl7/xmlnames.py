"""XML namespace constants shared by source parsing and runtime validation."""

from __future__ import annotations


HL7 = "urn:hl7-org:v3"
XSI = "http://www.w3.org/2001/XMLSchema-instance"


KNOWN_PREFIXES = {
    "hl7": HL7,
    "cda": HL7,
    "xsi": XSI,
    "xml": "http://www.w3.org/XML/1998/namespace",
    "pharm": "urn:ihe:pharm",
    "pharmhl7": "urn:hl7-org:pharm",
    "art": "urn:art-decor:example",
}

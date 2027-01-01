"""Annotate physical writable targets, datatype representations and occurrence roles."""

from __future__ import annotations
from collections import Counter, defaultdict
from copy import deepcopy
from dataclasses import replace
from typing import Any, Iterable, Mapping
import re
import xml.etree.ElementTree as ET
from ..retrieval.xml import child_text, clean, local
from .datatypes import base_datatype, classify_datatype, value_representation
from .model import CdaValueTarget, Provenance, ValueRepresentation
from ...lib.value_representation import ValueRepresentationKind
from .cda_identity import TemplateKey, _ascii_name, _namespace_identity, _particle_key, _revisionless_source_key, _segment, _source_key, _tolerant_source_key, _xml_key
from .cda_source import _attribute_fixed_value, _constraints, _description, _fixed_text, _property_constraints, _template_context, _value_set_binding


def _typed_value_target(
    name: str,
    path: str,
    representation: ValueRepresentation,
    provenance: Iterable[Mapping[str, Any]],
) -> dict[str, Any]:
    typed_provenance = tuple(
        Provenance(
            source=str(item.get("source") or "template"),
            template_id=str(item["template_id"]) if item.get("template_id") else None,
            template_effective_date=(
                str(item["template_effective_date"])
                if item.get("template_effective_date") else None
            ),
            element_id=str(item["element_id"]) if item.get("element_id") else None,
            datatype=str(item["datatype"]) if item.get("datatype") else None,
            datatype_part=(
                str(item["datatype_part"]) if item.get("datatype_part") else None
            ),
        )
        for item in provenance
    )
    serial = CdaValueTarget(
        name=name,
        path=path,
        logical_types=representation.logical_types,
        representation=representation,
        provenance=typed_provenance,
    ).to_dict()
    serial.pop("name", None)
    return serial


def _node_value_representation(
    node: Mapping[str, Any],
) -> ValueRepresentation | None:
    """Return the scalar XML slot compiled for one effective CDA node.

    Most scalar encodings are defined by the V3 datatype representation
    policy.  XSD ``mixed`` is itself a machine-readable representation rule:
    it permits a plain character string at the element root even when the
    datatype also exposes structured child parts (for example EN or AD).
    """
    representation = value_representation(
        node.get("representation_datatype") or node.get("datatype")
    )
    allowed_attributes = node.get("representation_attributes")
    if (
        representation is not None
        and isinstance(allowed_attributes, list)
        and representation.attributes
    ):
        allowed = {str(name) for name in allowed_attributes}
        representation = replace(
            representation,
            attributes=tuple(
                name for name in representation.attributes if name in allowed
            ),
        )
    if representation is not None:
        return representation
    # ART-DECOR permits coded constraints to carry the formal vocabulary
    # without repeating the CDA datatype on the element.  The vocabulary is
    # still machine-readable evidence for the CD XML representation; without
    # it, fixed code/codeSystem members could not be rendered at all.
    if (
        node.get("codes")
        or node.get("value_sets")
        or node.get("value_set_bindings")
    ):
        return value_representation("CD")
    if node.get("mixed_content"):
        return ValueRepresentation(
            ValueRepresentationKind.ELEMENT_TEXT, ("text",)
        )
    return None


def _raw_targets(reachable: dict[TemplateKey, ET.Element]) -> list[dict[str, Any]]:
    """All addressable constraints used for evidence and provenance.

    Elements without ART-DECOR element ids are intentionally retained.  Their
    template-local path is a perfectly usable generated address.
    """
    rows: list[dict[str, Any]] = []
    for tkey, template in reachable.items():
        template_name = _ascii_name(
            template.get("name") or template.get("displayName") or tkey[0].split(".")[-1]
        )
        display = clean(template.get("displayName") or child_text(template, "name") or template_name)
        template_description = _description(template)

        # A template-level attribute constrains the element selected by the
        # template context. Keep it in the evidence registry even though its
        # XML owner is supplied by the including/containing template.
        for direct in list(template):
            if local(direct.tag) != "attribute" or not direct.get("name"):
                continue
            name = direct.get("name") or "attribute"
            namespace_prefix, namespace_uri = _namespace_identity(
                "@" + name, template
            )
            value = _attribute_fixed_value(direct)
            rows.append({
                "template_id": tkey[0],
                "template_effective_date": tkey[1],
                "template_name": template_name,
                "template_display_name": display,
                "template_description": template_description,
                "kind": "attribute",
                "element_id": direct.get("id"),
                "element_name": "@" + name,
                "namespace_prefix": namespace_prefix,
                "namespace_uri": namespace_uri,
                "path": "@" + name,
                "datatype": direct.get("datatype"),
                "value_sets": [
                    node.get("valueSet") or "" for node in list(direct)
                    if local(node.tag) == "vocabulary" and node.get("valueSet")
                ],
                "value_set_bindings": [
                    binding for node in list(direct)
                    if local(node.tag) == "vocabulary"
                    for binding in [_value_set_binding(node)]
                    if binding is not None
                ],
                "codes": [],
                "fixed": {"value": value} if value is not None else {},
                "fixed_text": None,
                "description": None,
                "conformance": None,
                "prohibited": False,
                "unit": None,
                "renderable": False,
                "context": _template_context(template),
            })

        def walk(parent: ET.Element, path: tuple[str, ...] = ()) -> None:
            for child in list(parent):
                kind = local(child.tag)
                current = path
                if kind == "element":
                    name = child.get("name") or "element"
                    namespace_prefix, namespace_uri = _namespace_identity(
                        name, template
                    )
                    current = path + (name,)
                    value_sets, value_set_bindings, codes, fixed, unit = _constraints(child)
                    rows.append({
                        "template_id": tkey[0],
                        "template_effective_date": tkey[1],
                        "template_name": template_name,
                        "template_display_name": display,
                        "template_description": template_description,
                        "kind": "element",
                        "element_id": child.get("id"),
                        "element_name": name,
                        "namespace_prefix": namespace_prefix,
                        "namespace_uri": namespace_uri,
                        "path": "/".join(current),
                        "datatype": child.get("datatype"),
                        "value_sets": value_sets,
                        "value_set_bindings": value_set_bindings,
                        "codes": [
                            {
                                "code": code,
                                "code_system": code_system,
                                **({"display_name": display_name} if display_name else {}),
                            }
                            for code, code_system, display_name in codes
                        ],
                        "fixed": fixed,
                        "fixed_text": _fixed_text(child),
                        "description": _description(child),
                        "conformance": child.get("conformance"),
                        "prohibited": child.get("conformance") == "NP",
                        "unit": unit or fixed.get("unit"),
                        "properties": _property_constraints(child),
                        "binding_strength": {
                            "cne": "required", "cwe": "extensible",
                        }.get(
                            str(child.get("strength") or "required").casefold(),
                            str(child.get("strength") or "required").casefold(),
                        ),
                        "renderable": False,
                    })
                    # Attributes are writable targets too, even where ART-DECOR
                    # did not assign an element id (e.g. some negation flags).
                    for direct in list(child):
                        if local(direct.tag) != "attribute" or not direct.get("name"):
                            continue
                        aname = "@" + (direct.get("name") or "attribute")
                        attribute_prefix, attribute_uri = _namespace_identity(
                            aname, template
                        )
                        attribute_value = _attribute_fixed_value(direct)
                        rows.append({
                            "template_id": tkey[0],
                            "template_effective_date": tkey[1],
                            "template_name": template_name,
                            "template_display_name": display,
                            "template_description": template_description,
                            "kind": "attribute",
                            "element_id": direct.get("id"),
                            "element_name": aname,
                            "namespace_prefix": attribute_prefix,
                            "namespace_uri": attribute_uri,
                            "path": "/".join(current + (aname,)),
                            "datatype": direct.get("datatype"),
                            "value_sets": [
                                v.get("valueSet") or "" for v in list(direct)
                                if local(v.tag) == "vocabulary" and v.get("valueSet")
                            ],
                            "value_set_bindings": [
                                binding for v in list(direct)
                                if local(v.tag) == "vocabulary"
                                for binding in [_value_set_binding(v)]
                                if binding is not None
                            ],
                            "codes": [],
                            "fixed": {"value": attribute_value} if attribute_value is not None else {},
                            "fixed_text": None,
                            "description": None,
                            "conformance": child.get("conformance"),
                            "prohibited": child.get("conformance") == "NP",
                        "unit": None,
                        "properties": _property_constraints(direct),
                        "renderable": False,
                        })
                walk(child, current)

        walk(template)
    return rows


def _name_targets(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    leaf_bases = [f"{row['template_name']}.{_segment(row['element_name'])}" for row in rows]
    leaf_counts = Counter(
        base for row, base in zip(rows, leaf_bases)
        if not row.get("datatype_derived")
    )
    candidates: list[str] = []
    for row, base in zip(rows, leaf_bases):
        if not row.get("datatype_derived") and leaf_counts[base] == 1:
            candidates.append(base)
        else:
            path = ".".join(_segment(part) for part in row["path"].split("/"))
            candidates.append(f"{row['template_name']}.{path}")
    candidate_counts = Counter(candidates)
    targets: dict[str, dict[str, Any]] = {}
    for row, candidate in zip(rows, candidates):
        if candidate_counts[candidate] > 1:
            # Same constraint name in several reachable revisions.  Effective
            # date is more useful to a human than another OID suffix.
            effective = re.sub(r"[^0-9]", "", str(row.get("template_effective_date") or ""))[:8]
            if effective:
                candidate = f"{candidate}@{effective}"
        if candidate in targets:
            element_tail = str(row.get("element_id") or "target").split(".")[-1]
            candidate = f"{candidate}@{element_tail}"
        serial = dict(row)
        serial["source_key"] = _source_key(row)
        serial["locations"] = []
        targets[candidate] = serial
    return targets


def _raw_datatype_targets(document: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def walk(nodes: Iterable[Mapping[str, Any]]) -> None:
        for node in nodes:
            if node.get("kind") == "element" and (
                node.get("datatype_derived") or node.get("model_derived")
            ):
                origin = node.get("origin", {})
                rows.append({
                    "template_id": origin.get("template_id"),
                    "template_effective_date": origin.get("template_effective_date"),
                    "template_name": node.get("template_name") or "Datatype",
                    "template_display_name": node.get("template_display_name") or "HL7 datatype",
                    "template_description": node.get("template_description"),
                    "kind": "element",
                    "element_id": None,
                    "element_name": node.get("name"),
                    "path": origin.get("path"),
                    "datatype": node.get("datatype"),
                    "value_sets": list(node.get("value_sets", [])),
                    "value_set_bindings": list(node.get("value_set_bindings", [])),
                    "codes": list(node.get("codes", [])),
                    "fixed": dict(node.get("fixed", {})),
                    "fixed_text": node.get("fixed_text"),
                    "description": node.get("description"),
                    "conformance": node.get("conformance"),
                    "prohibited": False,
                    "unit": node.get("unit"),
                    "renderable": False,
                    "provenance": list(node.get("provenance", [])),
                    "datatype_derived": True,
                })
            for attribute in node.get("attributes", []):
                if not (attribute.get("datatype_derived") or attribute.get("model_derived")):
                    continue
                origin = (attribute.get("sources") or [{}])[0]
                rows.append({
                    "template_id": origin.get("template_id"),
                    "template_effective_date": origin.get("template_effective_date"),
                    "template_name": node.get("template_name") or "Datatype",
                    "template_display_name": node.get("template_display_name") or "HL7 datatype",
                    "template_description": node.get("template_description"),
                    "kind": "attribute",
                    "element_id": None,
                    "element_name": "@" + str(attribute.get("name") or "attribute"),
                    "path": origin.get("path"),
                    "datatype": attribute.get("datatype"),
                    "value_sets": list(attribute.get("value_sets", [])),
                    "value_set_bindings": list(attribute.get("value_set_bindings", [])),
                    "codes": [],
                    "fixed": {},
                    "fixed_text": None,
                    "description": None,
                    "conformance": node.get("conformance"),
                    "prohibited": False,
                    "unit": None,
                    "renderable": False,
                    "provenance": list(attribute.get("provenance", [])),
                    "datatype_derived": True,
                })
            walk(child for child in node.get("children", []) if isinstance(child, Mapping))

    walk(document)
    return rows


def _target_lookup(targets: Mapping[str, Mapping[str, Any]]) -> dict[str, list[str]]:
    lookup: dict[str, list[str]] = defaultdict(list)
    for name, target in targets.items():
        lookup[str(target.get("source_key") or "")].append(name)
        lookup[_revisionless_source_key(target)].append(name)
        # Element-id source resolution is intentionally version tolerant.
        if target.get("element_id"):
            lookup[_tolerant_source_key(target)].append(name)
    return lookup


def _lookup_source_targets(
    lookup: Mapping[str, list[str]], source: Mapping[str, Any]
) -> list[str]:
    """Resolve one physical source, falling back to id-only evidence.

    Exact path identity must win whenever it exists.  Using the id-only index
    first aliases distinct sibling constraints when an ART-DECOR publisher
    reused an element id in a single template.
    """
    exact = list(lookup.get(_source_key(source), []))
    if exact:
        return exact
    revisionless = list(lookup.get(_revisionless_source_key(source), []))
    if revisionless:
        return revisionless
    tolerant = _tolerant_source_key(source)
    return list(lookup.get(tolerant, [])) if tolerant else []


def _annotate_targets(
    document: list[dict[str, Any]], targets: dict[str, dict[str, Any]]
) -> dict[str, list[str]]:
    lookup = _target_lookup(targets)
    source_index: dict[str, list[str]] = defaultdict(list)
    physical_occurrences: dict[str, list[dict[str, Any]]] = defaultdict(list)

    def annotate(
        nodes: list[dict[str, Any]],
        location: tuple[int, ...] = (),
        repeat_ancestors: tuple[tuple[int, ...], ...] = (),
        target_ancestors: tuple[str, ...] = (),
    ) -> None:
        for index, node in enumerate(nodes):
            here = location + (index,)
            maximum = node.get("max")
            repeats_here = maximum is None or (isinstance(maximum, int) and maximum > 1)
            node_repeat_ancestors = repeat_ancestors + ((here,) if repeats_here else ())
            node_repeatable = bool(node_repeat_ancestors)
            own_name: str | None = None
            if node.get("kind") == "element":
                names: list[str] = []
                origin = node.get("origin") or {}
                origin_key = _source_key(origin) if origin else ""
                for source in node.get("sources", []):
                    key = _source_key(source)
                    for name in _lookup_source_targets(lookup, source):
                        if name not in names:
                            names.append(name)
                        if key == origin_key and own_name is None:
                            own_name = name
                if own_name is None and names:
                    own_name = names[0]
                node["targets"] = names
                node["target"] = own_name
                if own_name and own_name in targets:
                    target = targets[own_name]
                    prohibited = str(node.get("conformance") or "").upper() == "NP"
                    target["prohibited"] = prohibited
                    target["conformance"] = node.get("conformance")
                    # Preserve the effective DEC-021 openness predicate on the
                    # flattened target used by mapping analysis.  This is the
                    # same inherited value that governs CDA/RIM expansion and
                    # reviewed extension attachment validation.
                    target["is_closed"] = bool(node.get("is_closed"))
                    target["locations"].append(".".join(map(str, here)))
                    # For an element target, repetition of the target element
                    # itself is its cardinality, not an additional enclosing
                    # occurrence dimension. Only repeating *ancestors* must
                    # correspond to dataset repeat_chain levels. Children and
                    # attributes inherit this node as an ancestor below.
                    target["repeatable"] = bool(node_repeatable)
                    target["repeat_ancestors"] = [".".join(map(str, item)) for item in repeat_ancestors]
                    # Fixed element text is a template constraint, not a writable
                    # application slot.  Keep the target for provenance/evidence
                    # but do not allow mappings or site values to override it.
                    representation = _node_value_representation(node)
                    serialized_representation = (
                        representation.to_dict() if representation is not None else None
                    )
                    if (
                        serialized_representation is not None
                        and _xml_key(str(node.get("name") or "")) == "value"
                    ):
                        declared_type = str(node.get("datatype") or "").upper().split(".", 1)[0]
                        if declared_type and declared_type != "ANY":
                            serialized_representation["xsi_type"] = declared_type
                    target["value_representation"] = serialized_representation
                    target["logical_types"] = []
                    if representation is not None:
                        typed = _typed_value_target(
                            own_name,
                            str(target.get("path") or ""),
                            representation,
                            node.get("provenance", []),
                        )
                        if serialized_representation is not None and serialized_representation.get("xsi_type"):
                            typed["value_representation"]["xsi_type"] = serialized_representation["xsi_type"]
                        target.update(typed)
                    # A composite value representation may contain both the
                    # source-controlled scalar slot and template-controlled
                    # companion metadata.  For example, PQ writes the number
                    # to @value while a template commonly fixes @unit.  Only a
                    # fixed scalar slot makes the value target non-writable;
                    # fixed companion attributes are retained by the renderer.
                    scalar_attribute = (
                        serialized_representation.get("scalar_attribute")
                        if serialized_representation else None
                    ) or (
                        serialized_representation.get("attribute")
                        if serialized_representation else None
                    )
                    fixed_representation = bool(
                        scalar_attribute
                        and scalar_attribute in node.get("fixed", {})
                    ) or bool(
                        serialized_representation
                        and serialized_representation.get("kind") == "coded"
                        and len(node.get("codes", [])) == 1
                    )
                    target["writable"] = bool(
                        representation is not None
                        and not prohibited and node.get("fixed_text") is None
                        and not fixed_representation
                    )
                    # Structural nodes remain addressable repeat anchors even
                    # when they are not scalar value targets.
                    target["renderable"] = not prohibited and node.get("fixed_text") is None
                    # The concrete node carries effective SPEC constraints.
                    for key in (
                        "datatype", "value_sets", "value_set_bindings", "binding_strength",
                        "codes", "fixed", "fixed_text", "unit", "properties",
                        "min", "max", "mandatory", "system_value", "content_role",
                    ):
                        target[key] = deepcopy(node.get(key))
                    target["has_children"] = bool(node.get("children"))
                    target["permits_null_flavor"] = any(
                        str(attribute.get("name") or "").split(":", 1)[-1]
                        == "nullFlavor"
                        and attribute.get("optional") is not False
                        and attribute.get("value") in (None, "")
                        for attribute in node.get("attributes", [])
                    )
                    target["provenance"] = deepcopy(node.get("provenance", []))
                if own_name:
                    physical_occurrences[own_name].append({
                        "node": node,
                        "target": deepcopy(targets[own_name]),
                        "location": ".".join(map(str, here)),
                        "repeatable": bool(node_repeatable),
                        "repeat_ancestors": [
                            ".".join(map(str, item)) for item in repeat_ancestors
                        ],
                        "target_ancestors": target_ancestors,
                    })
                    for source in node.get("sources", []):
                        key = _tolerant_source_key(source)
                        if key and own_name not in source_index[key]:
                            source_index[key].append(own_name)

                for attr_index, attr in enumerate(node.get("attributes", [])):
                    attr_names: list[str] = []
                    attr_origin = (attr.get("sources") or [{}])[-1]
                    attr_origin_key = _source_key(attr_origin)
                    own_attr: str | None = None
                    for source in attr.get("sources", []):
                        key = _source_key(source)
                        for name in _lookup_source_targets(lookup, source):
                            if name not in attr_names:
                                attr_names.append(name)
                            if key == attr_origin_key and own_attr is None:
                                own_attr = name
                    if own_attr is None and attr_names:
                        own_attr = attr_names[0]
                    attr["targets"] = attr_names
                    attr["target"] = own_attr
                    if own_attr and own_attr in targets:
                        target = targets[own_attr]
                        prohibited = str(node.get("conformance") or "").upper() == "NP"
                        target["prohibited"] = prohibited
                        target["conformance"] = node.get("conformance")
                        target["locations"].append(".".join(map(str, here + (100000 + attr_index,))))
                        target["repeatable"] = bool(node_repeatable)
                        target["repeat_ancestors"] = [".".join(map(str, item)) for item in node_repeat_ancestors]
                        fixed_value = attr.get("value")
                        representation = value_representation(
                            attr.get("datatype"), attribute_name=str(attr.get("name") or "")
                        )
                        if representation is None:
                            raise ValueError(
                                "unsupported CDA attribute datatype "
                                f"{attr.get('datatype')!r} on {own_attr!r}"
                            )
                        target["value_representation"] = representation.to_dict()
                        target.update(_typed_value_target(
                            own_attr,
                            str(target.get("path") or ""),
                            representation,
                            attr.get("provenance", []),
                        ))
                        conditional_fixed = bool(
                            fixed_value is not None
                            and attr.get("optional") is True
                        )
                        attr["conditional_fixed"] = conditional_fixed
                        target["conditional_fixed"] = conditional_fixed
                        # A fixed optional attribute constrains the value only
                        # when the attribute is present.  It remains a legal
                        # mapping endpoint (for example @nullFlavor="NI"), but
                        # the renderer must omit it when no value is assigned
                        # and reject any assigned value other than the fixed
                        # one.  Required fixed attributes are still supplied
                        # entirely by the template and are not writable.
                        target["writable"] = not prohibited and (
                            fixed_value is None or conditional_fixed
                        )
                        target["renderable"] = target["writable"]
                        target["datatype"] = attr.get("datatype")
                        target["value_sets"] = deepcopy(attr.get("value_sets", []))
                        target["value_set_bindings"] = deepcopy(
                            attr.get("value_set_bindings", [])
                        )
                        target["fixed"] = {"value": fixed_value} if fixed_value is not None else {}
                        target["min"] = 0 if attr.get("optional") is not False else 1
                        target["max"] = 1
                        target["mandatory"] = attr.get("optional") is False
                        target["has_children"] = False
                        target["provenance"] = deepcopy(attr.get("provenance", []))
                        for key in ("system_value", "content_role"):
                            if attr.get(key):
                                target[key] = deepcopy(attr[key])
                    if own_attr:
                        physical_occurrences[own_attr].append({
                            "node": attr,
                            "target": deepcopy(targets[own_attr]),
                            "location": ".".join(
                                map(str, here + (100000 + attr_index,))
                            ),
                            "repeatable": bool(node_repeatable),
                            "repeat_ancestors": [
                                ".".join(map(str, item))
                                for item in node_repeat_ancestors
                            ],
                            "target_ancestors": target_ancestors
                            + ((own_name,) if own_name else ()),
                        })
                        for source in attr.get("sources", []):
                            key = _tolerant_source_key(source)
                            if key and own_attr not in source_index[key]:
                                source_index[key].append(own_attr)
            annotate(
                list(node.get("children", [])),
                here,
                node_repeat_ancestors,
                target_ancestors + ((own_name,) if own_name else ()),
            )

    annotate(document)

    # A reusable included/contained template may occur at several physical
    # positions in one effective document.  Its template-local target remains
    # intentionally ambiguous, but each occurrence can still be addressed
    # safely when a distinct containing-template target anchors it.  These
    # aliases are compiled facts: runtime and mapping policy do not inspect XML
    # paths or know particular template ids.
    for base_name, occurrences in physical_occurrences.items():
        if len(occurrences) <= 1 or base_name not in targets:
            continue
        base = targets[base_name]
        base_template_id = str(base.get("template_id") or "")
        aliases: list[tuple[str, dict[str, Any]]] = []
        seen: set[str] = set()
        for occurrence in occurrences:
            anchor = next((
                ancestor for ancestor in reversed(
                    tuple(str(item) for item in occurrence["target_ancestors"])
                )
                if str(targets.get(ancestor, {}).get("template_id") or "")
                != base_template_id
                and len(targets.get(ancestor, {}).get("locations", [])) == 1
            ), "")
            if not anchor:
                aliases = []
                break
            alias = f"{anchor}::{base_name}"
            if alias in seen or alias in targets:
                aliases = []
                break
            seen.add(alias)
            aliases.append((alias, occurrence))
        if len(aliases) != len(occurrences):
            continue
        for alias, occurrence in aliases:
            target = deepcopy(occurrence["target"])
            target.update({
                "locations": [occurrence["location"]],
                "repeatable": occurrence["repeatable"],
                "repeat_ancestors": occurrence["repeat_ancestors"],
                "occurrence_of": base_name,
                "occurrence_anchor": alias.split("::", 1)[0],
            })
            targets[alias] = target
            occurrence["node"].setdefault("targets", []).append(alias)
    return dict(source_index)


def _annotate_non_null_requirements(
    document: list[dict[str, Any]], targets: dict[str, dict[str, Any]],
) -> None:
    """Attach normative compound-datatype companion requirements to targets.

    The CDA XSD intentionally permits some combinations that the V3 datatype
    rules reject.  Requirements are compiled from datatype policy onto the
    concrete target tree so mapping and runtime code can stay independent of
    datatype names and XML paths.
    """

    Requirement = tuple[str, str, bool]

    def target_name(node: Mapping[str, Any]) -> str:
        return str(node.get("target") or node.get("requirement_owner") or "")

    def visit_node(
        node: dict[str, Any], inherited: tuple[Requirement, ...],
    ) -> None:
        own_name = target_name(node)
        active = [
            (owner, required, satisfied or own_name == required)
            for owner, required, satisfied in inherited
        ]
        for part in node.get("non_null_required_parts", []):
            matches = [
                child for child in node.get("children", [])
                if child.get("kind") == "element"
                and _particle_key(str(child.get("name") or ""))
                == _particle_key(str(part))
                and target_name(child)
            ]
            if len(matches) == 1 and own_name:
                active.append((own_name, target_name(matches[0]), False))

        requirements = sorted({
            required for _, required, satisfied in active if not satisfied
        })
        if own_name in targets and requirements:
            targets[own_name]["non_null_requires"] = requirements
            targets[own_name]["non_null_requirement_owners"] = {
                required: sorted({
                    owner for owner, candidate, satisfied in active
                    if candidate == required and not satisfied
                })
                for required in requirements
            }

        for attr in node.get("attributes", []):
            attr_name = target_name(attr)
            if attr_name not in targets:
                continue
            applicable = {
                required for owner, required, satisfied in active
                if not satisfied and not (
                    str(attr.get("name") or "") == "nullFlavor"
                    and owner == own_name
                )
            }
            if applicable:
                targets[attr_name]["non_null_requires"] = sorted(applicable)
                targets[attr_name]["non_null_requirement_owners"] = {
                    required: sorted({
                        owner for owner, candidate, satisfied in active
                        if candidate == required and not satisfied
                    })
                    for required in sorted(applicable)
                }

        for child in node.get("children", []):
            visit_node(child, tuple(active))

    for node in document:
        visit_node(node, ())

    # Occurrence-qualified aliases are created before datatype companion
    # requirements are attached. Preserve the base target's conservative
    # dependency on each alias as well. A required ambiguous base target may
    # make such an alias review-only, but it must never become less constrained
    # merely because its physical occurrence was qualified.
    for target in targets.values():
        base_name = str(target.get("occurrence_of") or "")
        base = targets.get(base_name, {})
        if not isinstance(base, Mapping):
            continue
        for key in (
            "non_null_requires", "non_null_requirement_owners",
        ):
            if key in base:
                target[key] = deepcopy(base[key])


def _annotate_quantity_range_targets(
    document: list[dict[str, Any]], targets: dict[str, dict[str, Any]],
) -> None:
    """Compile interval-bound target names into quantity representations.

    The runtime must not infer CDA structure from datatype names or XPath
    suffixes.  Once physical targets are known, the compiler can safely record
    which direct children carry the low and high values of a quantity target.
    """

    def visit(node: dict[str, Any]) -> None:
        own_name = str(node.get("target") or "")
        target = targets.get(own_name, {})
        representation = target.get("value_representation", {})
        if (
            node.get("kind") == "element"
            and isinstance(representation, dict)
            and representation.get("kind")
            == ValueRepresentationKind.QUANTITY.value
        ):
            parts: dict[str, str] = {}
            for part in ("low", "high"):
                matches = [
                    child for child in node.get("children", [])
                    if child.get("kind") == "element"
                    and _particle_key(str(child.get("name") or "")) == part
                    and child.get("target") in targets
                ]
                if len(matches) != 1:
                    continue
                child_name = str(matches[0]["target"])
                child_target = targets[child_name]
                child_representation = child_target.get(
                    "value_representation", {}
                )
                if (
                    child_target.get("writable")
                    and len(child_target.get("locations", [])) == 1
                    and isinstance(child_representation, Mapping)
                    and child_representation.get("kind")
                    == ValueRepresentationKind.QUANTITY.value
                ):
                    parts[part] = child_name
            if set(parts) == {"low", "high"}:
                representation["range_targets"] = parts
        for child in node.get("children", []):
            visit(child)

    for node in document:
        visit(node)


def _materialize_polymorphic_targets(
    document: list[dict[str, Any]],
    targets: dict[str, dict[str, Any]],
    source_index: dict[str, list[str]],
) -> None:
    """Expose typed scalar choices for an abstract ``ANY`` element.

    CDA requires a concrete ``xsi:type`` when an abstract value is written.
    The choices are derived from the same datatype representation policy used
    for ordinary targets; the renderer consumes the compiled representation
    and remains unaware of particular templates or clinical classes.
    """
    scalar_types = ("ST", "CD", "PQ", "TS", "BL", "II", "INT")

    def visit(nodes: list[dict[str, Any]]) -> None:
        for node in nodes:
            own_name = str(node.get("target") or "")
            if (
                node.get("kind") == "element"
                and str(node.get("datatype") or "").upper() == "ANY"
                and own_name in targets
            ):
                original = targets[own_name]
                for datatype in scalar_types:
                    representation = value_representation(datatype)
                    if representation is None:
                        continue
                    name = f"{own_name}_as_{_ascii_name(datatype)}"
                    if name in targets:
                        raise ValueError(f"duplicate polymorphic CDA target {name!r}")
                    target = deepcopy(original)
                    serialized = representation.to_dict()
                    serialized["xsi_type"] = datatype
                    target.update(_typed_value_target(
                        name,
                        str(original.get("path") or ""),
                        representation,
                        node.get("provenance", []),
                    ))
                    target.update({
                        "datatype": datatype,
                        "declared_datatype": "ANY",
                        "polymorphic": True,
                        "value_representation": serialized,
                        "logical_types": list(representation.logical_types),
                        "writable": bool(
                            not original.get("prohibited")
                            and node.get("fixed_text") is None
                        ),
                        "renderable": bool(not original.get("prohibited")),
                    })
                    target["provenance"] = deepcopy(node.get("provenance", [])) + [{
                        "source": "hl7-datatype-choice",
                        "template_id": str(original.get("template_id") or ""),
                        "template_effective_date": str(
                            original.get("template_effective_date") or ""
                        ),
                        "element_id": original.get("element_id"),
                        "path": str(original.get("path") or ""),
                        "datatype": "ANY",
                        "datatype_part": datatype,
                    }]
                    targets[name] = target
                    node.setdefault("targets", []).append(name)
                    for source in node.get("sources", []):
                        key = _tolerant_source_key(source)
                        if key and name not in source_index.setdefault(key, []):
                            source_index[key].append(name)
            visit(list(node.get("children", [])))

    visit(document)


def _compiled_content_roles(
    nodes: list[dict[str, Any]], element_path: tuple[str, ...] = (),
) -> None:
    """Annotate specification-defined values supplied by document production.

    These roles are compiled once from the effective CDA hierarchy.  Rendering
    consumes only the role metadata and therefore has no datatype or template
    name dispatch of its own.
    """
    for node in nodes:
        path = element_path
        if node.get("kind") == "element":
            raw = str(node.get("name") or "").split(":", 1)[-1]
            raw = raw.split("[", 1)[0]
            path = element_path + (raw,)
            datatype = str(node.get("datatype") or "")
            if (
                classify_datatype(datatype) in {"datatype", "alias"}
                and base_datatype(datatype) == "II"
                and (node.get("mandatory") or int(node.get("min") or 0) >= 1)
                and not node.get("fixed")
            ):
                node["system_value"] = "generated_identifier"
            if path == ("ClinicalDocument", "id"):
                node["system_value"] = "document_identifier"
            elif path == ("ClinicalDocument", "setId"):
                node["system_value"] = "document_set_identifier"
            elif path == ("ClinicalDocument", "versionNumber"):
                node["system_value"] = "document_version_number"
            elif path == ("ClinicalDocument", "relatedDocument"):
                node["content_role"] = "document_replacement"
            elif path == ("ClinicalDocument", "effectiveTime"):
                node["system_value"] = "document_generation_time"
            elif path == ("ClinicalDocument", "author", "time"):
                node["system_value"] = "document_generation_time"
            elif path == (
                "ClinicalDocument", "custodian", "assignedCustodian",
                "representedCustodianOrganization", "id",
            ):
                node["system_value"] = "custodian_organization_identifier"
            elif path == (
                "ClinicalDocument", "custodian", "assignedCustodian",
                "representedCustodianOrganization", "name",
            ):
                node["system_value"] = "custodian_organization_name"
            elif len(path) >= 2 and path[-2:] == ("section", "title"):
                node["content_role"] = "section_title"
            elif len(path) >= 2 and path[-2:] == ("section", "text"):
                node["content_role"] = "section_narrative"
            representation = _node_value_representation(node)
            if (
                "section" in element_path
                and raw == "text"
                and representation is not None
                and representation.kind == ValueRepresentationKind.ELEMENT_TEXT
            ):
                for child in node.get("children", []):
                    child_name = str(child.get("name") or "").split(":", 1)[-1]
                    child_name = child_name.split("[", 1)[0]
                    required_child = bool(
                        child.get("mandatory") or int(child.get("min") or 0) >= 1
                    )
                    required_value = next((
                        attribute
                        for attribute in child.get("attributes", [])
                        if str(attribute.get("name") or "").split(":", 1)[-1]
                        == "value"
                        and attribute.get("optional") is False
                        and attribute.get("value") is None
                    ), None)
                    if (
                        child_name != "reference"
                        or not required_child
                        or required_value is None
                    ):
                        continue
                    # CDA entry text commonly carries its value by reference to
                    # human-readable section narrative. The required fragment
                    # URI is document-production infrastructure, not a second
                    # clinical mapping endpoint.
                    node["content_role"] = "linked_narrative"
                    child["content_role"] = "narrative_reference"
                    child["system_value"] = "generated_narrative_reference"
                    required_value["content_role"] = "narrative_reference"
                    required_value["system_value"] = (
                        "generated_narrative_reference"
                    )
                    break
            if (
                representation is not None
                and representation.kind == ValueRepresentationKind.CODED
            ):
                for child in node.get("children", []):
                    child_name = str(child.get("name") or "").split(":", 1)[-1]
                    child_name = child_name.split("[", 1)[0]
                    child_representation = value_representation(
                        child.get("representation_datatype")
                        or child.get("datatype")
                    )
                    if (
                        child_name == "originalText"
                        and child_representation is not None
                        and child_representation.kind
                        == ValueRepresentationKind.ELEMENT_TEXT
                    ):
                        # The datatype definition, rather than the renderer,
                        # owns the fact that a coded value's source wording is
                        # serialized in this companion text node.
                        child["content_role"] = "coded_original_text"
        _compiled_content_roles(list(node.get("children", [])), path)


def _annotate_linked_narrative_targets(
    document: list[dict[str, Any]], targets: dict[str, dict[str, Any]],
) -> None:
    """Resolve compiled entry-text roles to one section and reference target.

    The content-role pass runs before physical target names exist. This pass
    records the exact target relationship after annotation so runtime can
    execute it without interpreting template ids, datatype names, or paths.
    """
    def local_name(node: Mapping[str, Any]) -> str:
        value = str(node.get("name") or "").split(":", 1)[-1]
        return value.split("[", 1)[0]

    def annotate_section(
        section: dict[str, Any], section_location: tuple[int, ...],
    ) -> None:
        narratives: list[dict[str, Any]] = []
        links: list[tuple[dict[str, Any], tuple[int, ...]]] = []

        def scan(
            nodes: list[dict[str, Any]], location: tuple[int, ...],
            ancestors: tuple[tuple[dict[str, Any], tuple[int, ...]], ...],
        ) -> None:
            for index, node in enumerate(nodes):
                here = location + (index,)
                if node is not section and local_name(node) == "section":
                    continue
                if node.get("content_role") == "section_narrative":
                    narratives.append(node)
                if node.get("content_role") == "linked_narrative":
                    owner_location = next((
                        ancestor_location
                        for ancestor, ancestor_location in reversed(ancestors)
                        if local_name(ancestor) in {"entry", "entryRelationship"}
                    ), section_location)
                    links.append((node, owner_location))
                scan(
                    list(node.get("children", [])), here,
                    ancestors + ((node, here),),
                )

        scan(
            list(section.get("children", [])), section_location,
            ((section, section_location),),
        )
        narrative_names = {
            str(node.get("target") or "") for node in narratives
            if node.get("target")
        }
        if len(narrative_names) != 1:
            return
        narrative_name = next(iter(narrative_names))
        narrative_target = targets.get(narrative_name, {})
        if len(narrative_target.get("locations", [])) != 1:
            return
        section_repeats = list(narrative_target.get("repeat_ancestors", []))

        for node, owner_location in links:
            source_name = str(node.get("target") or "")
            source_target = targets.get(source_name, {})
            reference_nodes = [
                child for child in node.get("children", [])
                if child.get("content_role") == "narrative_reference"
            ]
            reference_names = {
                str(attribute.get("target") or "")
                for child in reference_nodes
                for attribute in child.get("attributes", [])
                if attribute.get("content_role") == "narrative_reference"
                and attribute.get("target")
            }
            if (
                not source_name
                or len(source_target.get("locations", [])) != 1
                or len(reference_names) != 1
            ):
                continue
            reference_name = next(iter(reference_names))
            reference_target = targets.get(reference_name, {})
            source_repeats = list(source_target.get("repeat_ancestors", []))
            reference_repeats = list(
                reference_target.get("repeat_ancestors", [])
            )
            if (
                len(reference_target.get("locations", [])) != 1
                or source_repeats != reference_repeats
                or source_repeats[:len(section_repeats)] != section_repeats
            ):
                continue
            source_target["narrative_link"] = {
                "reference_target": reference_name,
                "section_narrative_target": narrative_name,
                "owner_location": ".".join(map(str, owner_location)),
                "occurrence_depth": len(reference_repeats),
                "section_occurrence_depth": len(section_repeats),
            }
            reference_target["narrative_source_target"] = source_name
            reference_target["section_narrative_target"] = narrative_name

    def visit(
        nodes: list[dict[str, Any]], location: tuple[int, ...] = (),
    ) -> None:
        for index, node in enumerate(nodes):
            here = location + (index,)
            if local_name(node) == "section":
                annotate_section(node, here)
            visit(list(node.get("children", [])), here)

    visit(document)

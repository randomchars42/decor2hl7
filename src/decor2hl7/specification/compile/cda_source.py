"""Parse and select ART-DECOR template definitions and constraints."""

from __future__ import annotations
from collections import defaultdict, deque
import json
from pathlib import Path
from typing import Any, Iterable, Mapping
import re
import xml.etree.ElementTree as ET
from ..retrieval.xml import child_text, clean, local, parse_text, template_namespace_maps
from .cda_identity import TemplateKey, _ascii_name, _int, _key, _maximum, _namespace_identity, _template_namespaces, _xml_true


TEMPLATE_PROTOTYPE_RELATIONSHIP = "SPEC"


def collect_templates(
    xml_paths: Iterable[Path],
) -> dict[str, list[ET.Element]]:
    """Collect fetched template definitions; live evidence is never build input."""
    templates: dict[str, list[ET.Element]] = defaultdict(list)
    seen: set[TemplateKey] = set()

    def ingest(paths: Iterable[Path]) -> None:
        for path in sorted(set(paths)):
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
                root, _ = parse_text(text)
                namespace_maps = template_namespace_maps(text)
            except ET.ParseError:
                continue
            for node in root.iter():
                if local(node.tag) != "template" or not node.get("id"):
                    continue
                if not (node.get("name") or node.get("displayName") or node.get("effectiveDate")):
                    continue
                effective = node.get("effectiveDate") or ""
                key = _key(node)
                if key in seen:
                    continue
                node.set(
                    "_decor2hl7_namespaces",
                    json.dumps(namespace_maps.get(key, {}), sort_keys=True),
                )
                seen.add(key)
                templates[key[0]].append(node)

    ingest(xml_paths)
    for rows in templates.values():
        rows.sort(key=lambda node: node.get("effectiveDate") or "")
    return templates


_NON_EXECUTABLE_TEMPLATE_STATUSES = {"cancelled", "rejected", "retired"}


def _is_executable_template_revision(template: ET.Element) -> bool:
    """Apply the ART-DECOR template lifecycle before resolving references.

    The owner's lifecycle defines cancelled and rejected revisions as never
    published/withdrawn and retired revisions as historical-only. Draft,
    pending, review, and active revisions remain executable design material.
    """
    return str(template.get("statusCode") or "").casefold() not in (
        _NON_EXECUTABLE_TEMPLATE_STATUSES
    )


def select_template(
    templates: dict[str, list[ET.Element]], template_id: str, flexibility: str | None = None
) -> ET.Element | None:
    rows = [
        row for row in templates.get(template_id, [])
        if _is_executable_template_revision(row)
    ]
    if not rows:
        return None
    if flexibility and flexibility != "dynamic":
        exact = [row for row in rows if (row.get("effectiveDate") or "") == flexibility]
        return exact[-1] if exact else None
    return rows[-1]


def _template_relations(template: ET.Element, kinds: set[str] | None = None) -> Iterable[ET.Element]:
    for node in list(template):
        if local(node.tag) != "relationship" or not node.get("template"):
            continue
        if kinds is None or (node.get("type") or "") in kinds:
            yield node


def reachable_templates(
    templates: dict[str, list[ET.Element]],
    start_id: str,
    start_flexibility: str | None = None,
) -> tuple[dict[TemplateKey, ET.Element], list[dict[str, str]]]:
    start = select_template(templates, start_id, start_flexibility)
    if start is None:
        raise ValueError(f"CDA document template {start_id} was not fetched")
    found: dict[TemplateKey, ET.Element] = {}
    missing: dict[tuple[str, str, str], dict[str, str]] = {}
    queue: deque[ET.Element] = deque([start])
    while queue:
        template = queue.popleft()
        key = _key(template)
        if key in found:
            continue
        found[key] = template
        for node in template.iter():
            relation = ""
            reference = ""
            if local(node.tag) == "include" and node.get("ref"):
                relation, reference = "include", node.get("ref") or ""
            elif local(node.tag) == "element" and node.get("contains"):
                relation = (
                    "reviewed-extension"
                    if node.get("_decor2hl7_source") == "reviewed-extension"
                    else "contains"
                )
                reference = node.get("contains") or ""
            if not reference:
                continue
            flexibility = node.get("flexibility") or ""
            target = select_template(templates, reference, flexibility)
            if target is None:
                missing[(relation, reference, flexibility)] = {
                    "relation": relation,
                    "template": reference,
                    "flexibility": flexibility,
                }
            else:
                queue.append(target)
    return found, list(missing.values())


def _unresolved_template_prototypes(
    reachable: Mapping[TemplateKey, ET.Element],
    templates: dict[str, list[ET.Element]],
) -> list[dict[str, Any]]:
    """Report absent first-SPEC editor prototypes without degrading closure."""
    result: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for template in reachable.values():
        relation = next(iter(_template_relations(
            template, {TEMPLATE_PROTOTYPE_RELATIONSHIP}
        )), None)
        if relation is None:
            continue
        reference = relation.get("template") or ""
        flexibility = relation.get("flexibility") or ""
        if select_template(templates, reference, flexibility) is not None:
            continue
        identity = (reference, flexibility, _key(template)[0])
        if identity in seen:
            continue
        seen.add(identity)
        result.append({
            "relation": TEMPLATE_PROTOTYPE_RELATIONSHIP,
            "template": reference,
            "flexibility": flexibility,
            "used_by": {
                "template": _key(template)[0],
                "effective_date": _key(template)[1],
            },
            "required": False,
            "purpose": "editor-prototype",
        })
    return result


def _value_set_binding(
    node: ET.Element, strength: str | None = None,
) -> dict[str, str] | None:
    value_set = node.get("valueSet") or ""
    if not value_set:
        return None
    binding: dict[str, str] = {
        "id": value_set,
        "effective_date": node.get("vseffectiveDate") or node.get("effectiveDate") or "",
        "flexibility": node.get("flexibility") or "",
    }
    if strength is not None:
        binding["strength"] = {
            "cne": "required", "cwe": "extensible",
        }.get(str(strength).casefold(), str(strength).casefold())
    display_name = clean(node.get("vsdisplayName") or "")
    name = clean(node.get("vsname") or "")
    if display_name:
        binding["display_name"] = display_name
    if name:
        binding["name"] = name
    return binding


def _attribute_fixed_value(attribute: ET.Element) -> str | None:
    """Return an explicit or single-code ART-DECOR attribute constraint."""
    if attribute.get("value") is not None:
        return attribute.get("value")
    codes = {
        str(node.get("code")) for node in list(attribute)
        if local(node.tag) == "vocabulary" and node.get("code") is not None
    }
    return next(iter(codes)) if len(codes) == 1 else None


def _constraints(
    element: ET.Element,
) -> tuple[
    list[str], list[dict[str, str]], list[tuple[str, str, str]], dict[str, str], str | None,
]:
    value_sets: list[str] = []
    value_set_bindings: list[dict[str, str]] = []
    codes: list[tuple[str, str, str]] = []
    fixed: dict[str, str] = {}
    unit: str | None = None
    for node in list(element):
        kind = local(node.tag)
        if kind == "vocabulary":
            binding = _value_set_binding(node, element.get("strength"))
            if binding is not None:
                value_sets.append(binding["id"])
                if binding not in value_set_bindings:
                    value_set_bindings.append(binding)
            if node.get("code"):
                # CS constraints commonly state only the vocabulary code; the
                # code system is implicit in the CDA attribute's domain.  A
                # single such code is still an executable fixed value.
                codes.append((
                    node.get("code") or "",
                    node.get("codeSystem") or "",
                    clean(node.get("displayName") or ""),
                ))
        elif kind == "attribute" and node.get("name") and node.get("value"):
            fixed[node.get("name") or ""] = node.get("value") or ""
        elif kind == "property" and node.get("unit"):
            unit = node.get("unit")
    if fixed.get("code"):
        codes.append((fixed["code"], fixed.get("codeSystem", ""), ""))
    return (
        list(dict.fromkeys(value_sets)), value_set_bindings,
        list(dict.fromkeys(codes)), fixed, unit,
    )


def _property_constraints(element: ET.Element) -> list[dict[str, Any]]:
    """Preserve ART-DECOR property alternatives with owner terminology."""
    properties: list[dict[str, Any]] = []
    for child in list(element):
        if local(child.tag) != "property":
            continue
        rule: dict[str, Any] = {}
        for source, target in (
            ("unit", "unit"), ("currency", "currency"),
            ("value", "value"), ("fractionDigits", "fraction_digits"),
        ):
            if child.get(source) is not None:
                rule[target] = child.get(source)
        for source, target in (
            ("minInclude", "min_include"),
            ("maxInclude", "max_include"),
        ):
            raw = child.get(source)
            if raw is None:
                continue
            try:
                numeric = float(raw)
                rule[target] = int(numeric) if numeric.is_integer() else numeric
            except ValueError:
                rule[target] = raw
        for source, target in (
            ("minLength", "min_length"), ("maxLength", "max_length"),
        ):
            if child.get(source) is not None:
                rule[target] = _int(child.get(source))
        if rule:
            properties.append(rule)
    return properties


def _fixed_text(element: ET.Element) -> str | None:
    """Return an ART-DECOR fixed element text constraint, if present."""
    for node in list(element):
        if local(node.tag) != "text":
            continue
        value = "".join(node.itertext()).strip()
        if value:
            return value
    return None


def _description(element: ET.Element) -> str | None:
    for node in list(element):
        if local(node.tag) == "desc":
            value = clean(" ".join("".join(node.itertext()).split()))
            if value:
                return value
    return None


def _source(template: ET.Element, path: str, element_id: str | None) -> dict[str, Any]:
    return {
        "template_id": template.get("id") or "",
        "template_effective_date": template.get("effectiveDate") or "",
        "element_id": element_id,
        "path": path,
    }


def _define_variable_lets(variable: ET.Element) -> dict[str, str]:
    """Expand ART-DECOR ``defineVariable`` as the owner Schematron does."""
    name = str(variable.get("name") or "")
    if not name:
        return {}
    path = str(variable.get("path") or "")
    code = next(
        (child for child in list(variable) if local(child.tag) == "code"),
        None,
    )
    use = next(
        (child for child in list(variable) if local(child.tag) == "use"),
        None,
    )
    selector = ""
    if code is not None and (code.get("code") or code.get("codeSystem")):
        selector = "[hl7:code"
        if code.get("code"):
            selector += f"[@code='{code.get('code')}']"
        if code.get("codeSystem"):
            selector += f"[@codeSystem='{code.get('codeSystem')}']"
        selector += "]"
    use_path = str(use.get("path") or "") if use is not None else ""
    raw_name = f"temp1_{name}"
    lets = {raw_name: f"{path}{selector}/{use_path}"}
    datatype = str(use.get("as") or "") if use is not None else ""
    if datatype == "INT":
        lets[name] = (
            f"if (${raw_name} castable as xs:integer) then "
            f"(${raw_name} cast as xs:integer) else false"
        )
    elif datatype == "CE":
        lets[name] = f"${raw_name}"
    elif datatype == "TS.JULIAN":
        date_name = f"temp2_{name}"
        typed_name = f"temp3_{name}"
        lets[date_name] = (
            f"concat(substring(${raw_name}, 1, 4), '-', "
            f"substring(${raw_name}, 5, 2), '-', substring(${raw_name}, 7, 2))"
        )
        lets[typed_name] = (
            f"if (${date_name} castable as xs:date) then "
            f"(${date_name} cast as xs:date) else false"
        )
        lets[name] = (
            f"days-from-duration(${typed_name} - xs:date('1858-11-17'))"
        )
    elif datatype == "TS":
        lets[name] = f"${raw_name}"
    else:
        lets[name] = "false"
    return lets


def _local_rule_content(
    parent: ET.Element,
    template: ET.Element,
    path: str,
    element_id: str | None,
) -> tuple[dict[str, str], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Compile owner-defined validation and free-form rules in source order."""
    lets: dict[str, str] = {}
    rules: list[dict[str, Any]] = []
    definitions: list[dict[str, Any]] = []
    constraints: list[dict[str, Any]] = []
    for child in list(parent):
        kind = local(child.tag)
        if kind == "let" and child.get("name") and child.get("value"):
            lets[str(child.get("name"))] = str(child.get("value"))
        elif kind == "defineVariable" and child.get("name"):
            expanded = _define_variable_lets(child)
            lets.update(expanded)
            definitions.append({
                "name": str(child.get("name") or ""),
                "path": str(child.get("path") or ""),
                "expanded_lets": expanded,
                "code": next((
                    dict(item.attrib) for item in list(child)
                    if local(item.tag) == "code"
                ), None),
                "use": next((
                    dict(item.attrib) for item in list(child)
                    if local(item.tag) == "use"
                ), None),
            })
        elif kind in {"assert", "report"} and child.get("test"):
            rules.append({
                "kind": kind,
                "test": child.get("test") or "",
                "role": child.get("role") or "error",
                "message": clean("".join(child.itertext())),
                **({"flag": child.get("flag")} if child.get("flag") else {}),
                **({"see": child.get("see")} if child.get("see") else {}),
                "template_id": template.get("id") or "",
                "template_effective_date": template.get("effectiveDate") or "",
                "element_id": element_id or "",
                "path": path,
                "namespaces": _template_namespaces(template),
            })
        elif kind == "constraint":
            text = clean("".join(child.itertext()))
            constraints.append({
                "kind": "constraint",
                "language": (
                    child.get("{http://www.w3.org/XML/1998/namespace}lang")
                    or child.get("language") or ""
                ),
                "text": text,
                "normative_terms": sorted(set(
                    term for term in ("SHALL NOT", "MUST NOT", "SHALL", "MUST", "SHOULD", "MAY")
                    if term in text.upper()
                )),
                "machine_test": None,
                "template_id": template.get("id") or "",
                "template_effective_date": template.get("effectiveDate") or "",
                "element_id": element_id or "",
                "path": path,
            })
    return lets, rules, definitions, constraints


def _parse_attribute(attribute: ET.Element, template: ET.Element, path: str) -> dict[str, Any]:
    name = attribute.get("name") or "attribute"
    namespace_prefix, namespace_uri = _namespace_identity(name, template)
    bindings = [
        binding for node in list(attribute)
        if local(node.tag) == "vocabulary"
        for binding in [_value_set_binding(node, attribute.get("strength"))]
        if binding is not None
    ]
    valuesets = list(dict.fromkeys(binding["id"] for binding in bindings))
    _, _, _, textual_constraints = _local_rule_content(
        attribute, template, path, attribute.get("id")
    )
    return {
        "kind": "attribute",
        "name": name,
        "namespace_prefix": namespace_prefix,
        "namespace_uri": namespace_uri,
        "id": attribute.get("id"),
        "datatype": attribute.get("datatype"),
        "value": _attribute_fixed_value(attribute),
        "optional": (
            attribute.get("isOptional") == "true"
            if attribute.get("isOptional") is not None else None
        ),
        "value_sets": valuesets,
        "value_set_bindings": bindings,
        "properties": _property_constraints(attribute),
        "textual_constraints": textual_constraints,
        "sources": [_source(template, path, attribute.get("id"))],
        "provenance": [{
            "source": "template",
            **_source(template, path, attribute.get("id")),
        }],
        "targets": [],
    }


def _parse_element(
    element: ET.Element,
    template: ET.Element,
    path: tuple[str, ...],
    inherited_closed: bool = False,
) -> dict[str, Any]:
    name = element.get("name") or "hl7:element"
    xsi_type_match = re.search(
        r"\[@xsi:type\s*=\s*(['\"])([^'\"]+)\1\]", name
    )
    namespace_prefix, namespace_uri = _namespace_identity(name, template)
    current = path + (name,)
    current_path = "/".join(current)
    is_closed = inherited_closed or _xml_true(element.get("isClosed"))
    source_kind = element.get("_decor2hl7_source") or "template"
    value_sets, value_set_bindings, codes, fixed, unit = _constraints(element)
    children: list[dict[str, Any]] = []
    attributes: list[dict[str, Any]] = []
    lets, validation_rules, variable_definitions, textual_constraints = (
        _local_rule_content(element, template, current_path, element.get("id"))
    )
    for child in list(element):
        kind = local(child.tag)
        if kind == "attribute" and child.get("name"):
            attributes.append(_parse_attribute(child, template, current_path + "/@" + (child.get("name") or "attribute")))
        elif kind == "element":
            children.append(_parse_element(child, template, current, is_closed))
        elif kind == "choice":
            children.append(_parse_choice(
                child, template, current, is_closed
            ))
        elif kind == "include" and child.get("ref"):
            children.append(_parse_include(
                child, template, current, is_closed
            ))
    return {
        "kind": "element",
        "name": name,
        "namespace_prefix": namespace_prefix,
        "namespace_uri": namespace_uri,
        "template_name": _ascii_name(
            template.get("name") or template.get("displayName")
            or (template.get("id") or "").split(".")[-1]
        ),
        "template_display_name": clean(
            template.get("displayName") or child_text(template, "name")
            or template.get("name") or ""
        ),
        "template_description": _description(template),
        "id": element.get("id"),
        "datatype": element.get("datatype"),
        **(
            {"xsi_type": xsi_type_match.group(2)}
            if xsi_type_match else {}
        ),
        "min": _int(element.get("minimumMultiplicity")),
        "max": _maximum(element.get("maximumMultiplicity")),
        "mandatory": (
            _xml_true(element.get("isMandatory"))
            if element.get("isMandatory") is not None else None
        ),
        "conformance": element.get("conformance"),
        "conditional": str(element.get("conformance") or "").upper() == "C",
        "is_closed": is_closed,
        "reviewed_extension": source_kind == "reviewed-extension",
        "reviewed_spec_branch": source_kind == "reviewed-spec-branch",
        "fixed": fixed,
        "fixed_text": _fixed_text(element),
        "description": _description(element),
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
        "unit": unit or fixed.get("unit"),
        "properties": _property_constraints(element),
        "binding_strength": {
            "cne": "required", "cwe": "extensible",
        }.get(
            str(element.get("strength") or "required").casefold(),
            str(element.get("strength") or "required").casefold(),
        ),
        "attributes": attributes,
        "children": children,
        "contains": element.get("contains"),
        "contains_flexibility": element.get("flexibility"),
        "origin": _source(template, current_path, element.get("id")),
        "sources": [_source(template, current_path, element.get("id"))],
        "provenance": [{
            "source": source_kind,
            **_source(template, current_path, element.get("id")),
            **(
                {"reason": element.get("_decor2hl7_reason") or ""}
                if source_kind in {"reviewed-extension", "reviewed-spec-branch"}
                else {}
            ),
        }],
        "targets": [],
        "validation_rules": validation_rules,
        "lets": lets,
        "variable_definitions": variable_definitions,
        "textual_constraints": textual_constraints,
    }


def _parse_include(
    include: ET.Element,
    template: ET.Element,
    path: tuple[str, ...],
    inherited_closed: bool = False,
) -> dict[str, Any]:
    current_path = "/".join(path)
    lets, validation_rules, variable_definitions, textual_constraints = (
        _local_rule_content(include, template, current_path, include.get("id"))
    )
    return {
        "kind": "include",
        "ref": include.get("ref") or "",
        "flexibility": include.get("flexibility"),
        "min": _int(include.get("minimumMultiplicity")),
        "max": _maximum(include.get("maximumMultiplicity")),
        "mandatory": (
            _xml_true(include.get("isMandatory"))
            if include.get("isMandatory") is not None else None
        ),
        "conformance": include.get("conformance"),
        "conditional": str(include.get("conformance") or "").upper() == "C",
        # An include without its own multiplicity is an inline constraint
        # group. Its contained XML particles retain their own cardinalities;
        # the transparent wrapper must not suppress them at runtime.
        "transparent_inline": include.get("minimumMultiplicity") is None,
        "is_closed": inherited_closed or _xml_true(include.get("isClosed")),
        "children": [],
        "validation_rules": validation_rules,
        "lets": lets,
        "variable_definitions": variable_definitions,
        "textual_constraints": textual_constraints,
    }


def _parse_choice(
    choice: ET.Element,
    template: ET.Element,
    path: tuple[str, ...],
    inherited_closed: bool = False,
) -> dict[str, Any]:
    """Retain an ART-DECOR choice as one bounded transparent particle."""
    children: list[dict[str, Any]] = []
    for branch in list(choice):
        kind = local(branch.tag)
        if kind == "element":
            children.append(_parse_element(
                branch, template, path, inherited_closed
            ))
        elif kind == "include" and branch.get("ref"):
            children.append(_parse_include(
                branch, template, path, inherited_closed
            ))
        elif kind == "choice":
            children.append(_parse_choice(
                branch, template, path, inherited_closed
            ))
    current_path = "/".join(path)
    source = _source(template, current_path, None)
    lets, validation_rules, variable_definitions, textual_constraints = (
        _local_rule_content(choice, template, current_path, None)
    )
    return {
        "kind": "choice",
        "min": _int(choice.get("minimumMultiplicity")),
        "max": _maximum(choice.get("maximumMultiplicity")),
        "mandatory": (
            _xml_true(choice.get("isMandatory"))
            if choice.get("isMandatory") is not None else None
        ),
        "conformance": choice.get("conformance"),
        "conditional": str(choice.get("conformance") or "").upper() == "C",
        "transparent_inline": False,
        "is_closed": inherited_closed or _xml_true(choice.get("isClosed")),
        "children": children,
        "origin": source,
        "sources": [source],
        "provenance": [{"source": "template-choice", **source}],
        "targets": [],
        "validation_rules": validation_rules,
        "lets": lets,
        "variable_definitions": variable_definitions,
        "textual_constraints": textual_constraints,
    }


def _template_context(template: ET.Element) -> dict[str, str] | None:
    context = next(
        (node for node in list(template) if local(node.tag) == "context"),
        None,
    )
    if context is None:
        return None
    return {
        key: str(context.get(key) or "")
        for key in ("id", "path") if context.get(key) is not None
    }


def _template_context_attributes(template: ET.Element) -> list[dict[str, Any]]:
    """Compile attributes whose owner is selected by the template context."""
    return [
        _parse_attribute(
            child, template, "@" + str(child.get("name") or "attribute")
        )
        for child in list(template)
        if local(child.tag) == "attribute" and child.get("name")
    ]


def _direct_template_rules(template: ET.Element) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    template_closed = _xml_true(template.get("isClosed"))
    for child in list(template):
        kind = local(child.tag)
        if kind == "element":
            result.append(_parse_element(child, template, (), template_closed))
        elif kind == "choice":
            result.append(_parse_choice(child, template, (), template_closed))
        elif kind == "include" and child.get("ref"):
            result.append(_parse_include(child, template, (), template_closed))
    return result

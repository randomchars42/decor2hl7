"""Expand the executable CDA tree from exact selected templates and datatypes.

Published child templates are executable design; SPEC prototypes supply
specialization diagnostics and reviewed branch evidence, not merged constraints.
Include groups remain transparent and contains expands the referenced template.
"""

from __future__ import annotations
from collections import defaultdict, deque
from copy import deepcopy
import json
from typing import Any, Iterable, Mapping, Sequence
import xml.etree.ElementTree as ET
from ..retrieval.xml import local
from .datatypes import POLYMORPHIC_COMPLEX_ROOTS, classify_datatype, datatype_definition, expand_datatype
from .extensions import CdaExtension
from ...lib.terminology import NULL_FLAVOR_CODE_SYSTEM
from .core import DefinitionIndex, element_definition, resolve_definition
from .cda_identity import TemplateKey, _ascii_name, _key, _particle_key, _transparent_element_children, _unique_sources, _xml_key
from .cda_source import TEMPLATE_PROTOTYPE_RELATIONSHIP, _direct_template_rules, _local_rule_content, _template_context, _template_context_attributes, _template_relations, select_template


def _merge_context_attribute(
    owner: dict[str, Any], attribute: Mapping[str, Any],
) -> None:
    """Apply one template-context attribute to its concrete XML owner."""
    key = _xml_key(str(attribute.get("name") or ""))
    existing = next(
        (
            item for item in owner.get("attributes", [])
            if _xml_key(str(item.get("name") or "")) == key
        ),
        None,
    )
    if existing is None:
        owner.setdefault("attributes", []).append(deepcopy(dict(attribute)))
        return
    old_value = existing.get("value")
    new_value = attribute.get("value")
    if old_value is not None and new_value is not None and old_value != new_value:
        raise ValueError(
            "conflicting ART-DECOR context attributes @"
            f"{attribute.get('name')}: {old_value!r} != {new_value!r}"
        )
    for name in ("datatype", "value", "optional"):
        if existing.get(name) is None and attribute.get(name) is not None:
            existing[name] = deepcopy(attribute.get(name))
    existing["value_sets"] = list(dict.fromkeys(
        list(existing.get("value_sets", []))
        + list(attribute.get("value_sets", []))
    ))
    existing["value_set_bindings"] = list(existing.get(
        "value_set_bindings", []
    )) + [
        deepcopy(item) for item in attribute.get("value_set_bindings", [])
        if item not in existing.get("value_set_bindings", [])
    ]
    existing["sources"] = _unique_sources(
        list(existing.get("sources", [])) + list(attribute.get("sources", []))
    )
    existing.setdefault("provenance", []).extend(
        deepcopy(list(attribute.get("provenance", [])))
    )


def _apply_document_template_context(
    document: list[dict[str, Any]], template: ET.Element,
) -> None:
    """Apply rules located at the representing template's own context."""
    attributes = _template_context_attributes(template)
    roots = list(_transparent_element_children(document))
    root_path = str(
        (roots[0].get("origin") or {}).get("path")
        if roots else ""
    )
    lets, rules, definitions, constraints = _local_rule_content(
        template, template, root_path, None
    )
    if not any((attributes, lets, rules, definitions, constraints)):
        return
    if len(roots) != 1:
        raise ValueError(
            "document template context rules require exactly one root "
            f"element; found {len(roots)}"
        )
    for attribute in attributes:
        _merge_context_attribute(roots[0], attribute)
    roots[0].setdefault("lets", {}).update(lets)
    roots[0].setdefault("validation_rules", []).extend(rules)
    roots[0].setdefault("variable_definitions", []).extend(definitions)
    roots[0].setdefault("textual_constraints", []).extend(constraints)


def _sequence_key(node: Mapping[str, Any]) -> tuple[str, str]:
    if node.get("kind") == "element":
        key = _xml_key(str(node.get("name") or ""))
        # Repeated CDA wrappers (component, entry, entryRelationship, ...) are
        # semantically distinguished by the template they contain.  Matching
        # only by sibling position causes constraints from the wrong section or
        # entry to leak across template versions.
        if node.get("contains"):
            key += "|contains:" + str(node.get("contains"))
        return "element", key
    return "include", str(node.get("ref") or "")


def _constraint_limit(value: Any) -> float | None:
    if value == "*":
        return float("inf")
    if isinstance(value, int):
        return float(value)
    return None


def _spec_constraint_diagnostics(
    parent: Mapping[str, Any],
    child: Mapping[str, Any],
    effective: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Describe explicit child occurrence constraints that broaden a SPEC parent."""
    changes: list[dict[str, Any]] = []
    parent_min = parent.get("min")
    child_min = child.get("min")
    if (
        isinstance(parent_min, int)
        and isinstance(child_min, int)
        and child_min < parent_min
    ):
        changes.append({
            "property": "minimumMultiplicity",
            "parent": parent_min,
            "child": child_min,
        })

    parent_max = _constraint_limit(parent.get("max"))
    child_max = _constraint_limit(child.get("max"))
    if (
        parent_max is not None
        and child_max is not None
        and child_max > parent_max
    ):
        changes.append({
            "property": "maximumMultiplicity",
            "parent": parent.get("max"),
            "child": child.get("max"),
        })

    if bool(parent.get("mandatory")) and not bool(effective.get("mandatory")):
        changes.append({
            "property": "mandatory",
            "parent": True,
            "child": False,
        })
    if not changes:
        return []

    parent_origin = dict(parent.get("origin", {}))
    child_origin = dict(child.get("origin", {}))
    parent_identity = str(parent_origin.get("template_id") or "parent template")
    child_identity = str(child_origin.get("template_id") or "specialized template")
    path = str(
        child_origin.get("path")
        or child.get("name")
        or (
            f"include:{child.get('ref')}"
            if child.get("kind") == "include" else None
        )
        or "template item"
    )
    summary = ", ".join(
        f"{change['property']} {change['parent']} -> {change['child']}"
        for change in changes
    )
    return [{
        "code": "spec-constraint-weakening",
        "severity": "warning",
        "policy": "explicit-child-constraint-authoritative",
        "message": (
            f"{child_identity} weakens SPEC parent {parent_identity} at {path} "
            f"({summary}); using the explicit child constraint"
        ),
        "path": path,
        "parent": parent_origin,
        "child": child_origin,
        "changes": changes,
    }]


def _unique_constraint_diagnostics(
    diagnostics: Iterable[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for diagnostic in diagnostics:
        serial = dict(diagnostic)
        key = json.dumps(serial, sort_keys=True, ensure_ascii=True)
        if key in seen:
            continue
        seen.add(key)
        result.append(serial)
    return result


def _extract_constraint_diagnostics(
    nodes: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    for node in nodes:
        diagnostics.extend(node.pop("_constraint_diagnostics", []))
        diagnostics.extend(_extract_constraint_diagnostics(node.get("children", [])))
    return _unique_constraint_diagnostics(diagnostics)


def _owner_rule_diagnostics(
    nodes: Iterable[Mapping[str, Any]],
    inherited_rules: Iterable[Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Expose free-form and conditional rules that cannot be inferred safely.

    ART-DECOR defines ``constraint`` as free-form markup, whereas executable
    conditions are expressed with Schematron ``assert``/``report``.  The
    compiler therefore preserves prose but never translates English into an
    invented XPath expression.
    """
    diagnostics: list[dict[str, Any]] = []
    parent_rules = list(inherited_rules)
    for node in nodes:
        rules = list(node.get("validation_rules", []))
        textual = list(node.get("textual_constraints", []))
        for constraint in textual:
            normative = list(constraint.get("normative_terms", []))
            diagnostics.append({
                "code": "textual-constraint-not-executable",
                "severity": (
                    "warning"
                    if any(term.startswith(("SHALL", "MUST")) for term in normative)
                    else "info"
                ),
                "policy": "preserve-owner-free-form-markup",
                "message": (
                    "ART-DECOR <constraint> is free-form markup and has no "
                    "machine test; it is preserved without inferring XPath: "
                    + str(constraint.get("text") or "")
                ),
                "path": str(constraint.get("path") or ""),
                "source": dict(constraint),
            })

        if str(node.get("conformance") or "").upper() == "C":
            name = str(node.get("name") or "")
            local_name = name.split("[", 1)[0].split(":", 1)[-1]
            related_rules = [
                rule for rule in parent_rules + rules
                if local_name and local_name in str(rule.get("test") or "")
            ]
            evidence: list[str] = []
            if "[" in name:
                evidence.append("element-name-predicate")
            if textual:
                evidence.append("textual-constraint")
            if related_rules:
                evidence.append("schematron-rule")
            source = dict(node.get("origin") or {})
            if not evidence:
                diagnostics.append({
                    "code": "conditional-conformance-condition-missing",
                    "severity": "error",
                    "policy": "owner-conformance-C-requires-stated-condition",
                    "message": (
                        "ART-DECOR conformance C requires a stated condition, "
                        f"but none is attached to {name or node.get('kind')}"
                    ),
                    "path": str(source.get("path") or name),
                    "source": source,
                })
            elif not related_rules:
                diagnostics.append({
                    "code": "conditional-conformance-not-machine-enforced",
                    "severity": "warning",
                    "policy": "do-not-infer-condition-from-prose-or-selector",
                    "message": (
                        "ART-DECOR conformance C has stated condition evidence "
                        f"({', '.join(evidence)}) but no associated executable "
                        "assert/report; presence remains input-activated"
                    ),
                    "path": str(source.get("path") or name),
                    "source": source,
                    "condition_evidence": evidence,
                })

        child_parent_rules = parent_rules + rules
        diagnostics.extend(_owner_rule_diagnostics(
            list(node.get("children", [])), child_parent_rules
        ))
        for attribute in node.get("attributes", []):
            for constraint in attribute.get("textual_constraints", []):
                diagnostics.append({
                    "code": "textual-constraint-not-executable",
                    "severity": "warning" if any(
                        term.startswith(("SHALL", "MUST"))
                        for term in constraint.get("normative_terms", [])
                    ) else "info",
                    "policy": "preserve-owner-free-form-markup",
                    "message": (
                        "ART-DECOR <constraint> is free-form markup and has no "
                        "machine test; it is preserved without inferring XPath: "
                        + str(constraint.get("text") or "")
                    ),
                    "path": str(constraint.get("path") or ""),
                    "source": dict(constraint),
                })
    return _unique_constraint_diagnostics(diagnostics)


def _prototype_constraint_diagnostics(
    prototype: list[dict[str, Any]], current: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Compare explicitly matching nodes without merging the prototype.

    ART-DECOR uses the first SPEC relationship as an editor prototype. The
    stored specialized template is the executable design. This comparison
    keeps non-monotonic explicit constraints visible while leaving omitted
    prototype properties and nodes omitted.
    """
    parent_occ: dict[tuple[str, str], list[int]] = defaultdict(list)
    parent_by_id: dict[str, list[int]] = defaultdict(list)
    for index, node in enumerate(prototype):
        parent_occ[_sequence_key(node)].append(index)
        if node.get("kind") == "element" and node.get("id"):
            parent_by_id[str(node.get("id"))].append(index)

    used: set[int] = set()
    result: list[dict[str, Any]] = []
    for node in current:
        key = _sequence_key(node)
        choices = [index for index in parent_occ.get(key, []) if index not in used]
        match = choices[0] if choices else None
        if match is None and node.get("kind") == "element" and node.get("id"):
            by_id = [index for index in parent_by_id.get(str(node.get("id")), []) if index not in used]
            if by_id:
                match = by_id[0]
        if match is None:
            continue
        used.add(match)
        parent_node = prototype[match]
        result.extend(_spec_constraint_diagnostics(parent_node, node, node))
        result.extend(_prototype_constraint_diagnostics(
            list(parent_node.get("children", [])),
            list(node.get("children", [])),
        ))
    return result


def _effective_template(
    template: ET.Element,
    templates: dict[str, list[ET.Element]],
    memo: dict[TemplateKey, list[dict[str, Any]]],
    stack: tuple[TemplateKey, ...] = (),
) -> list[dict[str, Any]]:
    key = _key(template)
    if key in memo:
        return deepcopy(memo[key])
    effective = _direct_template_rules(template)
    # The owner implementation uses the first SPEC relationship as the editor
    # prototype. It does not expand SPEC in getExpandedTemplate. Preserve the
    # same order and use the prototype only to diagnose explicit broadening.
    relation = next(iter(_template_relations(
        template, {TEMPLATE_PROTOTYPE_RELATIONSHIP}
    )), None)
    if relation is not None:
        prototype = select_template(
            templates,
            relation.get("template") or "",
            relation.get("flexibility"),
        )
        if prototype is not None and _key(prototype) not in stack + (key,):
            diagnostics = _prototype_constraint_diagnostics(
                _direct_template_rules(prototype), effective
            )
            if diagnostics and effective:
                effective[0]["_constraint_diagnostics"] = (
                    _unique_constraint_diagnostics(diagnostics)
                )
    memo[key] = deepcopy(effective)
    return effective


def _compiled_element_matches(
    nodes: Iterable[Mapping[str, Any]], element_id: str,
) -> list[Mapping[str, Any]]:
    result: list[Mapping[str, Any]] = []
    for node in nodes:
        if node.get("kind") == "element" and node.get("id") == element_id:
            result.append(node)
        result.extend(_compiled_element_matches(
            list(node.get("children", [])), element_id
        ))
    return result


def _direct_source_elements(
    parent: ET.Element,
) -> list[tuple[ET.Element, int, ET.Element]]:
    """Return direct ART-DECOR element children, flattening one choice."""
    result: list[tuple[ET.Element, int, ET.Element]] = []
    for index, child in enumerate(list(parent)):
        if local(child.tag) == "element":
            result.append((parent, index, child))
        elif local(child.tag) == "choice":
            result.extend(
                (child, branch_index, branch)
                for branch_index, branch in enumerate(list(child))
                if local(branch.tag) == "element"
            )
    return result


def _resolved_containment_key(
    element: ET.Element, templates: dict[str, list[ET.Element]],
) -> TemplateKey | None:
    reference = element.get("contains") or ""
    if not reference:
        return None
    target = select_template(templates, reference, element.get("flexibility"))
    return _key(target) if target is not None else None


def _spec_choice_branch(
    parent: ET.Element,
    templates: dict[str, list[ET.Element]],
    extension: CdaExtension,
) -> tuple[ET.Element, TemplateKey]:
    """Find one exact target/replaced choice pair in the parent's SPEC chain."""
    wanted = (extension["template_id"], extension["template_effective_date"])
    replaced = (
        extension["replaces_template_id"],
        extension["replaces_template_effective_date"],
    )
    matches: list[tuple[ET.Element, TemplateKey]] = []
    queue = deque(
        target
        for relation in _template_relations(parent, {"SPEC"})
        for target in [select_template(
            templates,
            relation.get("template") or "",
            relation.get("flexibility"),
        )]
        if target is not None
    )
    seen: set[TemplateKey] = set()
    while queue:
        ancestor = queue.popleft()
        ancestor_key = _key(ancestor)
        if ancestor_key in seen:
            continue
        seen.add(ancestor_key)
        hosts = [
            node for node in ancestor.iter()
            if local(node.tag) == "element"
            and node.get("id") == extension["parent_element_id"]
        ]
        for host in hosts:
            for choice in list(host):
                if local(choice.tag) != "choice":
                    continue
                branches = [
                    branch for branch in list(choice)
                    if local(branch.tag) == "element"
                    and branch.get("name") == extension["element_name"]
                ]
                if not any(
                    _resolved_containment_key(branch, templates) == replaced
                    for branch in branches
                ):
                    continue
                matches.extend(
                    (branch, ancestor_key)
                    for branch in branches
                    if _resolved_containment_key(branch, templates) == wanted
                )
        queue.extend(
            target
            for relation in _template_relations(ancestor, {"SPEC"})
            for target in [select_template(
                templates,
                relation.get("template") or "",
                relation.get("flexibility"),
            )]
            if target is not None
        )
    if len(matches) != 1:
        raise ValueError(
            "reviewed CDA SPEC branch must resolve one exact sibling choice "
            f"between {replaced[0]}@{replaced[1]} and "
            f"{wanted[0]}@{wanted[1]}; found {len(matches)}"
        )
    return matches[0]


def _select_reviewed_spec_branch(
    parent: ET.Element,
    templates: dict[str, list[ET.Element]],
    extension: CdaExtension,
) -> None:
    source_hosts = [
        node for node in parent.iter()
        if local(node.tag) == "element"
        and node.get("id") == extension["parent_element_id"]
    ]
    if len(source_hosts) != 1:
        raise ValueError(
            f"CDA extension parent element {extension['parent_element_id']} "
            "must occur directly in the reviewed parent template"
        )
    replaced = (
        extension["replaces_template_id"],
        extension["replaces_template_effective_date"],
    )
    current = [
        item for item in _direct_source_elements(source_hosts[0])
        if item[2].get("name") == extension["element_name"]
        and _resolved_containment_key(item[2], templates) == replaced
    ]
    if len(current) != 1:
        raise ValueError(
            "reviewed CDA SPEC branch must replace one exact explicit "
            f"containment {replaced[0]}@{replaced[1]}; found {len(current)}"
        )
    prototype, prototype_key = _spec_choice_branch(
        parent, templates, extension
    )
    container, index, old = current[0]
    replacement = deepcopy(prototype)
    replacement.set("flexibility", extension["template_effective_date"])
    replacement.set("_decor2hl7_source", "reviewed-spec-branch")
    replacement.set("_decor2hl7_reason", extension["reason"])
    replacement.set("_decor2hl7_spec_template_id", prototype_key[0])
    replacement.set("_decor2hl7_spec_template_effective_date", prototype_key[1])
    container.remove(old)
    container.insert(index, replacement)


def _apply_reviewed_extensions(
    templates: dict[str, list[ET.Element]],
    document_id: str,
    document_effective: str | None,
    explicit_reachable: Mapping[TemplateKey, ET.Element],
    extensions: Iterable[CdaExtension],
) -> list[CdaExtension]:
    """Apply reviewed exact open-template and SPEC-choice overlays."""
    applied: list[CdaExtension] = []
    memo: dict[TemplateKey, list[dict[str, Any]]] = {}
    for extension in extensions:
        if (
            extension["document_template_id"] != document_id
            or extension["document_template_effective_date"]
            != str(document_effective or "")
        ):
            raise ValueError(
                "CDA extension document identity does not match the selected "
                f"template: {extension['document_template_id']}@"
                f"{extension['document_template_effective_date']}"
            )
        parent_key = (
            extension["parent_template_id"],
            extension["parent_template_effective_date"],
        )
        target_key = (
            extension["template_id"], extension["template_effective_date"],
        )
        if select_template(templates, *target_key) is None:
            raise ValueError(
                "CDA extension target template was not fetched exactly: "
                f"{target_key[0]}@{target_key[1]}"
            )
        if parent_key not in explicit_reachable:
            raise ValueError(
                "CDA extension parent is not explicitly reachable from the "
                f"selected document: {parent_key[0]}@{parent_key[1]}"
            )
        parent = select_template(templates, *parent_key)
        if parent is None:
            raise ValueError(
                f"CDA extension parent template was not fetched: "
                f"{parent_key[0]}@{parent_key[1]}"
            )
        effective_parent = _effective_template(parent, templates, memo)
        effective_matches = _compiled_element_matches(
            effective_parent, extension["parent_element_id"]
        )
        if len(effective_matches) != 1:
            raise ValueError(
                f"CDA extension parent element {extension['parent_element_id']} "
                f"resolved {len(effective_matches)} times in "
                f"{parent_key[0]}@{parent_key[1]}"
            )
        if effective_matches[0].get("is_closed"):
            raise ValueError(
                "CDA extension cannot attach below closed element "
                f"{parent_key[0]}@{parent_key[1]}#"
                f"{extension['parent_element_id']}"
            )
        if extension.get("operation") == "select_spec_branch":
            _select_reviewed_spec_branch(parent, templates, extension)
            applied.append(extension)
            memo.clear()
            continue
        if any(
            child.get("kind") == "element"
            and child.get("name") == extension["element_name"]
            and child.get("contains") == extension["template_id"]
            for child in effective_matches[0].get("children", [])
        ):
            raise ValueError(
                f"CDA extension {extension['template_id']} is already explicitly "
                f"contained by {parent_key[0]}@{parent_key[1]}"
            )
        source_matches = [
            node for node in parent.iter()
            if local(node.tag) == "element"
            and node.get("id") == extension["parent_element_id"]
        ]
        if len(source_matches) != 1:
            raise ValueError(
                f"CDA extension parent element {extension['parent_element_id']} "
                "must occur directly in the reviewed parent template"
            )
        host = source_matches[0]
        synthetic_id = (
            "decor2hl7-extension:"
            f"{extension['parent_element_id']}:"
            f"{extension['template_id']}@{extension['template_effective_date']}"
        )
        child = ET.Element("element", {
            "name": extension["element_name"],
            "id": synthetic_id,
            "contains": extension["template_id"],
            "flexibility": extension["template_effective_date"],
            "minimumMultiplicity": str(extension["minimum_multiplicity"]),
            "maximumMultiplicity": str(extension["maximum_multiplicity"]),
            "conformance": extension["conformance"],
            "_decor2hl7_source": "reviewed-extension",
            "_decor2hl7_reason": extension["reason"],
        })
        host.append(child)
        applied.append(extension)
        memo.clear()
    return applied


def _final_min(value: Any) -> int:
    return int(value) if isinstance(value, int) else 0


def _final_max(value: Any) -> int | None:
    if value == "*":
        return None
    return int(value) if isinstance(value, int) else 1


def _expand_nodes(
    nodes: list[dict[str, Any]],
    templates: dict[str, list[ET.Element]],
    memo: dict[TemplateKey, list[dict[str, Any]]],
    stack: tuple[TemplateKey, ...],
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for raw in nodes:
        node = deepcopy(raw)
        if node.get("kind") == "include":
            target = select_template(
                templates, str(node.get("ref") or ""), node.get("flexibility")
            )
            node["min"] = _final_min(node.get("min"))
            node["max"] = _final_max(node.get("max"))
            node["mandatory"] = bool(node.get("mandatory"))
            node["children"] = []
            if target is not None and _key(target) not in stack:
                effective = _effective_template(target, templates, memo)
                target_lets, target_rules, target_variables, target_constraints = (
                    _local_rule_content(
                        target,
                        target,
                        str((_template_context(target) or {}).get("path") or ""),
                        None,
                    )
                )
                node["template_id"] = target.get("id")
                node["template_effective_date"] = target.get("effectiveDate")
                node["template_status_code"] = target.get("statusCode")
                node["context"] = _template_context(target)
                node["attributes"] = _template_context_attributes(target)
                node.setdefault("lets", {}).update(target_lets)
                node.setdefault("validation_rules", []).extend(target_rules)
                node.setdefault("variable_definitions", []).extend(target_variables)
                node.setdefault("textual_constraints", []).extend(target_constraints)
                node["children"] = _expand_nodes(
                    effective, templates, memo, stack + (_key(target),)
                )
            out.append(node)
            continue

        node["min"] = _final_min(node.get("min"))
        node["max"] = _final_max(node.get("max"))
        node["mandatory"] = bool(node.get("mandatory"))
        node["children"] = _expand_nodes(
            list(node.get("children", [])), templates, memo, stack
        )
        reference = node.get("contains")
        if reference:
            target = select_template(
                templates,
                str(reference),
                node.get("contains_flexibility"),
            )
            if target is not None and _key(target) not in stack:
                effective = _effective_template(target, templates, memo)
                contained = _expand_nodes(
                    effective, templates, memo, stack + (_key(target),)
                )
                _require_contained_root(contained)
                target_lets, target_rules, target_variables, target_constraints = (
                    _local_rule_content(
                        target,
                        target,
                        str((_template_context(target) or {}).get("path") or ""),
                        None,
                    )
                )
                node["children"].append({
                    "kind": "template",
                    "ref": target.get("id"),
                    "template_id": target.get("id"),
                    "template_effective_date": target.get("effectiveDate"),
                    "min": 0,
                    "max": 1,
                    "mandatory": False,
                    "transparent_inline": True,
                    "template_status_code": target.get("statusCode"),
                    "context": _template_context(target),
                    "attributes": _template_context_attributes(target),
                    "children": contained,
                    "validation_rules": target_rules,
                    "lets": target_lets,
                    "variable_definitions": target_variables,
                    "textual_constraints": target_constraints,
                })
        out.append(node)
    return out


def _require_contained_root(nodes: list[dict[str, Any]]) -> bool:
    """Make a ``contains`` template's concrete root present with its owner."""
    for node in nodes:
        if node.get("kind") == "element":
            if str(node.get("conformance") or "").upper() != "NP":
                node["min"] = max(1, int(node.get("min") or 0))
            return True
        if node.get("kind") in {"include", "template", "choice"} and _require_contained_root(
            list(node.get("children", []))
        ):
            node["transparent_inline"] = True
            return True
    return False


def _model_source(
    node: Mapping[str, Any], path: str, part: str, source: str = "datatype",
) -> dict[str, Any]:
    raw_origin = node.get("origin")
    origin: Mapping[str, Any] = (
        raw_origin if isinstance(raw_origin, Mapping) else {}
    )
    return {
        "template_id": str(origin.get("template_id") or ""),
        "template_effective_date": str(origin.get("template_effective_date") or ""),
        "element_id": None,
        "path": path,
        "source": source,
        "datatype": str(node.get("datatype") or ""),
        "datatype_part": part,
    }


def _datatype_source(node: Mapping[str, Any], path: str, part: str) -> dict[str, Any]:
    return _model_source(node, path, part)


def _datatype_child(
    parent: Mapping[str, Any], name: str, datatype: str,
    minimum: int, maximum: int | None, path: str,
) -> dict[str, Any]:
    source = _datatype_source(parent, path, name)
    return {
        "kind": "element",
        "name": name,
        "template_name": parent.get("template_name"),
        "template_display_name": parent.get("template_display_name"),
        "template_description": parent.get("template_description"),
        "id": None,
        "datatype": datatype,
        "min": minimum,
        "max": maximum,
        "mandatory": False,
        "conformance": None,
        "fixed": {},
        "fixed_text": None,
        "value_sets": [],
        "value_set_bindings": [],
        "codes": [],
        "unit": None,
        "attributes": [],
        "children": [],
        "contains": None,
        "contains_flexibility": None,
        "origin": source,
        # Sources address this physical node.  Ancestor evidence belongs in
        # provenance only; treating it as another source key aliases children
        # and attributes back onto the ancestor target.
        "sources": [source],
        "provenance": [source] + (
            list(parent.get("provenance", [])) if parent.get("model_derived") else []
        ),
        "targets": [],
        "validation_rules": [],
        "lets": {},
        "datatype_derived": True,
        "datatype_expansion_depth": int(parent.get("datatype_expansion_depth") or 0) + 1,
    }


def _datatype_attribute(
    parent: Mapping[str, Any], name: str, datatype: str, optional: bool, path: str,
) -> dict[str, Any]:
    source = _datatype_source(parent, path, "@" + name)
    return {
        "kind": "attribute",
        "name": name,
        "id": None,
        "datatype": datatype,
        "value": None,
        "optional": optional,
        "value_sets": [],
        "value_set_bindings": [],
        "sources": [source],
        "provenance": [source] + (
            list(parent.get("provenance", [])) if parent.get("model_derived") else []
        ),
        "targets": [],
        "datatype_derived": True,
    }


def _expand_datatype_structure(
    nodes: list[dict[str, Any]],
    definitions: DefinitionIndex | None = None,
    stack: tuple[str, ...] = (),
) -> None:
    """Overlay explicit template constraints on recursively expanded datatypes."""
    def schema_datatype(name: str) -> Any | None:
        """Resolve a declared datatype flavour to its nearest pinned XSD type."""
        current = name
        seen: set[str] = set()
        while current and current not in seen:
            seen.add(current)
            if definitions is not None and current in definitions:
                resolved = resolve_definition(
                    definitions, current,
                )
                return resolved if resolved.category == "datatype" else None
            if classify_datatype(current) not in {"datatype", "alias"}:
                return None
            current = str(datatype_definition(current).base or "")
        return None

    def representation_type(name: str) -> str | None:
        current = name
        seen: set[str] = set()
        while current and current not in seen:
            seen.add(current)
            if classify_datatype(current) in {"datatype", "alias"}:
                policy = expand_datatype(current)
                if policy.value_representation is not None:
                    return current
            definition = (
                definitions.get(current) if definitions is not None else None
            )
            current = str(definition.base or "") if definition is not None else ""
        return None

    for node in nodes:
        if node.get("kind") != "element":
            _expand_datatype_structure(
                list(node.get("children", [])), definitions, stack
            )
            continue
        declared = str(node.get("datatype") or "")
        classification = classify_datatype(declared)
        schema_definition = schema_datatype(declared)
        if schema_definition is not None:
            classification = "datatype"
            node["representation_attributes"] = [
                attribute.name for attribute in schema_definition.attributes
            ]
            if schema_definition.mixed:
                node["mixed_content"] = True
        if classification == "unsupported":
            raise ValueError(
                f"unsupported HL7 V3 datatype {declared!r} at {node.get('origin', {}).get('path') or node.get('name')}"
            )
        normalized = declared.upper()
        representation_name = representation_type(declared)
        representation_definition = (
            expand_datatype(representation_name) if representation_name else None
        )
        if representation_name:
            node["representation_datatype"] = representation_name
        if (
            representation_definition is not None
            and representation_definition.non_null_required_parts
        ):
            node["non_null_required_parts"] = list(
                representation_definition.non_null_required_parts
            )
        current_path = str(node.get("origin", {}).get("path") or node.get("name") or "")
        if representation_definition is not None or schema_definition is not None:
            represented_attributes = set(
                representation_definition.value_representation.attributes
                if representation_definition is not None
                and representation_definition.value_representation is not None else ()
            )
            if (
                representation_definition is not None
                and representation_definition.value_representation is not None
                and representation_definition.value_representation.attribute
            ):
                represented_attributes.add(
                    representation_definition.value_representation.attribute
                )
            existing_attributes: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for item in node.get("attributes", []):
                existing_attributes[
                    _particle_key("@" + str(item.get("name") or ""))
                ].append(item)
            attributes = (
                schema_definition.attributes if schema_definition is not None
                else representation_definition.attributes  # type: ignore[union-attr]
            )
            for attribute in attributes:
                if attribute.name in represented_attributes:
                    continue
                key = _particle_key("@" + attribute.name)
                if key in existing_attributes:
                    for existing in existing_attributes[key]:
                        existing.setdefault("datatype", attribute.datatype)
                        existing.setdefault("provenance", []).append({
                            **_datatype_source(node, current_path + "/@" + attribute.name, "@" + attribute.name),
                            "source": "template + datatype",
                        })
                else:
                    derived_attribute = _datatype_attribute(
                        node, attribute.name, attribute.datatype, attribute.optional,
                        current_path + "/@" + attribute.name,
                    )
                    if attribute.name in node.get("fixed", {}):
                        derived_attribute["value"] = node["fixed"][attribute.name]
                    node.setdefault("attributes", []).append(derived_attribute)
            existing_children: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for item in node.get("children", []):
                if item.get("kind") == "element":
                    existing_children[
                        _particle_key(str(item.get("name") or ""))
                    ].append(item)
            if (
                normalized not in stack
                # A derived node that already has a scalar XML representation
                # is a writable boundary.  Complex nodes continue through the
                # XSD graph until such a boundary or a schema cycle is reached.
                and not (
                    node.get("datatype_derived")
                    and representation_definition is not None
                    and representation_definition.value_representation is not None
                )
            ):
                parts = (
                    schema_definition.parts if schema_definition is not None
                    else representation_definition.parts  # type: ignore[union-attr]
                )
                for part in parts:
                    key = _particle_key(part.name)
                    part_path = current_path + "/" + part.name
                    if key in existing_children:
                        for child in existing_children[key]:
                            if not child.get("datatype"):
                                child["datatype"] = part.datatype
                            child.setdefault("provenance", []).append({
                                **_datatype_source(node, part_path, part.name),
                                "source": "template + datatype",
                            })
                    else:
                        child = _datatype_child(
                            node, part.name, part.datatype,
                            part.minimum, part.maximum, part_path,
                        )
                        node.setdefault("children", []).append(child)
                        existing_children[key].append(child)
                _order_children_by_model(node, parts)
        _expand_datatype_structure(
            list(node.get("children", [])),
            definitions,
            stack + ((normalized,) if normalized else ()),
        )


def _materialize_polymorphic_structure(
    nodes: list[dict[str, Any]], definitions: DefinitionIndex,
) -> None:
    """Expose reviewed complex datatype choices below one physical element.

    The wrapper is transparent XML structure. Its children remain ordinary
    compiled datatype nodes, while the renderer consumes the wrapper's generic
    ``xsi_type`` metadata on the already-created parent element.
    """
    subtypes = getattr(definitions, "subtypes", {})
    abstract_types: set[str] = definitions.abstract_types

    def visit(items: list[dict[str, Any]]) -> None:
        for node in items:
            existing_children = list(node.get("children", []))
            visit(existing_children)
            if node.get("kind") != "element":
                continue
            declared = str(node.get("datatype") or "").upper()
            if declared not in POLYMORPHIC_COMPLEX_ROOTS:
                continue
            origin = node.get("origin", {})
            path = str(origin.get("path") or node.get("name") or "")
            if node.get("datatype_derived") and "@xsi:type" not in path:
                continue
            for subtype in sorted(subtypes.get(declared, set())):
                if subtype in abstract_types or subtype not in definitions:
                    continue
                definition = resolve_definition(definitions, subtype)
                branch_path = path + f"_as_{_ascii_name(subtype)}"
                branch_source = {
                    **_model_source(
                        {**node, "datatype": declared}, branch_path, subtype,
                        source="hl7-datatype-choice",
                    ),
                    "datatype": declared,
                    "datatype_part": subtype,
                }
                branch_parent = {
                    **node,
                    "datatype": subtype,
                    "origin": {**dict(origin), "path": branch_path},
                    "model_derived": True,
                    "provenance": list(node.get("provenance", []))
                    + [branch_source],
                }
                children = [
                    _datatype_child(
                        branch_parent, part.name, part.datatype,
                        part.minimum, part.maximum,
                        branch_path + "/" + part.name,
                    )
                    for part in definition.parts
                ]
                if str(node.get("conformance") or "").upper() == "NP":
                    for child in children:
                        child["conformance"] = "NP"
                _expand_datatype_structure(children, definitions, (subtype,))
                policy = expand_datatype(subtype)
                node.setdefault("children", []).append({
                    "kind": "datatype_choice",
                    "datatype": subtype,
                    "declared_datatype": declared,
                    "xsi_type": subtype,
                    "min": 0,
                    "max": 1,
                    "mandatory": False,
                    "conformance": node.get("conformance"),
                    "children": children,
                    "origin": branch_source,
                    "sources": [branch_source],
                    "provenance": [branch_source],
                    "targets": [],
                    "validation_rules": [],
                    "lets": {},
                    "requirement_owner": branch_path,
                    "non_null_required_parts": list(
                        policy.non_null_required_parts
                    ),
                })

    visit(nodes)


def _normalize_prohibited_subtrees(
    nodes: Sequence[dict[str, Any]], *, inherited: bool = False,
) -> None:
    """Make prohibition effective for every synthesized descendant.

    ART-DECOR may prohibit a particle whose CDA datatype or RIM class has
    required children. Those children describe a value that cannot exist at
    this document location; retaining their local cardinalities would make the
    compiled tree self-contradictory and expose unreachable writable targets.
    """
    for node in nodes:
        prohibited = inherited or (
            str(node.get("conformance") or "").upper() == "NP"
        )
        if prohibited:
            node["conformance"] = "NP"
            node["min"] = 0
            node["mandatory"] = False
        _normalize_prohibited_subtrees(
            node.get("children", []), inherited=prohibited
        )


def _first_xml_particle(node: Mapping[str, Any]) -> str | None:
    """Return the first concrete XML particle below one compiled child."""
    if node.get("kind") == "element":
        return _particle_key(str(node.get("name") or ""))
    if node.get("kind") in {"include", "template", "choice", "datatype_choice"}:
        for child in node.get("children", []):
            particle = _first_xml_particle(child)
            if particle:
                return particle
    return None


def _order_children_by_model(
    node: dict[str, Any], parts: Iterable[Any],
) -> None:
    """Record the normative CDA/XSD particle order for rendering.

    ART-DECOR templates occasionally list particles in documentation order
    rather than the XSD sequence. The compiled list itself remains in source
    order because physical locations and stable target names are based on its
    indices; the renderer consumes this separate ordering annotation.
    """
    order = {
        _particle_key(str(part.name)): index
        for index, part in enumerate(parts)
    }
    fallback = len(order)
    for index, child in enumerate(node.get("children", [])):
        child["render_order"] = order.get(
            _first_xml_particle(child) or "", fallback + index
        )


def _annotate_null_flavor_exceptions(
    targets: Mapping[str, dict[str, Any]], model: Mapping[str, Any],
) -> None:
    """Retain the legal nullFlavor exceptions of bound target value sets.

    Value-set members are not construction defaults. Exception membership is
    nevertheless an executable profile constraint: it tells the renderer
    which nullFlavor may legally complete a required, otherwise empty value.
    """
    value_sets = model.get("value_sets", {})
    if not isinstance(value_sets, Mapping):
        return
    for target in targets.values():
        exception_sets: list[set[str]] = []
        for binding in target.get("value_set_bindings", []):
            if not isinstance(binding, Mapping) or not binding.get("id"):
                continue
            strength = str(binding.get("strength") or "required").casefold()
            if strength not in {"required", "cne"}:
                continue
            oid = str(binding["id"])
            effective = str(binding.get("effective_date") or "")
            exact = value_sets.get(f"{oid}@{effective}") if effective else None
            candidates = (
                [exact]
                if isinstance(exact, Mapping)
                else [
                    value for key, value in value_sets.items()
                    if str(key).startswith(oid + "@")
                    and isinstance(value, Mapping)
                ]
            )
            for candidate in candidates:
                codes = candidate.get("codes", {})
                exceptions = {
                    str(code)
                    for code in candidate.get("exceptions", [])
                    if isinstance(codes, Mapping)
                    and isinstance(codes.get(str(code)), Mapping)
                    and str(codes[str(code)].get("code_system") or "")
                    == NULL_FLAVOR_CODE_SYSTEM
                }
                if exceptions:
                    exception_sets.append(exceptions)
        if exception_sets:
            target["null_flavor_exceptions"] = sorted(
                set.intersection(*exception_sets)
            )


def _required_binding_constraints(
    targets: Mapping[str, dict[str, Any]], model: Mapping[str, Any],
) -> dict[str, dict[str, Any]]:
    """Compile required bindings once and reference them from target leaves."""
    value_sets = model.get("value_sets", {})
    if not isinstance(value_sets, Mapping):
        return {}
    registry: dict[str, dict[str, Any]] = {}
    for target in targets.values():
        keys: list[str] = []
        for binding in target.get("value_set_bindings", []):
            if not isinstance(binding, Mapping) or not binding.get("id"):
                continue
            strength = str(binding.get("strength") or "required").casefold()
            if strength not in {"required", "cne"}:
                continue
            oid = str(binding["id"])
            effective = str(binding.get("effective_date") or "")
            exact_key = f"{oid}@{effective}" if effective else ""
            selected_key = exact_key if exact_key in value_sets else ""
            if not selected_key and not effective:
                candidates = sorted(
                    str(key) for key in value_sets
                    if str(key).startswith(oid + "@")
                )
                selected_key = candidates[-1] if candidates else ""
            identity = selected_key or f"{oid}@{effective}"
            entry = value_sets.get(selected_key, {}) if selected_key else {}
            codes = entry.get("codes", {}) if isinstance(entry, Mapping) else {}
            registry.setdefault(identity, {
                "id": oid,
                "effective_date": effective,
                "resolved_effective_date": (
                    str(entry.get("effective_date") or "")
                    if isinstance(entry, Mapping) else ""
                ),
                "resolved": bool(isinstance(codes, Mapping) and codes),
                "members": [list(pair) for pair in sorted(
                    {
                        (str(code), str(info.get("code_system") or ""))
                        for code, info in codes.items()
                        if isinstance(info, Mapping)
                    }
                )],
            })
            keys.append(identity)
        if keys:
            target["required_binding_constraints"] = list(dict.fromkeys(keys))
    return registry


def _expand_cda_model_structure(
    nodes: list[dict[str, Any]], definitions: dict[str, Any],
    stack: tuple[str, ...] = (),
    parent_definition: Any | None = None,
    ancestor_closed: bool = False,
) -> None:
    """Overlay ART-DECOR constraints on CDA structural class definitions."""
    for node in nodes:
        if node.get("kind") != "element":
            nested_closed = ancestor_closed or bool(node.get("is_closed"))
            _expand_cda_model_structure(
                list(node.get("children", [])), definitions, stack,
                parent_definition, nested_closed,
            )
            continue
        is_closed = ancestor_closed or bool(node.get("is_closed"))
        node["is_closed"] = is_closed
        definition = element_definition(
            definitions,
            str(node.get("name") or ""),
            declared_type=str(node.get("datatype") or ""),
            parent=parent_definition,
        )
        # Materialize the direct CDA/RIM content model of every explicit
        # ART-DECOR node.  A generated structural child remains a navigation
        # container until a template constrains it; recursively unfolding the
        # complete CDA grammar would produce the entire cyclic RIM graph.
        # Datatype children are expanded recursively in the following pass.
        if node.get("model_derived"):
            definition = None
        if definition is not None and definition.category != "structural":
            definition = None
        current_path = str(
            node.get("origin", {}).get("path") or node.get("name") or ""
        )
        if definition is not None and definition.name not in stack:
            existing_children: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for item in _transparent_element_children(
                list(node.get("children", []))
            ):
                existing_children[
                    _particle_key(str(item.get("name") or ""))
                ].append(item)
            if node.get("reviewed_extension"):
                allowed = {_particle_key(part.name) for part in definition.parts}
                node["extension_contained_roots_valid"] = all(
                    key in allowed for key in existing_children
                )
            for part in definition.parts:
                part_path = current_path + "/" + part.name
                key = _particle_key(part.name)
                source = _model_source(node, part_path, part.name, "cda-rim")
                if key in existing_children:
                    for child in existing_children[key]:
                        if child.get("reviewed_extension"):
                            child["extension_slot_valid"] = True
                            child["extension_slot_maximum"] = part.maximum
                        if not child.get("datatype"):
                            child["datatype"] = part.datatype
                        if str(child.get("conformance") or "").upper() != "NP":
                            child["min"] = max(
                                int(child.get("min") or 0), part.minimum
                            )
                            current_max = child.get("max")
                            if (
                                not child.get("reviewed_extension")
                                and part.maximum is not None
                                and (
                                    current_max is None
                                    or current_max == "*"
                                    or int(current_max) > part.maximum
                                )
                            ):
                                child["max"] = part.maximum
                        child.setdefault("provenance", []).append({
                            **source, "source": "template + cda-rim",
                        })
                elif not is_closed and not node.get("reviewed_extension"):
                    # The reviewed ``contains`` edge selects the wrapper's
                    # concrete CDA root.  Do not turn the other core choice
                    # branches into writable alternatives at that occurrence.
                    child = _datatype_child(
                        node, part.name, part.datatype, part.minimum, part.maximum,
                        part_path,
                    )
                    child["datatype_derived"] = False
                    child["model_derived"] = True
                    child["origin"] = source
                    child["sources"] = [source]
                    child["provenance"] = [source]
                    node.setdefault("children", []).append(child)
                    existing_children[key].append(child)
            for choice_index, alternatives in enumerate(
                definition.required_choices
            ):
                selected = [
                    child
                    for name in alternatives
                    for child in existing_children.get(_particle_key(name), [])
                    if not child.get("model_derived")
                    and str(child.get("conformance") or "").upper() != "NP"
                ]
                if len(selected) == 1:
                    # The XSD requires one alternative and the ART-DECOR
                    # template selected exactly one concrete branch.  Preserve
                    # that group-derived requirement without making the other
                    # XSD alternatives appear as template endpoints.
                    selected[0]["min"] = max(
                        1, int(selected[0].get("min") or 0)
                    )
                    selected[0]["cda_required_choice"] = {
                        "definition": definition.name,
                        "index": choice_index,
                        "alternatives": list(alternatives),
                    }
            _order_children_by_model(node, definition.parts)
            existing_attributes = {
                _particle_key("@" + str(item.get("name") or "")): item
                for item in node.get("attributes", [])
            }
            for attribute in definition.attributes:
                key = _particle_key("@" + attribute.name)
                path = current_path + "/@" + attribute.name
                source = _model_source(node, path, "@" + attribute.name, "cda-rim")
                if key in existing_attributes:
                    existing = existing_attributes[key]
                    if not existing.get("datatype"):
                        existing["datatype"] = attribute.datatype
                    if (
                        existing.get("value") is None
                        and (attribute.fixed is not None or attribute.default is not None)
                    ):
                        existing["value"] = (
                            attribute.fixed
                            if attribute.fixed is not None else attribute.default
                        )
                    existing["optional"] = bool(
                        existing.get("optional", True) and attribute.optional
                    )
                    existing.setdefault("provenance", []).append({
                        **source, "source": "template + cda-rim",
                    })
                elif not is_closed:
                    item = _datatype_attribute(
                        node, attribute.name, attribute.datatype,
                        attribute.optional, path,
                    )
                    item["datatype_derived"] = False
                    item["model_derived"] = True
                    item["origin"] = source
                    item["sources"] = [source]
                    item["provenance"] = [source]
                    item["value"] = attribute.fixed or attribute.default
                    node.setdefault("attributes", []).append(item)
        _expand_cda_model_structure(
            list(node.get("children", [])), definitions,
            stack + ((definition.name,) if definition is not None else ()),
            definition or parent_definition, is_closed,
        )


def _validate_reviewed_extension_slots(nodes: Iterable[Mapping[str, Any]]) -> None:
    """Reject reviewed attachments that CDA core cannot place unambiguously."""
    for parent in nodes:
        children = list(_transparent_element_children(
            list(parent.get("children", []))
        ))
        by_name: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for child in children:
            by_name[_particle_key(str(child.get("name") or ""))].append(child)
        for siblings in by_name.values():
            extensions = [item for item in siblings if item.get("reviewed_extension")]
            if extensions and parent.get("is_closed"):
                raise ValueError(
                    "reviewed CDA extension cannot attach below closed element "
                    f"{parent.get('name')}"
                )
            for extension in extensions:
                if any(
                    sibling is not extension
                    and sibling.get("contains") == extension.get("contains")
                    for sibling in siblings
                ):
                    raise ValueError(
                        f"CDA extension {extension.get('contains')} is already "
                        f"explicitly contained below {parent.get('name')}"
                    )
                if not extension.get("extension_slot_valid"):
                    raise ValueError(
                        "reviewed CDA extension does not match a CDA core child "
                        f"of {parent.get('name')}: {extension.get('name')}"
                    )
                maximum = extension.get("extension_slot_maximum")
                declared_maximum = extension.get("max")
                if isinstance(maximum, int) and (
                    declared_maximum == "*"
                    or (
                        isinstance(declared_maximum, int)
                        and declared_maximum > maximum
                    )
                ):
                    raise ValueError(
                        "reviewed CDA extension multiplicity exceeds the CDA "
                        f"core limit for {parent.get('name')}/"
                        f"{extension.get('name')}"
                    )
                if isinstance(maximum, int) and len(siblings) > maximum:
                    raise ValueError(
                        "reviewed CDA extension exceeds the CDA core occurrence "
                        f"limit for {parent.get('name')}/{extension.get('name')}"
                    )
                contained = list(_transparent_element_children(
                    list(extension.get("children", []))
                ))
                if len(contained) != 1:
                    raise ValueError(
                        "reviewed CDA extension target must expose exactly one "
                        f"template root below {extension.get('name')}"
                    )
                if not extension.get("extension_contained_roots_valid"):
                    raise ValueError(
                        "reviewed CDA extension contains a template root that is "
                        f"not legal below {extension.get('name')}"
                    )
        _validate_reviewed_extension_slots(list(parent.get("children", [])))

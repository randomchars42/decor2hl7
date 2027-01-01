"""Compile canonical input and execution contracts from admitted specification decisions."""
from __future__ import annotations

from typing import Any, Mapping

from ..lib.value_representation import ValueRepresentationKind
from .tree import parse_location
from ..lib.domain import admitted_logical_values
from ..lib.handoff import check_input_definition, dataset_index
from ..lib.execution_template import check_template, occurrence_alignments
from ..lib.io import json_digest
from .bindings import compile_assignments, site_requirement_targets, structure_rules, target_default_values, required_unmapped_null_flavor
from .narrative import compile_narratives
from .tree import compile_document


def _pick(value: Mapping[str, Any], names: str) -> dict[str, Any]:
    return {key: value[key] for key in names.split() if key in value}


def _input_dataset(model: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    dataset: dict[str, Any] = {}
    domains: dict[str, Any] = {}
    domain_index: dict[str, str] = {}
    source_nodes = {**model.get("groups", {}), **model.get("fields", {})}
    groups = model.get("groups", {})
    fields = model.get("fields", {})
    # Parents must be present in the owner model; no guessing a hierarchy.
    for path, source in sorted(source_nodes.items(), key=lambda item: item[0].count(".")):
        parent, _, name = path.rpartition(".")
        if (source.get("parent") or "") != parent or (parent and parent not in groups):
            raise ValueError(f"{path}: inconsistent compiled dataset parent")
        cursor = dataset
        for part in parent.split(".") if parent else []:
            cursor = cursor[part]["children"]
        minimum, maximum = source["min"], source["max"]
        row: dict[str, Any] = {"occurs": [minimum, maximum]}
        if source.get("name"):
            row["label"] = source["name"]
        if "required" in source and bool(source["required"]) != bool(minimum):
            row["required_value"] = bool(source["required"])
        if path in groups:
            if path in fields:
                raise ValueError(f"{path}: dataset field/group collision")
            row["children"] = {}
        else:
            row.update(_pick(source, "type precision unit units min_value"))
            accepted = source.get("accepted_values", {})
            formal = source.get("formal_terminology", {})
            coded = source.get("coded_domain", {})
            # Keep admitted logical-only choices distinct from formally coded
            # members. The full owner evidence and rejected choices stay in S1.
            logical_only = sorted(set(admitted_logical_values(source)) - set(accepted))
            if accepted or logical_only or formal.get("status") or coded.get("status"):
                domain = {"accepted": accepted, "logical_only": logical_only,
                          "formal": _pick(formal, "status complete value_sets"),
                          "coded": _pick(coded, "status")}
                key = domain_index.setdefault(json_digest(domain), f"dataset:{len(domains) + 1}")
                domains.setdefault(key, domain)
                row["domain"] = key
        cursor[name] = row
    return dataset, domains


def compile_handoff(
    release: Mapping[str, Any], transaction: Mapping[str, Any], model: Mapping[str, Any],
    cda: Mapping[str, Any], mapping: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Produce canonical, JSON-only input and execution contract objects."""
    requirements = {
        name: channel for channel in ("values", "fallback_if_active")
        for name in sorted(site_requirement_targets(cda, mapping, channels={channel}))
    }
    dataset, domains = _input_dataset(model)
    expressions: dict[str, Any] = {}
    expression_index: dict[str, str] = {}

    def expression(path: str, transform: Mapping[str, Any] | None) -> str:
        row: dict[str, Any] = {"field": path}
        if transform is not None and transform != {"type": "identity"}:
            row["transform"] = transform
        key = expression_index.setdefault(json_digest(row), f"e{len(expressions) + 1}")
        expressions.setdefault(key, row)
        return key

    assignments, structures, expected_alignments = compile_assignments(model, cda, mapping, expression)
    # Anchor rules precede compound structures and declare occurrence alignment.
    anchors = []
    for loop_rule in structure_rules(mapping):
        if loop_rule.get("type") != "for_each":
            continue
        placement = cda["targets"][loop_rule["target_repeat"]]["locations"]
        if len(placement) != 1 or parse_location(placement[0]) is None:
            raise ValueError("unresolved for_each location")
        anchors.append({"id": loop_rule["id"], "type": "for_each", "group": loop_rule["source_group"], "location": placement[0]})

    targets = cda["targets"]
    structure_targets = {row["slot"] for row in structures} | {
        name for row in structures for branch in row.get("branches", []) for name in branch["constants"]
    }
    explicit = {row["slot"] for row in assignments} | structure_targets
    # Interval assignments can populate physical low/high slots.
    for name in tuple(explicit):
        representation = targets[name].get("value_representation") or {}
        interval = representation.get("range_targets")
        if isinstance(interval, Mapping) and set(interval) == {"low", "high"}:
            explicit.update(str(value) for value in interval.values())
    narratives = compile_narratives(model, cda, mapping, explicit, expression)
    defaults = target_default_values(cda, mapping)
    physical, retained = compile_document(cda, explicit | set(requirements), narratives, defaults,
                                          anchors={row["location"] for row in anchors})

    site_values: dict[str, Any] = {}
    slots: dict[str, Any] = {}
    site_keys = set("datatype logical_types value_representation fixed permits_null_flavor required_binding_constraints null_flavor_exceptions properties".split())
    terminology_keys = set()
    for name, metadata in targets.items():
        if name not in retained:
            continue
        row = _pick(metadata, "path datatype logical_types renderable writable value_representation fixed permits_null_flavor required_binding_constraints null_flavor_exceptions properties system_value narrative_link")
        terminology_keys.update(row.get("required_binding_constraints", []))
        if name in requirements:
            site_values[name] = {
                "channel": requirements[name],
                **{key: row.pop(key) for key in tuple(row) if key in site_keys},
            }
            if not row.get("writable") or len(metadata.get("locations", [])) != 1:
                raise ValueError(f"{name}: site value must have one writable placement")
            row["site"] = name
        slots[name] = row
    target_domains = {
        name: _pick(domain, "resolved members")
        for name, domain in cda.get("terminology_constraints", {}).items() if name in terminology_keys
    }
    shared = {key for definition in site_values.values() for key in definition.get("required_binding_constraints", [])}
    for key in sorted(shared):
        domains[key] = target_domains.pop(key)

    identifier_targets = {row["slot"] for row in assignments if row["mode"] != "presence"} | structure_targets
    identifier_roots = sorted(
        name for name in identifier_targets
        if (targets[name].get("value_representation") or {}).get("kind") == ValueRepresentationKind.IDENTIFIER.value
        and not (targets[name].get("fixed") or {}).get("root")
    )
    definition = {
        "specification": {"release": _pick(release, "key date"), "transaction": _pick(transaction, "key id effective_date"),
                          "dataset_id": model.get("meta", {}).get("dataset_id")},
        "dataset": dataset, "domains": domains, "site_values": site_values, "identifier_roots": identifier_roots,
    }
    check_input_definition(definition)
    _, repeats = dataset_index(definition)
    for name, field in model.get("fields", {}).items():
        if tuple(field.get("repeat_chain", [])) != repeats[name]:
            raise ValueError(f"{name}: compiled repeat chain differs from dataset hierarchy")

    template = {
        **physical, "slots": slots, "domains": target_domains,
        "expressions": expressions, "assignments": assignments, "structures": anchors + structures,
        "null_flavor": required_unmapped_null_flavor(mapping), "defaults": defaults,
        "narratives": narratives,
    }
    # Enforce the exact inter-stage JSON contract, including occurrence alignment.
    import json
    definition, template = json.loads(json.dumps([definition, template], allow_nan=False))
    check_template(definition, template)
    if occurrence_alignments(definition, template) != expected_alignments:
        raise ValueError("compiled alignment cannot be derived from the canonical handoff")
    return definition, template

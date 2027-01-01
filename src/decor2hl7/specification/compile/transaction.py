"""Compile the selected transaction and apply reviewed model extensions."""

from __future__ import annotations
from ..dataset_contract import DatasetModel, dataset_model
import hashlib
import json
from pathlib import Path
from typing import Any, Iterable, Mapping
import xml.etree.ElementTree as ET
from ..retrieval.xml import child_text, local, parse_file
from ...lib.io import write_json
from .dataset_terminology import TYPE_NAMES, _associate_logical_options_with_formal_members, _expand_value_sets, _formal_domain_status, _formal_value_set_refs, _formal_values, _logical_values, _merge_value_set_entry, _parse_code_systems, _parse_value_sets, _value_set_key
from .dataset_structure import _apply_owner_dataset_composition_rules, _apply_source_selections, _parse_nodes, _repeat_chain_for, _source_selections


MODEL_EXTENSION_TYPES = frozenset(TYPE_NAMES.values())


MODEL_EXTENSION_KEYS = frozenset({
    "name", "description", "comment", "parent", "type", "min", "max",
    "value_set", "reason",
})


def _model_extension_repeat_chain(
    parent: str, groups: Mapping[str, Mapping[str, Any]],
) -> list[str]:
    """Return the inherited dataset occurrence identity for an added field."""
    chain: list[str] = []
    current = parent
    visited: set[str] = set()
    while current:
        if current in visited:
            raise ValueError(
                f"model_extensions: cyclic parent chain at {current!r}"
            )
        visited.add(current)
        group = groups.get(current)
        if group is None:
            raise ValueError(
                f"model_extensions: parent group {current!r} does not exist"
            )
        if group.get("repeating"):
            chain.append(current)
        current = str(group.get("parent") or "")
    chain.reverse()
    return chain


def _apply_model_extensions(
    extensions: Mapping[str, Any] | None,
    groups: Mapping[str, Mapping[str, Any]],
    fields: dict[str, dict[str, Any]],
    value_sets: Mapping[str, Mapping[str, Any]],
    order: list[str],
) -> dict[str, Any] | None:
    """Compile reviewed local dataset supplements into ordinary model fields.

    ART-DECOR remains the source of the base dataset.  This narrowly validated
    workspace contract adds fields that the selected CDA expects but the
    published dataset does not define.  Added fields carry explicit provenance
    and otherwise use the same runtime shape as owner-published fields.
    """
    if extensions is None:
        return None
    if not isinstance(extensions, Mapping):
        raise ValueError("model_extensions must be an object")
    allowed_top = {"version", "status", "collision_policy", "reason", "fields"}
    extra_top = set(extensions) - allowed_top
    if extra_top:
        raise ValueError(
            "model_extensions has unknown keys: "
            + ", ".join(sorted(map(str, extra_top)))
        )
    if extensions.get("version") != 1:
        raise ValueError("model_extensions.version must be 1")
    if extensions.get("status") != "reviewed":
        raise ValueError("model_extensions.status must be 'reviewed'")
    if extensions.get("collision_policy") != "error":
        raise ValueError("model_extensions.collision_policy must be 'error'")
    configured = extensions.get("fields")
    if not isinstance(configured, Mapping) or not configured:
        raise ValueError("model_extensions.fields must be a non-empty object")

    for raw_path, raw_spec in configured.items():
        path = str(raw_path or "")
        if not path or not isinstance(raw_spec, Mapping):
            raise ValueError(
                "model_extensions.fields entries require a path and object value"
            )
        if path in groups or path in fields:
            raise ValueError(
                f"model_extensions: {path!r} collides with the compiled dataset"
            )
        extra = set(raw_spec) - MODEL_EXTENSION_KEYS
        if extra:
            raise ValueError(
                f"model_extensions.fields[{path!r}] has unknown keys: "
                + ", ".join(sorted(map(str, extra)))
            )
        name = str(raw_spec.get("name") or "").strip()
        reason = str(raw_spec.get("reason") or "").strip()
        parent = str(raw_spec.get("parent") or "").strip()
        field_type = str(raw_spec.get("type") or "").strip()
        if not name:
            raise ValueError(
                f"model_extensions.fields[{path!r}] requires a name"
            )
        if not reason:
            raise ValueError(
                f"model_extensions.fields[{path!r}] requires a review reason"
            )
        if field_type not in MODEL_EXTENSION_TYPES:
            raise ValueError(
                f"model_extensions.fields[{path!r}] has unsupported type "
                f"{field_type!r}"
            )
        if path.rpartition(".")[0] != parent:
            raise ValueError(
                f"model_extensions.fields[{path!r}] parent must be its "
                "immediate path prefix"
            )
        repeat_chain = _model_extension_repeat_chain(parent, groups)
        minimum = raw_spec.get("min", 0)
        maximum = raw_spec.get("max", 1)
        if minimum not in {0, 1} or maximum != 1 or minimum > maximum:
            raise ValueError(
                f"model_extensions.fields[{path!r}] must have cardinality "
                "0..1 or 1..1 within its parent occurrence"
            )

        value_set = raw_spec.get("value_set")
        value_set_refs: list[dict[str, str]] = []
        value_set_ids: list[str] = []
        formal_values: dict[str, dict[str, Any]] = {}
        formal_status = {
            "status": "unbound", "bound": False, "complete": False,
            "missing_value_sets": [], "unresolved_includes": [],
        }
        if value_set is not None:
            if field_type != "code" or not isinstance(value_set, Mapping):
                raise ValueError(
                    f"model_extensions.fields[{path!r}].value_set requires "
                    "a coded field and an object"
                )
            oid = str(value_set.get("id") or "").strip()
            effective = str(value_set.get("effective_date") or "").strip()
            if set(value_set) != {"id", "effective_date"} or not oid or not effective:
                raise ValueError(
                    f"model_extensions.fields[{path!r}].value_set requires "
                    "exact id and effective_date keys"
                )
            key = _value_set_key(oid, effective)
            revision = value_sets.get(key)
            if revision is None:
                raise ValueError(
                    f"model_extensions.fields[{path!r}] references unavailable "
                    f"ValueSet revision {key}"
                )
            if revision.get("unresolved_includes") or not revision.get("codes"):
                raise ValueError(
                    f"model_extensions.fields[{path!r}] requires a complete "
                    f"ValueSet revision {key}"
                )
            value_set_ids = [oid]
            value_set_refs = [{"id": oid, "effective_date": effective}]
            synthetic_node = {
                "value_sets": value_set_ids,
                "value_set_refs": value_set_refs,
                "terminology_associations": [],
            }
            formal_values = _formal_values(synthetic_node, value_sets)
            formal_status = _formal_domain_status(synthetic_node, value_sets)

        extension_provenance = {
            "source": "decor2hl7.json",
            "status": "reviewed",
            "reason": reason,
        }
        field: dict[str, Any] = {
            "name": name,
            "description": raw_spec.get("description"),
            "comment": raw_spec.get("comment"),
            "implementation": None,
            "short_name": path.rsplit(".", 1)[-1],
            "concept": f"model-extension:{path}",
            "parent": parent,
            "min": minimum,
            "max": maximum,
            "required": minimum >= 1,

            "repeat_chain": repeat_chain,
            "formal_origin": {},
            "relationships": [],
            "type": field_type,
            "value_sets": value_set_ids,
            "value_set_refs": value_set_refs,
            "codes": [],
            "terminology_associations": [],
            "logical_domain": {
                "options": {}, "source": "model-extension",
            },
            "formal_terminology": {
                "value_sets": _formal_value_set_refs(
                    {
                        "value_sets": value_set_ids,
                        "value_set_refs": value_set_refs,
                    },
                    value_sets,
                ),
                "members": formal_values,
                "source": "model-extension-binding",
                **formal_status,
            },
            "model_extension": extension_provenance,
        }
        if formal_values:
            field["accepted_values"] = formal_values
        fields[path] = field
        order.append(path)

    canonical = json.dumps(
        extensions, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return {
        "source": "decor2hl7.json",
        "version": 1,
        "status": "reviewed",
        "collision_policy": "error",
        "field_count": len(configured),
        "sha256": hashlib.sha256(canonical).hexdigest(),
        **(
            {"reason": str(extensions["reason"])}
            if extensions.get("reason") else {}
        ),
    }


def compile_model(
    transaction: Path,
    resource_paths: Iterable[Path] = (),
    terminology_paths: Iterable[Path] = (),
    transaction_source: Path | None = None,
    model_extensions: Mapping[str, Any] | None = None,
) -> DatasetModel:
    if not transaction.exists():
        raise FileNotFoundError(f"missing {transaction}")
    root, repairs = parse_file(transaction)
    nodes = _parse_nodes(root)
    selected_concepts: dict[str, dict[str, Any]] = {}
    source_repairs: list[str] = []
    unresolved_selections: list[str] = []
    if transaction_source is not None:
        source_root, source_repairs = parse_file(transaction_source)
        source_id = source_root.get("id") or ""
        source_effective = source_root.get("effectiveDate") or ""
        analysis_id = root.get("transactionId") or root.get("id") or ""
        analysis_effective = (
            root.get("transactionEffectiveDate") or root.get("effectiveDate") or ""
        )
        if source_id and analysis_id and source_id != analysis_id:
            raise ValueError(
                f"transaction source id {source_id} does not match analysis id {analysis_id}"
            )
        if source_effective and analysis_effective and source_effective != analysis_effective:
            raise ValueError(
                "transaction source effectiveDate "
                f"{source_effective} does not match analysis {analysis_effective}"
            )
        selected_concepts = _source_selections(source_root)
        unresolved_selections = _apply_source_selections(nodes, selected_concepts)
        if unresolved_selections:
            raise ValueError(
                "transaction analysis does not resolve selected concept(s): "
                + ", ".join(unresolved_selections[:10])
            )
    value_sets = _parse_value_sets(root)
    code_systems = _parse_code_systems(root)

    extras: list[tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]] = []
    for resource_path in sorted(set(resource_paths)):
        try:
            extra_root, _ = parse_file(resource_path)
        except ET.ParseError:
            continue
        extra_nodes = _parse_nodes(extra_root)
        extra_sets = _parse_value_sets(extra_root)
        code_systems.update(_parse_code_systems(extra_root))
        extras.append((extra_nodes, extra_sets))
        for set_key, entry in extra_sets.items():
            current = value_sets.get(set_key)
            if current is None:
                value_sets[set_key] = entry
                continue
            # A transaction often contains only a valueSet reference/stub.
            # Standalone fetched definitions must enrich that stub rather than
            # being discarded by setdefault(). Different revisions have
            # different keys and are never merged here.
            value_sets[set_key] = _merge_value_set_entry(current, entry)

    frozen_expansions: dict[str, dict[str, Any]] = {}
    for terminology_path in sorted(set(terminology_paths)):
        try:
            terminology_root, _ = parse_file(terminology_path)
        except (ET.ParseError, OSError):
            continue
        parsed_sets = _parse_value_sets(terminology_root)
        if local(terminology_root.tag) == "valueSetExpansionSet":
            # Complete frozen membership replaces the intensional definition
            # for this exact revision, including its unresolved includes.
            frozen_expansions.update(parsed_sets)
            continue
        for key, entry in parsed_sets.items():
            # Transaction/downloaded terminology remains authoritative. The
            # pinned project may enrich an exact stub/composition of the same
            # revision, but never merges across effective dates.
            current = value_sets.get(key)
            value_sets[key] = entry if current is None else _merge_value_set_entry(current, entry)
        for key, entry in _parse_code_systems(terminology_root).items():
            code_systems.setdefault(key, entry)

    value_sets.update(frozen_expansions)
    _expand_value_sets(value_sets, code_systems)

    extra_node_sets = [extra_nodes for extra_nodes, _ in extras]
    dataset_composition = _apply_owner_dataset_composition_rules(
        nodes, extra_node_sets
    )

    groups: dict[str, dict[str, Any]] = {}
    fields: dict[str, dict[str, Any]] = {}
    for model_path, node in nodes.items():
        common = {
            "name": node.get("name"),
            "description": node.get("description"),
            "comment": node.get("comment"),
            "implementation": node.get("implementation"),
            "short_name": node.get("short_name"),
            "concept": node.get("concept"),
            "parent": node.get("parent"),
            "min": node.get("min"),
            "max": node.get("max"),
            "required": bool(node.get("required")),

            "repeat_chain": _repeat_chain_for(model_path, nodes),
            "formal_origin": {
                key: dict(value) if isinstance(value, Mapping) else value
                for key, value in {
                    "inherit": node.get("inherit"),
                    "contains": node.get("contains"),
                    "terminal_original": node.get("original_concept"),
                }.items()
                if value
            },
            "relationships": [
                dict(relationship)
                for relationship in node.get("relationships", [])
            ],
        }
        if node.get("kind") == "group":
            contains = node.get("contains")
            groups[model_path] = {
                **common,
                "repeating": bool(node.get("repeating")),
                "contains": (
                    contains.get("ref")
                    if isinstance(contains, Mapping) else None
                ),
                **(
                    {
                        "contains_resolved_to": node["contains_resolved_to"],
                        "contains_resolution": node["contains_resolution"],
                    }
                    if node.get("contains_resolved_to") else {}
                ),
            }
            continue
        field = {
            **common,
            "type": node.get("type") or "text",
            "value_sets": node.get("value_sets", []),
            "value_set_refs": node.get("value_set_refs", []),
            "codes": node.get("codes", []),
            "terminology_associations": node.get("terminology_associations", []),
        }
        if node.get("coded_domain"):
            field["coded_domain"] = node["coded_domain"]
        for name in (
            "unit", "units", "precision", "min_value", "max_value",
            "min_length", "max_length",
        ):
            if name in node:
                field[name] = node[name]
        formal_values = _formal_values(node, value_sets)
        formal_status = _formal_domain_status(node, value_sets)
        logical_values = _logical_values(node)
        option_association_diagnostics = (
            _associate_logical_options_with_formal_members(
                node, logical_values, formal_values, formal_status,
            )
        )
        field["logical_domain"] = {
            "options": logical_values,
            "source": "dataset-analysis",
            **(
                {"terminology_association_diagnostics": option_association_diagnostics}
                if option_association_diagnostics else {}
            ),
        }
        field["formal_terminology"] = {
            "value_sets": _formal_value_set_refs(node, value_sets),
            "members": formal_values,
            "source": "transaction-binding",
            "status": formal_status["status"],
            "bound": formal_status["bound"],
            "complete": formal_status["complete"],
            "missing_value_sets": formal_status["missing_value_sets"],
            "unresolved_includes": formal_status["unresolved_includes"],
        }
        # Runtime/configuration defaults use the formal transaction binding
        # whenever it is available. Dataset logical options remain reviewable
        # evidence and are not silently promoted to formal codes.
        accepted_values = formal_values if formal_status["bound"] else logical_values
        if accepted_values:
            field["accepted_values"] = accepted_values
        fields[model_path] = field

    order = list(nodes)
    extension_meta = _apply_model_extensions(
        model_extensions, groups, fields, value_sets, order,
    )

    meta = {
        "dataset_id": root.get("id"),
        "transaction_id": root.get("transactionId"),
        "transaction_effective_date": root.get("transactionEffectiveDate"),
        "version_label": root.get("transactionVersionLabel") or root.get("versionLabel"),
        "template_id": root.get("templateId"),
        "template_effective_date": root.get("templateEffectiveDate"),
        "name": child_text(root, "name"),
        "namespace_repairs": repairs,
        "source_namespace_repairs": source_repairs,
        "selected_concepts": len(selected_concepts) if transaction_source else None,
        "contained_concepts": max(0, len(nodes) - len(selected_concepts)) if transaction_source else None,
        "dataset_rule_pipeline": [
            {
                "rule": "transaction-concept-selection",
                "effect": "usage-cardinality-and-direct-associations",
                "selected_concepts": len(selected_concepts),
            },
            {
                "rule": "inherit-or-contains-terminal-original",
                "effect": "semantic-properties",
                "resolved_concepts": dataset_composition[
                    "terminal_original_concepts"
                ],
            },
            {
                "rule": "contains-current-stored-descendants",
                "effect": "structure-dereference",
                "added_concepts": dataset_composition["contains_descendants"],
                "rounds": dataset_composition["contains_rounds"],
            },
            {
                "rule": "object-relationships",
                "effect": "hint-only-provenance",
                "executable": False,
            },
            {
                "rule": "formal-terminology-binding",
                "effect": "accepted-values-and-domain-status",
            },
        ],
        **({"model_extensions": extension_meta} if extension_meta else {}),
    }
    return dataset_model({
        "version": 2,
        "meta": meta,
        "order": order,
        "groups": groups,
        "fields": fields,
        "value_sets": value_sets,
    })


def write_transaction_model(
    source: Path,
    analysis: Path,
    resources: Iterable[Path],
    terminology: Iterable[Path],
    model_dir: Path,
    model_extensions: Mapping[str, Any] | None = None,
) -> DatasetModel:
    """Write ``model.json`` from the authoritative source/analysis pair."""
    model = compile_model(
        analysis, resources, terminology,
        transaction_source=source, model_extensions=model_extensions,
    )
    write_json(model_dir / "model.json", model)
    return model

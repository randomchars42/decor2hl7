"""Persist the prepared ElementTree execution plans as ordinary JSON.

The separate constraints file owns field and placeholder definitions; the
plan includes only executable tree particles and references to those definitions.
Only static preparation is serialized, never a record or XML instance.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

from ..bindings import BindingPlan, FieldBinding, FieldRule, StructureBinding, StructureSource
from ..contracts import cda_model
from ..i18n import message as _msg
from .narrative import NarrativeLink, NarrativePlan, NarrativeSection, NarrativeSource
from .render import PreparedNode, TreePlan
from .tree import Location, document_index, parse_location


@dataclass(frozen=True)
class PreparedTemplate:
    bindings: BindingPlan
    tree: TreePlan
    narratives: NarrativePlan


def _source_row(source: StructureSource) -> dict[str, Any]:
    return {"path": source.path, "transform": source.transform}


def _location_key(location: Location) -> str:
    return ".".join(str(index) for index in location)


def template_json(template: PreparedTemplate) -> dict[str, Any]:
    """Encode the existing plans, preserving all execution-significant order."""
    binding, tree, narrative = template.bindings, template.tree, template.narratives
    target_names = {id(target): name for name, target in binding.targets.items()}

    def target_ref(target: Mapping[str, Any] | None) -> str | None:
        return target_names[id(target)] if target else None

    return {
        "bindings": {
            "fields": [
                {"path": field.path, "rules": [
                    {**vars(rule), "target": target_ref(rule.target)} for rule in field.rules
                ]}
                for field in binding.fields
            ],
            "structures": [
                {**vars(rule), "sources": [_source_row(source) for source in rule.sources],
                 "branch_constants": list(rule.branch_constants)}
                for rule in binding.structures
            ],
            "target_defaults": binding.target_defaults,
            "required_null_flavor": binding.required_null_flavor,
        },
        "tree": {
            "document": tree.cda["document"],
            "nodes": {
                _location_key(location): {
                    **{key: item for key, item in vars(node).items() if key != "subtree_targets"},
                    "ordered_children": [index for index, _ in node.ordered_children],
                    "representation_target": target_ref(node.representation_target),
                    "represented_attributes": sorted(node.represented_attributes),
                }
                for location, node in tree.nodes.items()
            },
            "repeat_sources": {
                _location_key(location): sources
                for location, sources in tree.repeat_sources.items()
            },
            "namespaces": tree.namespaces,
            "system_targets": tree.system_targets,
            "physical_roles": [
                (location, role, target_ref(target))
                for location, role, target in tree.physical_roles
            ],
            "companions": tree.companions,
            "replacement_following_names": (
                sorted(tree.replacement_following_names)
                if tree.replacement_following_names is not None else None
            ),
        },
        "narratives": {
            "sections": [vars(section) for section in narrative.sections],
            "activation_targets": narrative.activation_targets,
            "sources": [
                {key: value for key, value in {
                    **vars(source), "used_indices": sorted(source.used_indices),
                }.items() if key != "field"}
                for source in narrative.sources
            ],
            "coalesces": {
                name: (policy, [_source_row(source) for source in sources])
                for name, (policy, sources) in narrative.coalesces.items()
            },
            "links": [
                {**vars(link), "owner_targets": sorted(link.owner_targets)}
                for link in narrative.links
            ],
        },
    }


def read_template(
    value: Mapping[str, Any], model: Mapping[str, Any], placeholders: Mapping[str, Any],
) -> PreparedTemplate:
    """Restore the prepared execution plans without compiling."""
    fields = model.get("fields", {})
    targets = placeholders.get("targets", {})

    def structure_source(row: Mapping[str, Any]) -> StructureSource:
        return StructureSource(row["path"], fields.get(row["path"], {}), row["transform"])

    def location_key(key: str) -> Location:
        location = tuple(int(index) for index in key.split("."))
        if location not in document:
            raise ValueError(_msg("ui.template_location_unknown", key=key))
        return location

    def target_ref(name: str | None) -> Mapping[str, Any] | None:
        return targets[name] if name is not None else None

    try:
        cda = cda_model({**placeholders, "document": value["tree"]["document"]})
        document, parents = document_index(cda)
        # Index only the remaining assignable names, bottom-up, including attributes.
        subtree_targets: dict[Location, set[str]] = {}
        for location, particle in reversed(tuple(document.items())):
            names = subtree_targets.setdefault(location, set())
            names.update(particle.get("targets", []))
            if location in parents:
                subtree_targets.setdefault(parents[location], set()).update(names)
        binding = value["bindings"]
        binding_plan = BindingPlan(
            tuple(
                FieldBinding(row["path"], fields[row["path"]], tuple(
                    FieldRule(**{**rule, "target": target_ref(rule["target"]) or {}})
                    for rule in row["rules"]
                ))
                for row in binding["fields"]
            ),
            tuple(
                StructureBinding(**{
                    **row, "sources": tuple(structure_source(source) for source in row["sources"]),
                    "branch_constants": tuple(row["branch_constants"]),
                })
                for row in binding["structures"]
            ),
            targets, binding["target_defaults"], binding["required_null_flavor"],
        )

        tree = value["tree"]
        nodes: dict[Location, PreparedNode] = {}
        for key, row in tree["nodes"].items():
            location = location_key(key)
            nodes[location] = PreparedNode(**{
                **row,
                "ordered_children": tuple(
                    (index, document[location + (index,)]) for index in row["ordered_children"]
                ),
                "subtree_targets": frozenset(subtree_targets[location]),
                "attribute_qnames": tuple(row["attribute_qnames"]),
                "fixed_attributes": tuple(tuple(item) for item in row["fixed_attributes"]),
                "representation_target": target_ref(row["representation_target"]),
                "represented_attributes": frozenset(row["represented_attributes"]),
            })
        if set(nodes) != {location for location in document if location[-1] < 100000}:
            raise ValueError(_msg("ui.template_metadata_invalid"))
        for location, node in nodes.items():
            if sorted(index for index, _ in node.ordered_children) != list(range(
                len(document[location].get("children", []))
            )):
                raise ValueError(_msg("ui.template_metadata_invalid"))
        tree_plan = TreePlan(
            cda, nodes,
            {name: tuple(
                parsed for raw in target.get("locations", [])
                if (parsed := parse_location(raw)) is not None
            ) for name, target in targets.items()},
            {location_key(key): tuple(tuple(item) for item in sources)
             for key, sources in tree["repeat_sources"].items()},
            tuple(tuple(item) for item in tree["namespaces"]),
            tuple(tuple(item) for item in tree["system_targets"]),
            tuple((tuple(location), role, target_ref(target) or {})
                  for location, role, target in tree["physical_roles"]),
            tuple((tuple(names), tuple(tuple(rule) for rule in rules))
                  for names, rules in tree["companions"]),
            frozenset(tree["replacement_following_names"])
            if tree["replacement_following_names"] is not None else None,
        )

        narrative = value["narratives"]
        narrative_plan = NarrativePlan(
            tuple(NarrativeSection(**row) for row in narrative["sections"]),
            {name: tuple(item) for name, item in narrative["activation_targets"].items()},
            tuple(NarrativeSource(**{
                **row, "field": fields[row["source"]],
                "section_indices": tuple(row["section_indices"]) if row["section_indices"] is not None else None,
                "used_indices": frozenset(row["used_indices"]),
                "local_repeat_chain": tuple(row["local_repeat_chain"]),
            }) for row in narrative["sources"]),
            {name: (policy, tuple(structure_source(source) for source in sources))
             for name, (policy, sources) in narrative["coalesces"].items()},
            tuple(NarrativeLink(**{**row, "owner_targets": frozenset(row["owner_targets"])})
                  for row in narrative["links"]),
        )
        return PreparedTemplate(binding_plan, tree_plan, narrative_plan)
    except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
        raise ValueError(_msg("ui.template_invalid", error=error)) from error

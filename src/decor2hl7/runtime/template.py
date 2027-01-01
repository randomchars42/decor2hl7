"""Restore prepared execution plans from the portable template."""

from __future__ import annotations

from typing import Any, Mapping
from ..cda.plans import (
    BindingPlan,
    FieldBinding,
    FieldRule,
    StructureBinding,
    StructureSource,
    NarrativeLink,
    NarrativePlan,
    NarrativeSection,
    NarrativeSource,
    PreparedNode,
    TreePlan,
    PreparedTemplate,
)
from ..cda.contracts import cda_model
from ..i18n import message as _msg
from ..lib.tree import Location, document_index, parse_location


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

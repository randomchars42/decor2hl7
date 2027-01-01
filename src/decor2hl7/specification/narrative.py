"""Validate and prepare the reviewed CDA section-narrative rules."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping
from .bindings import for_each_target_positions, physical_target_name, structure_rules, structure_sources
from ..lib.template import StructureSource, NarrativeSection, NarrativeSource, NarrativeLink, NarrativePlan
from .contracts import mapping_rules


def narrative_blocks(mapping: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return normalized reviewed narrative blocks in configuration order."""
    result: list[dict[str, Any]] = []
    configured = mapping.get("narratives", {})
    if not isinstance(configured, Mapping):
        return result
    for target, specification in configured.items():
        if not isinstance(specification, Mapping):
            continue
        blocks = specification.get("blocks", [])
        if not isinstance(blocks, list):
            continue
        for block in blocks:
            if isinstance(block, Mapping):
                result.append({"section_target": str(target), **dict(block)})
    return result


def narrative_source_rules(
    mapping: Mapping[str, Any],
) -> dict[str, list[dict[str, Any]]]:
    """Index reviewed narrative blocks by dataset source path."""
    result: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for block in narrative_blocks(mapping):
        source = str(block.get("source") or "")
        if source:
            result[source].append(block)
    return dict(result)


def validate_narratives(
    model: Mapping[str, Any], cda: Mapping[str, Any], mapping: Mapping[str, Any]
) -> list[str]:
    """Validate the intentionally small reviewed narrative-only contract."""
    configured = mapping.get("narratives", {})
    if not isinstance(configured, Mapping):
        return ["cda-mapping: narratives must be an object"]

    fields = model.get("fields", {})
    mapped_fields = mapping.get("fields", {})
    reviews = mapping.get("field_reviews", {})
    targets = cda.get("targets", {})
    errors: list[str] = []
    seen_sources: dict[str, str] = {}
    for raw_target, specification in configured.items():
        section_target = str(raw_target)
        prefix = f"cda-mapping: narratives[{section_target!r}]"
        if not isinstance(specification, Mapping):
            errors.append(f"{prefix} must be an object")
            continue
        unknown = set(specification) - {"blocks"}
        if unknown:
            errors.append(f"{prefix} has unknown keys {sorted(unknown)!r}")
        target = targets.get(section_target)
        if not isinstance(target, Mapping):
            errors.append(f"{prefix} references unknown CDA target")
        else:
            if (
                not target.get("writable")
                or target.get("prohibited")
                or len(target.get("locations", [])) != 1
            ):
                errors.append(
                    f"{prefix} must reference one writable, unambiguous CDA target"
                )
            if target.get("content_role") != "section_narrative":
                errors.append(f"{prefix} target is not a compiled section narrative")
            representation = target.get("value_representation", {})
            if not isinstance(representation, Mapping) or (
                representation.get("kind") != "element_text"
                or "text" not in target.get("logical_types", [])
            ):
                errors.append(f"{prefix} target is not a writable text value")
            if target.get("repeat_ancestors"):
                errors.append(
                    f"{prefix} cannot target a repeated section in narrative rule version 1"
                )

        blocks = specification.get("blocks")
        if not isinstance(blocks, list) or not blocks:
            errors.append(f"{prefix}.blocks must be a non-empty list")
            continue
        for index, block in enumerate(blocks):
            block_prefix = f"{prefix}.blocks[{index}]"
            if not isinstance(block, Mapping):
                errors.append(f"{block_prefix} must be an object")
                continue
            allowed = {
                "type", "source", "source_repeat", "label", "reason",
                "decision", "reviewed_at",
            }
            unknown = set(block) - allowed
            if unknown:
                errors.append(
                    f"{block_prefix} has unknown keys {sorted(unknown)!r}"
                )
            kind = str(block.get("type") or "")
            if kind not in {"fact", "for_each"}:
                errors.append(f"{block_prefix}.type must be fact or for_each")
            source = str(block.get("source") or "")
            field = fields.get(source) if isinstance(fields, Mapping) else None
            if not isinstance(field, Mapping):
                errors.append(f"{block_prefix}.source references unknown model field {source!r}")
                continue
            previous = seen_sources.get(source)
            if previous is not None:
                errors.append(
                    f"{block_prefix}.source duplicates the narrative rule at {previous}"
                )
            else:
                seen_sources[source] = block_prefix
            if isinstance(mapped_fields, Mapping) and mapped_fields.get(source) is not None:
                errors.append(
                    f"{block_prefix}.source must remain null in fields; narrative rules "
                    "do not replace structured mappings"
                )
            if isinstance(reviews, Mapping) and source in reviews:
                errors.append(
                    f"{block_prefix}.source conflicts with field_reviews[{source!r}]"
                )
            for key in ("label", "reason"):
                if not isinstance(block.get(key), str) or not str(block.get(key)).strip():
                    errors.append(f"{block_prefix}.{key} must be non-empty text")
            for key in ("decision", "reviewed_at"):
                if key in block and (
                    not isinstance(block.get(key), str) or not str(block.get(key)).strip()
                ):
                    errors.append(f"{block_prefix}.{key} must be non-empty text")

            repeat_chain = [str(item) for item in field.get("repeat_chain", [])]
            source_repeat = str(block.get("source_repeat") or "")
            if kind == "fact":
                if repeat_chain:
                    errors.append(f"{block_prefix}.source is repeated; use for_each")
                if source_repeat:
                    errors.append(f"{block_prefix}.source_repeat is only valid for for_each")
            elif kind == "for_each":
                if not source_repeat:
                    errors.append(f"{block_prefix}.source_repeat is required")
                elif repeat_chain != [source_repeat]:
                    errors.append(
                        f"{block_prefix}.source must have repeat_chain [{source_repeat!r}]"
                    )
    return errors


def _local_name(name: Any) -> str:
    return str(name or "").split(":", 1)[-1].split("[", 1)[0]


def _section_index(cda: Mapping[str, Any]) -> tuple[list[dict[str, Any]], dict[str, int]]:
    sections: list[dict[str, Any]] = []
    target_sections: dict[str, int] = {}

    def walk(nodes: list[Mapping[str, Any]], section_id: int | None = None) -> None:
        for node in nodes:
            current = section_id
            if node.get("kind") == "element" and _local_name(node.get("name")) == "section":
                current = len(sections)
                sections.append({
                    "title_target": "", "narrative_target": "",
                    "label": "Section",
                })
            if current is not None:
                names = [str(name) for name in node.get("targets", [])]
                for attribute in node.get("attributes", []):
                    names.extend(str(name) for name in attribute.get("targets", []))
                for name in names:
                    target_sections[name] = current
                    target = cda.get("targets", {}).get(name, {})
                    role = target.get("content_role") if isinstance(target, Mapping) else None
                    if role == "section_title":
                        sections[current]["title_target"] = name
                    elif role == "section_narrative":
                        sections[current]["narrative_target"] = name
                    if _local_name(node.get("name")) == "section" and isinstance(target, Mapping):
                        sections[current]["label"] = str(
                            target.get("template_display_name")
                            or target.get("template_name") or "Section"
                        )
            walk(list(node.get("children", [])), current)

    walk(list(cda.get("document", [])))
    return sections, target_sections


def _compile_links(targets: Mapping[str, Any]) -> tuple[NarrativeLink, ...]:
    # Index the exact physical owner prefixes once, not every target for every
    # record/entry. Retain the source-name order of reference completion.
    links: list[tuple[str, str, str, str, int, int, str]] = []
    owners: dict[str, set[str]] = {}
    for name in sorted(targets):
        target = targets[name]
        relation = target.get("narrative_link")
        if not isinstance(relation, Mapping):
            continue
        reference_name = str(relation.get("reference_target") or "")
        section_name = str(relation.get("section_narrative_target") or "")
        owner = str(relation.get("owner_location") or "")
        if not reference_name or not section_name or not owner:
            continue
        owners.setdefault(owner, set())
        links.append((
            name, reference_name, section_name, owner,
            int(relation.get("occurrence_depth") or 0),
            int(relation.get("section_occurrence_depth") or 0),
            str(target.get("template_display_name") or target.get("template_name") or "Entry"),
        ))
    if owners:
        for name, target in targets.items():
            if target.get("system_value"):
                continue
            for location in target.get("locations", []):
                parts = str(location).split(".")
                for depth in range(1, len(parts) + 1):
                    members = owners.get(".".join(parts[:depth]))
                    if members is not None:
                        members.add(name)
    return tuple(
        NarrativeLink(name, reference, section, depth, section_depth, frozenset(owners[owner]), label)
        for name, reference, section, owner, depth, section_depth, label in links
    )


def compile_narratives(
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    mapping: Mapping[str, Any],
) -> NarrativePlan:
    """Resolve section ownership, source projections and entry links once."""
    sections, target_sections = _section_index(cda)
    targets = cda.get("targets", {})
    fields = model.get("fields", {})
    prepared_sections: list[NarrativeSection] = []
    for section in sections:
        narrative_name = str(section.get("narrative_target") or "")
        title_name = str(section.get("title_target") or "")
        label = str(section.get("label") or "Section")
        title_target = targets.get(title_name, {})
        title = str(
            title_target.get("fixed_text")
            if isinstance(title_target, Mapping) and title_target.get("fixed_text") is not None
            else label
        )
        prepared_sections.append(NarrativeSection(
            narrative_name, title_name, label, title,
            len(targets.get(narrative_name, {}).get("repeat_ancestors", [])),
        ))
    activation_targets = {
        name: (section_id, len(target.get("repeat_ancestors", [])))
        for name, section_id in target_sections.items()
        for target in [targets.get(name, {})]
        if isinstance(target, Mapping) and not target.get("system_value")
    }
    structures = {str(item.get("id") or ""): item for item in structure_rules(mapping)}
    coalesces = {
        name: (
            str(structure.get("policy") or "equal_or_error"),
            tuple(
                StructureSource(str(spec["source"]), fields.get(str(spec["source"]), {}), spec.get("transform"))
                for spec in structure_sources(structure)
            ),
        )
        for name, structure in structures.items()
        if structure.get("type") == "coalesce"
    }
    sources: list[NarrativeSource] = []

    def prepare_source(
        source: str, field: Mapping[str, Any], label: str, section_id: int, target_name: str,
        *, transform: Mapping[str, Any] | None = None, presence: bool = False,
        coalesce: str | None = None, paragraph: bool = False, activate: bool = False,
    ) -> None:
        chain = tuple(str(item) for item in field.get("repeat_chain", []))
        section_depth = prepared_sections[section_id].depth
        positions = for_each_target_positions(field, targets.get(target_name, {}), cda, mapping)
        section_indices: tuple[int | None, ...] | None = None
        used: frozenset[int] = frozenset()
        if positions is not None and len(positions) == len(chain):
            source_by_target = {target_position: index for index, target_position in enumerate(positions)}
            section_indices = tuple(source_by_target.get(index) for index in range(section_depth))
            used = frozenset(index for index in section_indices if index is not None)
            local_chain = tuple(item for index, item in enumerate(chain) if index not in used)
        else:
            local_chain = chain[section_depth:]
        sources.append(NarrativeSource(
            source, field, label, section_id, target_name, len(chain), section_indices,
            used, local_chain, transform, presence, coalesce, paragraph, activate,
        ))

    for source, selection in mapping.get("fields", {}).items():
        if selection is None:
            continue
        field = fields.get(source, {})
        label = str(field.get("name") or str(source).rsplit(".", 1)[-1])
        for rule in mapping_rules(selection):
            target_name = physical_target_name(cda, rule)
            section_id = target_sections.get(target_name)
            if section_id is None:
                continue
            structure_name = str(rule.get("structure") or "")
            prepare_source(
                str(source), field, label, section_id, target_name,
                transform=rule.get("transform"), presence=rule.get("mode") == "presence",
                coalesce=structure_name if structure_name in coalesces else None,
                paragraph=not structure_name and target_name == prepared_sections[section_id].narrative_target,
            )

    # Narrative-only contributions retain configuration order after structured
    # mappings and may activate their own sections.
    for block in narrative_blocks(mapping):
        source = str(block.get("source") or "")
        target_name = str(block.get("section_target") or "")
        section_id = target_sections.get(target_name)
        field = fields.get(source, {})
        if section_id is None or not isinstance(field, Mapping):
            continue
        prepare_source(
            source, field, str(block.get("label") or field.get("name") or source),
            section_id, target_name, activate=True,
        )
    return NarrativePlan(
        tuple(prepared_sections), activation_targets, tuple(sources), coalesces,
        _compile_links(targets),
    )

"""Checked CDA section-narrative rules and runtime presentation.

Structured mappings remain the source of clinical meaning.  This module adds
human-readable presentation for those mappings and implements the separate,
reviewed ``narratives`` bridge for source facts that have no defensible
structured CDA target.
"""
from __future__ import annotations

from ..occurrences import present as _present, pack as _pack_occurrences, value_at as _nested_at

from collections import defaultdict
from dataclasses import dataclass
import hashlib
from typing import Any, Mapping

from ..bindings import (
    for_each_target_positions,
    is_fallback_if_active,
    physical_target_name,
    structure_rules,
    structure_sources,
    StructureSource,
)
from ..data import field_value
from ..transforms import apply_transform, mapping_rules
from ..value_format import (
    preferred_mapping_value,
    range_quantities,
    scalar_quantity,
)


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


def _leaves(value: Any, prefix: tuple[int, ...] = ()) -> list[tuple[tuple[int, ...], Any]]:
    if isinstance(value, list):
        return [
            result
            for index, item in enumerate(value)
            for result in _leaves(item, prefix + (index,))
        ]
    return [(prefix, value)] if _present(value) else []


def _transformed_occurrences(
    value: Any, transform: Mapping[str, Any] | None, *, presence: bool = False,
) -> set[tuple[int, ...]]:
    if presence:
        return {
            occurrence for occurrence, item in _leaves(value)
            if bool(item)
        }
    transformed = apply_transform(value, transform)
    return {occurrence for occurrence, _item in _leaves(transformed)}


def _value_at(value: Any, occurrence: tuple[int, ...]) -> Any:
    current = value
    for index in occurrence:
        if not isinstance(current, list) or index >= len(current):
            return None
        current = current[index]
    return current


def _wording(value: Any, language: str) -> str:
    if isinstance(value, bool):
        if language.lower().startswith("de"):
            return "Ja" if value else "Nein"
        return "Yes" if value else "No"
    if isinstance(value, Mapping):
        bounds = range_quantities(value)
        if bounds is not None:
            low_bound, high_bound = bounds
            if (
                low_bound is not None
                and high_bound is not None
                and low_bound[1] == high_bound[1]
            ):
                unit = low_bound[1]
                return (
                    f"{low_bound[0]}–{high_bound[0]}"
                    + (f" {unit}" if unit else "")
                )
            low = value.get("low")
            high = value.get("high")
            low_text = _wording(low, language) if low is not None else ""
            high_text = _wording(high, language) if high is not None else ""
            if low_text and high_text:
                return f"{low_text}–{high_text}"
            return low_text or high_text
        scalar = scalar_quantity(value)
        if scalar is not None:
            unit = scalar[1].strip()
            return str(scalar[0]) + (f" {unit}" if unit else "")
        preferred = preferred_mapping_value(
            value, ("displayName", "display_name", "raw", "canonical", "code")
        )
        if preferred is not None:
            return str(preferred)
        return ""
    return "" if value in (None, "") else str(value)


def _language(site: Mapping[str, Any]) -> str:
    cda_config = site.get("cda", {})
    values = cda_config.get("values", {}) if isinstance(cda_config, Mapping) else {}
    if isinstance(values, Mapping):
        for name, value in values.items():
            if "language" in str(name).lower() and isinstance(value, str) and value:
                return value
    return "en"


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


@dataclass(frozen=True)
class NarrativeSection:
    narrative_target: str
    title_target: str
    label: str
    title: str
    depth: int


@dataclass(frozen=True)
class NarrativeSource:
    source: str
    field: Mapping[str, Any]
    label: str
    section_id: int
    target_name: str
    source_depth: int
    section_indices: tuple[int | None, ...] | None
    used_indices: frozenset[int]
    local_repeat_chain: tuple[str, ...]
    transform: Mapping[str, Any] | None = None
    presence: bool = False
    coalesce: str | None = None
    paragraph: bool = False
    activate: bool = False


@dataclass(frozen=True)
class NarrativeLink:
    source_name: str
    reference_name: str
    section_name: str
    occurrence_depth: int
    section_depth: int
    owner_targets: frozenset[str]
    label: str


@dataclass(frozen=True)
class NarrativePlan:
    """Static narrative presentation rules over read-only configuration."""

    sections: tuple[NarrativeSection, ...]
    activation_targets: Mapping[str, tuple[int, int]]
    sources: tuple[NarrativeSource, ...]
    coalesces: Mapping[str, tuple[str, tuple[StructureSource, ...]]]
    links: tuple[NarrativeLink, ...]
    language: str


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
    site: Mapping[str, Any],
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
        _compile_links(targets), _language(site),
    )


def _coalesce_winners(
    record: Mapping[str, Any], policy: str, sources: tuple[StructureSource, ...],
) -> dict[str, set[tuple[int, ...]]]:
    values: list[dict[tuple[int, ...], Any]] = []
    for source in sources:
        raw = field_value(record, source.path, source.field)
        transformed = apply_transform(raw, source.transform)
        values.append(dict(_leaves(transformed)))
    result: dict[str, set[tuple[int, ...]]] = {source.path: set() for source in sources}
    occurrences = sorted({occurrence for by_occurrence in values for occurrence in by_occurrence})
    for occurrence in occurrences:
        candidates = [
            (index, by_occurrence[occurrence])
            for index, by_occurrence in enumerate(values)
            if occurrence in by_occurrence
        ]
        if not candidates:
            continue
        if policy == "earliest":
            winner = min(candidates, key=lambda item: item[1])[0]
        elif policy == "latest":
            winner = max(candidates, key=lambda item: item[1])[0]
        else:
            winner = candidates[0][0]
        result[sources[winner].path].add(occurrence)
    return result


def execute_narratives(
    record: Mapping[str, Any],
    plan: NarrativePlan,
    assignments: Mapping[str, Any],
    explicit_names: set[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build occurrence-shaped titles and narratives from the prepared rules."""
    states: dict[tuple[int, tuple[int, ...]], dict[str, Any]] = {}

    def state(section_id: int, section_occurrence: tuple[int, ...]) -> dict[str, Any]:
        return states.setdefault((section_id, section_occurrence), {
            "__section_narrative__": True,
            "paragraphs": [],
            "facts": [],
            "repeated_facts": [],
            "entry_links": [],
        })

    # Only genuine mapped values activate optional sections. Site completion
    # wrappers are deliberately ignored here.
    for name in explicit_names:
        value = assignments.get(name)
        activation = plan.activation_targets.get(name)
        if activation is None or is_fallback_if_active(value):
            continue
        section_id, target_depth = activation
        section_depth = plan.sections[section_id].depth
        for occurrence, _item in _leaves(value):
            aligned = occurrence + (0,) * max(0, target_depth - len(occurrence))
            state(section_id, aligned[:section_depth])

    coalesce = {
        name: _coalesce_winners(record, policy, sources)
        for name, (policy, sources) in plan.coalesces.items()
    }
    added: set[tuple[int, tuple[int, ...], str, tuple[int, ...]]] = set()

    def add_source(
        rule: NarrativeSource, value: Any, occurrences: set[tuple[int, ...]],
    ) -> None:
        source, label, section_id = rule.source, rule.label, rule.section_id
        section_depth = plan.sections[section_id].depth
        for occurrence in sorted(occurrences):
            if len(occurrence) < rule.source_depth:
                occurrence = occurrence + (0,) * (rule.source_depth - len(occurrence))
            if rule.section_indices is not None:
                section_occurrence = tuple(
                    occurrence[index] if index is not None else 0
                    for index in rule.section_indices
                )
                local_occurrence = tuple(
                    item for index, item in enumerate(occurrence) if index not in rule.used_indices
                )
            else:
                section_occurrence = occurrence[:section_depth]
                local_occurrence = occurrence[section_depth:]
            key = (section_id, section_occurrence, source, local_occurrence)
            if key in added:
                continue
            if not rule.activate and (section_id, section_occurrence) not in states:
                continue
            text = _wording(_value_at(value, occurrence), plan.language)
            if not text:
                continue
            added.add(key)
            current = state(section_id, section_occurrence)
            if rule.paragraph and not local_occurrence:
                current["paragraphs"].append({"source": source, "text": text})
            elif local_occurrence:
                current["repeated_facts"].append({
                    "source": source, "occurrence": list(local_occurrence),
                    "repeat_chain": list(rule.local_repeat_chain),
                    "label": label, "value": text,
                })
            else:
                current["facts"].append({
                    "source": source, "label": label, "value": text,
                })

    raw_values: dict[str, Any] = {}
    for rule in plan.sources:
        if not rule.activate and rule.target_name not in explicit_names:
            continue
        if rule.source not in raw_values:
            raw_values[rule.source] = field_value(record, rule.source, rule.field)
        raw = raw_values[rule.source]
        if not _present(raw):
            continue
        if rule.activate:
            occurrences = {occurrence for occurrence, _item in _leaves(raw)}
        else:
            occurrences = _transformed_occurrences(raw, rule.transform, presence=rule.presence)
            if rule.coalesce is not None:
                occurrences &= coalesce[rule.coalesce].get(rule.source, set())
        if occurrences:
            add_source(rule, raw, occurrences)

    narrative_values: dict[str, Any] = {}
    title_values: dict[str, Any] = {}
    for section_id, section in enumerate(plan.sections):
        narrative_name = section.narrative_target
        if not narrative_name:
            continue
        depth = section.depth
        by_occurrence = {
            occurrence: value for (owner, occurrence), value in states.items()
            if owner == section_id
        }
        if not by_occurrence:
            continue
        label = section.label
        for value in by_occurrence.values():
            if not value["paragraphs"] and not value["facts"] and not value["repeated_facts"]:
                value["paragraphs"].append({"text": label})
        narrative_values[narrative_name] = _pack_occurrences(by_occurrence, depth)
        if section.title_target:
            title_values[section.title_target] = _pack_occurrences(
                {occurrence: section.title for occurrence in by_occurrence}, depth
            )
    return title_values, narrative_values


def build_section_narratives(
    record: Mapping[str, Any],
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    mapping: Mapping[str, Any],
    assignments: Mapping[str, Any],
    explicit_names: set[str],
    site: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Prepare and execute the same narrative rules for a single record."""
    return execute_narratives(
        record, compile_narratives(model, cda, mapping, site), assignments, explicit_names,
    )


def _narrative_scalars(value: Any) -> list[str]:
    if isinstance(value, list):
        return [item for nested in value for item in _narrative_scalars(nested)]
    if isinstance(value, Mapping):
        if any(str(key).startswith("__") for key in value):
            return []
        for key in ("displayName", "display", "value", "code", "extension", "root"):
            if value.get(key) not in (None, ""):
                return [str(value[key])]
        return [item for nested in value.values() for item in _narrative_scalars(nested)]
    if value is None:
        return []
    if isinstance(value, bool):
        return ["true" if value else "false"]
    return [str(value)]


def _narrative_occurrences(
    value: Any, minimum_depth: int, prefix: tuple[int, ...] = (),
) -> list[tuple[int, ...]]:
    """Return present assignment leaves as renderer occurrence tuples."""
    if isinstance(value, list):
        return [
            occurrence
            for index, item in enumerate(value)
            for occurrence in _narrative_occurrences(
                item, minimum_depth, prefix + (index,)
            )
        ]
    if value is None or (
        isinstance(value, Mapping) and value.get("nullFlavor")
    ):
        return []
    return [prefix + (0,) * max(0, minimum_depth - len(prefix))]


def _merge_section_fragments(
    current: Any,
    fragments: Mapping[tuple[int, ...], list[dict[str, Any]]],
    depth: int,
) -> Any:
    """Merge generated ``content`` nodes into a section-shaped assignment."""
    def merge(prefix: tuple[int, ...], value: Any) -> Any:
        if len(prefix) == depth:
            additions = list(fragments.get(prefix, []))
            if not additions:
                return value
            if isinstance(value, Mapping) and value.get("__section_narrative__"):
                return {
                    **dict(value),
                    "entry_links": list(value.get("entry_links", [])) + additions,
                }
            text = "; ".join(
                dict.fromkeys(item for item in _narrative_scalars(value) if item)
            )
            return {
                "__section_narrative__": True,
                "paragraphs": ([{"text": text}] if text else []),
                "facts": [],
                "repeated_facts": [],
                "entry_links": additions,
            }

        matching = {
            occurrence[len(prefix)]
            for occurrence in fragments
            if occurrence[:len(prefix)] == prefix
        }
        current_items = value if isinstance(value, list) else []
        count = max(
            len(current_items),
            max(matching) + 1 if matching else 0,
        )
        if count == 0:
            return value
        result: list[Any] = []
        for index in range(count):
            if index < len(current_items):
                child = current_items[index]
            elif index == 0 and not isinstance(value, list):
                child = value
            else:
                child = None
            result.append(merge(prefix + (index,), child))
        return result

    return merge((), current)


def complete_linked_narratives(
    plan: NarrativePlan,
    assignments: dict[str, Any],
    explicit_names: set[str],
    record_key: Any,
    document_version: int,
) -> None:
    """Generate occurrence-local entry references and section narrative IDs."""
    section_fragments: dict[
        str, dict[tuple[int, ...], list[dict[str, Any]]]
    ] = {}
    section_depths: dict[str, int] = {}

    for link in plan.links:
        source_name = link.source_name
        reference_name = link.reference_name
        section_name = link.section_name
        occurrence_depth = link.occurrence_depth
        section_depth = link.section_depth
        owner_assignments = [name for name in assignments if name in link.owner_targets]
        occurrences = {
            occurrence[:occurrence_depth]
            for name in owner_assignments
            for occurrence in _narrative_occurrences(
                assignments[name], occurrence_depth
            )
        }
        if not occurrences:
            continue

        reference_values: dict[tuple[int, ...], str] = {}
        grouped = section_fragments.setdefault(section_name, {})
        section_depths[section_name] = section_depth
        fallback_names = sorted(set(owner_assignments) & explicit_names)
        for occurrence in sorted(occurrences):
            direct = _nested_at(assignments.get(source_name), occurrence)
            wording = _narrative_scalars(direct)
            if not wording:
                wording = [
                    item
                    for name in fallback_names
                    for item in _narrative_scalars(
                        _nested_at(assignments.get(name), occurrence)
                    )
                ]
            text = "; ".join(dict.fromkeys(item for item in wording if item))
            if not text:
                text = link.label
            identity = "|".join((
                str(record_key or ""),
                str(document_version),
                source_name,
                ".".join(map(str, occurrence)),
            ))
            fragment_id = "d2h-narrative-" + hashlib.sha256(
                identity.encode("utf-8")
            ).hexdigest()[:20]
            reference_values[occurrence] = "#" + fragment_id
            grouped.setdefault(occurrence[:section_depth], []).append({
                "id": fragment_id,
                "text": text,
                "occurrence": list(occurrence[section_depth:]),
            })
        assignments[reference_name] = _pack_occurrences(
            reference_values, occurrence_depth
        )

    for section_name, fragments in section_fragments.items():
        assignments[section_name] = _merge_section_fragments(
            assignments.get(section_name),
            fragments,
            section_depths[section_name],
        )

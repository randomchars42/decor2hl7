"""Execute prepared section narratives and occurrence-local references."""

from __future__ import annotations

import hashlib
from ..lib.occurrences import present as _present, pack as _pack_occurrences, value_at as _nested_at
from typing import Any, Mapping
from .bindings import is_fallback_if_active
from ..lib.template import StructureSource, NarrativeSource, NarrativePlan
from ..lib.records import field_value
from ..lib.transforms import apply_transform
from ..lib.value_format import preferred_mapping_value, range_quantities, scalar_quantity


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


def narrative_language(site: Mapping[str, Any]) -> str:
    cda_config = site.get("cda", {})
    values = cda_config.get("values", {}) if isinstance(cda_config, Mapping) else {}
    if isinstance(values, Mapping):
        for name, value in values.items():
            if "language" in str(name).lower() and isinstance(value, str) and value:
                return value
    return "en"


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
    language: str,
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
            text = _wording(_value_at(value, occurrence), language)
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

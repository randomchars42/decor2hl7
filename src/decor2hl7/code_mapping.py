"""Dataset-derived input code defaults and shared review-guide formatting."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Mapping

from .domain import accepted_values
from .i18n import message as _msg


def _code_mapping_defaults_for_field(field: Mapping[str, Any]) -> dict[str, str]:
    """Return model-derived raw aliases for one coded field."""
    values = accepted_values(field)
    candidates: dict[str, set[str]] = defaultdict(set)
    canonical_names = {str(value) for value in values}

    def add(alias: Any, canonical: Any) -> None:
        alias_text = str(alias or "").strip()
        canonical_text = str(canonical or "").strip()
        if alias_text and canonical_text in canonical_names:
            candidates[alias_text].add(canonical_text)

    for canonical, raw_info in values.items():
        canonical_text = str(canonical)
        info = raw_info if isinstance(raw_info, Mapping) else {}
        add(canonical_text, canonical_text)

        code = str(info.get("code") or "").strip()
        if code:
            add(code, canonical_text)

        display = str(info.get("display_name") or "").strip()
        if display and display != canonical_text:
            add(display, canonical_text)
        for synonym in info.get("synonyms", []):
            add(synonym, canonical_text)

    logical_domain = field.get("logical_domain", {})
    logical_options = (
        logical_domain.get("options", {})
        if isinstance(logical_domain, Mapping)
        else {}
    )
    if isinstance(logical_options, Mapping):
        for label, raw_option in logical_options.items():
            option = raw_option if isinstance(raw_option, Mapping) else {}
            association = option.get("terminology_association", {})
            if not isinstance(association, Mapping):
                continue
            add(label, association.get("canonical"))
            for synonym in option.get("synonyms", []):
                add(synonym, association.get("canonical"))

    defaults: dict[str, str] = {}
    for alias, destinations in candidates.items():
        if alias in canonical_names:
            defaults[alias] = alias
        elif len(destinations) == 1:
            defaults[alias] = next(iter(destinations))
    return defaults


def code_mapping_defaults(model: Mapping[str, Any]) -> dict[str, Any]:
    """Build the input-independent code mapping scaffold from the model."""
    fields: dict[str, dict[str, str]] = {}
    for path, field in model.get("fields", {}).items():
        values = accepted_values(field)
        has_terminology_codes = any(
            isinstance(info, Mapping) and bool(info.get("code"))
            for info in values.values()
        )
        if field.get("type") not in {"code", "ordinal"} and not has_terminology_codes:
            continue
        if not values:
            continue
        fields[path] = _code_mapping_defaults_for_field(field)
    return {"version": 1, "fields": fields}


def render_code_mapping(
    model: Mapping[str, Any],
    fields: Mapping[str, Mapping[str, str | None]],
    observed_counts: Mapping[str, tuple[int, int]],
) -> str:
    lines = [
        (_msg('markdown.input_value_to_dataset_code_mapping')),
        "",
        _msg('markdown.edit_codes_mapping_json_canonical_dataset_values_are'),
        "",
    ]

    for path, translations in fields.items():
        field = model.get("fields", {}).get(path, {})
        observed_mapped, observed_total = observed_counts.get(path, (0, 0))
        lines.append(f"## {field.get('name') or path}")
        lines.append("")
        lines.append(
            f"`{path}` — {sum((raw == canonical for (raw, canonical) in translations.items()))} {_msg('markdown.canonical_values_accepted_directly')} {observed_mapped}/{observed_total} {_msg('markdown.observed_input_values_mapped')}"
        )
        lines.append("")
        shown = [
            (raw, canonical)
            for raw, canonical in translations.items()
            if canonical is None or raw != canonical
        ]
        if shown:
            lines += [
                (_msg('markdown.input_value_dataset_value')),
                "|---|---|",
            ]
            for raw, destination_value in shown:
                destination = (
                    f"`{destination_value}`"
                    if destination_value
                    else (_msg('markdown.unresolved_outside_executable_dataset_domain'))
                )
                lines.append(f"| `{raw}` | {destination} |")
        else:
            lines.append((_msg('markdown.no_aliases_require_configuration')))
        lines.append("")

    return "\n".join(lines) + "\n"

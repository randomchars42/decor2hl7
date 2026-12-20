"""Propose site-local CSV and input-code mappings from a compiled model."""

from __future__ import annotations

import difflib
from collections import defaultdict
from pathlib import Path
from typing import Any, Mapping

from ..code_mapping import code_mapping_defaults, render_code_mapping
from ..csv_input import open_csv_table
from ..domain import accepted_values
from ..i18n import message as _msg, localized
from ..text import normalize_match_text as _norm
from ..workspace import write_json


def _headers(input_dir: Path | None) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    if input_dir is None or not input_dir.exists():
        return out
    for path in sorted(input_dir.glob("*.csv")):
        with open_csv_table(path) as table:
            out[path.stem] = table.columns
    return out


def _best_column(
    path: str,
    field: Mapping[str, Any],
    headers: Mapping[str, list[str]],
) -> tuple[str | None, float, list[tuple[float, str]]]:
    needles = {_norm(path.rsplit(".", 1)[-1]), _norm(str(field.get("name") or ""))}
    scored: list[tuple[float, str]] = []
    for source, columns in headers.items():
        for column in columns:
            norm = _norm(column)
            if not norm:
                continue
            score = max(
                difflib.SequenceMatcher(None, needle, norm).ratio()
                for needle in needles
                if needle
            )
            if norm in needles:
                score = 1.0
            scored.append((score, f"{source}:{column}"))
    scored.sort(reverse=True)
    if not scored:
        return None, 0.0, []
    best = scored[0]
    second = scored[1][0] if len(scored) > 1 else 0.0
    selected = (
        best[1]
        if best[0] >= 0.78 and (best[0] - second >= 0.05 or best[0] == 1.0)
        else None
    )
    return selected, best[0], scored[:5]


@localized
def csv_mapping_proposal(
    model: Mapping[str, Any],
    input_dir: Path | None,
    join_column: str,
    *,
    output_language: str = "en",
) -> tuple[dict[str, Any], str]:
    headers = _headers(input_dir)
    fields: dict[str, Any] = {}
    detail: dict[str, tuple[float, list[tuple[float, str]]]] = {}
    for path, field in model.get("fields", {}).items():
        selected, score, candidates = _best_column(path, field, headers)
        value: Any = selected
        semantic_text = " ".join(
            str(field.get(key) or "")
            for key in (
                "name",
                "short_name",
                "description",
                "comment",
                "implementation",
            )
        ).casefold()
        boolean_rank = (
            selected is not None
            and str(field.get("type") or "") == "integer"
            and (field.get("min_value") is None or float(field.get("min_value")) >= 1)
            and (
                "führende" in semantic_text
                or "fuehrende" in semantic_text
                or "hauptdiagnose" in semantic_text
            )
            and (
                "sequenz" in semantic_text
                or "rank" in semantic_text
                or "führende" in semantic_text
            )
        )
        if boolean_rank and selected:
            observed = {
                item.casefold()
                for item in _read_column_values(input_dir, selected)
                if item.strip()
            }
            boolean_literals = {
                "0",
                "1",
                "true",
                "false",
                "yes",
                "no",
                "ja",
                "nein",
                "j",
                "n",
            }
            if observed and observed <= boolean_literals:
                source, column = selected.split(":", 1)
                value = {
                    "source": source,
                    "column": column,
                    "parse_as": "boolean",
                    "transform": {
                        "type": "enum",
                        "select": "value",
                        "map": {"true": 1, "false": None},
                    },
                }
        fields[path] = value
        detail[path] = score, candidates
    proposal = {
        "version": 2,
        "model": {
            "dataset_id": model.get("meta", {}).get("dataset_id"),
            "transaction_id": model.get("meta", {}).get("transaction_id"),
            "effective_date": model.get("meta", {}).get(
                "transaction_effective_date"
            ),
        },
        "join": {"column": join_column},
        "fields": fields,
    }
    lines = [
        (_msg('markdown.csv_to_dataset_mapping')),
        "",
        _msg('markdown.edit_csv_mapping_json_each_row_connects_one'),
        "",
        f"{_msg('markdown.mapped_automatically')} **{sum((value is not None for value in fields.values()))}/{len(fields)}**.",
        "",
        (_msg('markdown.dataset_datapoint_csv_source_and_column_parsing_or')),
        "|---|---|---|",
    ]
    for path, field in model.get("fields", {}).items():
        value = fields[path]
        if value:
            display = (
                f"{value.get('source')}:{value.get('column')}"
                if isinstance(value, Mapping)
                else str(value)
            )
            parsing = (
                f"Parse as `{value.get('parse_as')}` and apply "
                f"`{value.get('transform', {}).get('type')}` transform"
                if isinstance(value, Mapping) and value.get("parse_as")
                else "Direct"
            )
            lines.append(
                f"| {field.get('name') or path} (`{path}`) | `{display}` | "
                f"{parsing} |"
            )
        else:
            alternatives = ", ".join(
                f"{name} ({candidate_score:.2f})"
                for candidate_score, name in detail[path][1][:3]
            ) or "none"
            lines.append(
                f"| {field.get('name') or path} (`{path}`) | — | {_msg('markdown.review_candidates')} {alternatives} |"
            )
    lines += [
        "",
        _msg('markdown.candidate_scores_are_suggestions_only_unmapped_rows_remain'),
        "",
    ]
    return proposal, ("\n".join(lines) + "\n")


def _read_column_values(input_dir: Path | None, locator: str) -> set[str]:
    source, column = locator.split(":", 1)
    if input_dir is None:
        return set()
    path = input_dir / f"{source}.csv"
    if not path.exists():
        return set()
    with open_csv_table(path) as table:
        return {
            value.strip()
            for row in table.rows
            for value in [row.get(column, "")]
            if value.strip()
        }


@localized
def codes_mapping_proposal(
    model: Mapping[str, Any],
    csv_mapping: Mapping[str, Any],
    input_dir: Path | None,
    *,
    output_language: str = "en",
) -> tuple[dict[str, Any], str]:
    proposal = code_mapping_defaults(model)
    fields: dict[str, dict[str, str | None]] = {
        path: dict(values) for path, values in proposal["fields"].items()
    }
    observed_counts: dict[str, tuple[int, int]] = {}
    for path, translations in fields.items():
        field = model.get("fields", {}).get(path, {})
        values = accepted_values(field)
        locator = csv_mapping.get("fields", {}).get(path)
        locator_text: str | None
        if (
            isinstance(locator, Mapping)
            and locator.get("source")
            and locator.get("column")
        ):
            locator_text = f"{locator['source']}:{locator['column']}"
        else:
            locator_text = locator if isinstance(locator, str) else None
        raw_values = (
            _read_column_values(input_dir, locator_text) if locator_text else set()
        )

        by_norm: dict[str, str] = {}
        by_code: dict[str, str] = {}
        for canonical, raw_info in values.items():
            canonical_text = str(canonical)
            info = raw_info if isinstance(raw_info, Mapping) else {}
            by_norm.setdefault(_norm(canonical_text), canonical_text)
            display = str(info.get("display_name") or "").strip()
            if display:
                by_norm.setdefault(_norm(display), canonical_text)
            code = str(info.get("code") or "").strip()
            if code:
                by_code.setdefault(code, canonical_text)

        for raw in sorted(raw_values):
            translations.setdefault(raw, by_code.get(raw) or by_norm.get(_norm(raw)))

        observed_counts[path] = (
            sum(translations.get(raw) is not None for raw in raw_values),
            len(raw_values),
        )

    return {"version": 1, "fields": fields}, render_code_mapping(model, fields, observed_counts)


@localized
def write_input_mappings(
    output_dir: Path,
    input_dir: Path,
    model: Mapping[str, Any],
    *,
    join_column: str = "patient_id",
    output_language: str = "en",
) -> dict[str, Any]:
    """Inspect one CSV snapshot and write only input-side mapping proposals."""
    csv_proposal, csv_report = csv_mapping_proposal(
        model, input_dir, join_column, output_language=output_language
    )
    code_proposal, code_report = codes_mapping_proposal(
        model, csv_proposal, input_dir, output_language=output_language
    )
    write_json(output_dir / "csv-mapping.proposed.json", csv_proposal)
    write_json(output_dir / "codes-mapping.proposed.json", code_proposal)
    (output_dir / "csv-mapping.md").write_text(csv_report, encoding="utf-8")
    (output_dir / "codes-mapping.md").write_text(code_report, encoding="utf-8")
    return {"csv": csv_proposal, "codes": code_proposal}

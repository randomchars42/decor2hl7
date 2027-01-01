"""CSV ingestion and target-neutral normalization."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping, Literal, overload
from ..lib.paths import load_settings, settings_path
from ..i18n import message as _msg
from ..lib.csv import read_csv_table
from ..lib.contracts import NormalizedRecord, normalized_record
from ..lib.mapping import mapping_locator
from ..lib.input_values import is_null
from .normalize import normalize_input_value
from ..lib.records import _complete_missing_required_values, _ensure_occurrence

_MISSING = object()

def _source_spec(
    name: str, input_dir: Path, site: Mapping[str, Any]
) -> tuple[Path, str, str | None, Mapping[str, Any] | None, dict[str, str]]:
    raw = site.get("input", {}).get("sources", {}).get(name)
    if isinstance(raw, str):
        return input_dir / raw, "1:1", None, None, {}
    if isinstance(raw, Mapping):
        primary = raw.get("primary") if isinstance(raw.get("primary"), Mapping) else None
        occurrence = raw.get("occurrence_keys", {})
        occurrence_keys = (
            {str(key): str(value) for key, value in occurrence.items()}
            if isinstance(occurrence, Mapping) else {}
        )
        return (
            input_dir / str(raw.get("file") or f"{name}.csv"),
            str(raw.get("cardinality") or "1:1"),
            raw.get("join_column"),
            primary,
            occurrence_keys,
        )
    return input_dir / f"{name}.csv", "1:1", None, None, {}


def _order_rows(rows: list[dict[str, str]], primary: Mapping[str, Any] | None) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    if not primary or not primary.get("column"):
        return rows, []
    column = str(primary["column"])
    true_values = {str(value).casefold() for value in primary.get("true_values", ["1", "true", "yes", "ja", "j"])}
    marked = [index for index, row in enumerate(rows) if str(row.get(column) or "").strip().casefold() in true_values]
    if not marked:
        if primary.get("required"):
            return rows, [{
                "severity": "error", "path": column,
                "message": "no primary row is marked",
            }]
        return rows, []
    if len(marked) > 1:
        return rows, [{
            "severity": "error", "path": column,
            "message": f"multiple primary rows ({len(marked)})",
        }]
    first = marked[0]
    ordered = [dict(rows[first])] + [dict(row) for index, row in enumerate(rows) if index != first]
    return ordered, []




def ingest(
    input_dir: Path,
    model: Mapping[str, Any],
    csv_mapping: Mapping[str, Any],
    codes_mapping: Mapping[str, Any],
    site: Mapping[str, Any],
) -> list[NormalizedRecord]:
    """Read configured CSV sources into normalized records.

    Repeating dataset groups are represented as occurrence rows instead of
    independent field lists.  This preserves positional identity when one
    value in an occurrence is absent.
    """
    groups = model.get("groups", {})

    locators = [
        locator for value in csv_mapping.get("fields", {}).values()
        if (locator := mapping_locator(value)) is not None
    ]
    source_name_set = {str(locator["source"]) for locator in locators}
    configured_case_source = site.get("input", {}).get("case_source")
    if configured_case_source:
        source_name_set.add(str(configured_case_source))
    source_names = sorted(source_name_set)
    default_join = str(csv_mapping.get("join", {}).get("column") or site.get("input", {}).get("join_column") or "patient_id")
    source_rows: dict[str, dict[str, Any]] = {}
    mapped_columns: dict[str, set[str]] = {}
    for value in csv_mapping.get("fields", {}).values():
        locator = mapping_locator(value)
        if locator is not None:
            mapped_columns.setdefault(str(locator["source"]), set()).add(str(locator["column"]))
    for name in source_names:
        path, cardinality, source_join, primary, occurrence_keys = _source_spec(name, input_dir, site)
        if cardinality not in {"1:1", "1:n"}:
            raise ValueError(f"source {name!r} has invalid cardinality {cardinality!r}")
        if not path.exists():
            raise FileNotFoundError(f"mapped source {name!r} not found: {path}")
        input_format = site.get("input", {})
        table = read_csv_table(
            path, encoding=str(input_format.get("encoding") or "utf-8-sig"),
            delimiter=str(input_format["delimiter"]) if input_format.get("delimiter") else None,
        )
        rows, headers = table.rows, table.columns
        join = str(source_join or default_join)
        required_columns = set(mapped_columns.get(name, set())) | {join}
        if primary and primary.get("column"):
            required_columns.add(str(primary["column"]))
        required_columns.update(occurrence_keys.values())
        missing_columns = sorted(required_columns - set(headers))
        if missing_columns:
            raise ValueError(f"source {name!r} ({path.name}) is missing required CSV column(s): " + ", ".join(missing_columns))
        grouped: dict[str, list[dict[str, str]]] = {}
        empty_key_rows: list[int] = []
        for row_number, row in enumerate(rows, 2):
            key = str(row.get(join) or "").strip()
            if not key:
                empty_key_rows.append(row_number)
                continue
            copy = dict(row)
            copy["__decor2hl7_row__"] = str(row_number)
            grouped.setdefault(key, []).append(copy)
        if empty_key_rows:
            shown = ", ".join(str(value) for value in empty_key_rows[:10])
            more = " ..." if len(empty_key_rows) > 10 else ""
            raise ValueError(f"source {name!r} has empty join key {join!r} on row(s) {shown}{more}")
        if cardinality == "1:1":
            duplicates = sorted((key, len(group)) for key, group in grouped.items() if len(group) > 1)
            if duplicates:
                sample = ", ".join(f"{key} ({count} rows)" for key, count in duplicates[:10])
                raise ValueError(f"source {name!r} is configured 1:1 but has duplicate key(s): {sample}")
        source_problems: dict[str, list[dict[str, str]]] = {}
        if cardinality == "1:n" and primary:
            for key, group in list(grouped.items()):
                ordered, row_problems = _order_rows(group, primary)
                grouped[key] = ordered
                if row_problems:
                    source_problems[key] = row_problems
        source_rows[name] = {"cardinality": cardinality, "rows": grouped, "problems": source_problems, "occurrence_keys": occurrence_keys}
    if not source_names:
        return []
    configured_case = site.get("input", {}).get("case_source")
    if configured_case:
        case_source = str(configured_case)
        if case_source not in source_rows:
            raise ValueError(f"configured case source {case_source!r} is not available")
    else:
        one_to_one = [name for name in source_names if source_rows[name]["cardinality"] == "1:1"]
        if len(one_to_one) == 1:
            case_source = one_to_one[0]
        elif len(source_names) == 1:
            case_source = source_names[0]
        else: raise ValueError("multiple CSV sources are mapped; configure site.input.case_source to define the record universe")
    if source_rows[case_source]["cardinality"] != "1:1":
        raise ValueError(f"case source {case_source!r} must have cardinality 1:1")
    keys = list(source_rows[case_source]["rows"])
    case_keys = set(keys)
    for name, source_data in source_rows.items():
        if name == case_source:
            continue
        orphans = sorted(set(source_data["rows"]) - case_keys)
        if orphans:
            raise ValueError(f"source {name!r} contains key(s) absent from case source {case_source!r}: " + ", ".join(orphans[:10]))

    # Repeating groups may span multiple files only when every participating
    # 1:n source supplies explicit occurrence keys for the full repeat chain.
    repeat_sources: dict[str, set[str]] = {}
    for field_path, field in model.get("fields", {}).items():
        chain = list(field.get("repeat_chain") or ([] if not field.get("repeat") else [field.get("repeat")]))
        locator = mapping_locator(csv_mapping.get("fields", {}).get(field_path))
        if not chain or locator is None:
            continue
        source = str(locator["source"])
        if source_rows.get(source, {}).get("cardinality") != "1:n":
            continue
        for repeat in chain:
            repeat_sources.setdefault(str(repeat), set()).add(source)
        keys_cfg = source_rows[source].get("occurrence_keys", {})
        if len(chain) > 1:
            missing = [str(repeat) for repeat in chain if str(repeat) not in keys_cfg]
            if missing:
                raise ValueError(
                    f"source {source!r} maps nested repetitions for {field_path!r} but lacks "
                    "occurrence_keys for: " + ", ".join(missing)
                )

    for repeat, sources in repeat_sources.items():
        if len(sources) <= 1:
            continue
        for source in sources:
            if repeat not in source_rows[source].get("occurrence_keys", {}):
                raise ValueError(
                    f"repeating group {repeat!r} spans multiple sources; source {source!r} "
                    "must configure an occurrence key"
                )

    records: list[NormalizedRecord] = []
    for key in keys:
        values: dict[str, Any] = {}
        instances: dict[str, list[dict[str, Any]]] = {}
        problems: list[dict[str, str]] = []
        for source_data in source_rows.values():
            problems.extend(source_data.get("problems", {}).get(key, []))
        for field_path, field in model.get("fields", {}).items():
            locator = mapping_locator(csv_mapping.get("fields", {}).get(field_path))
            mapped_source: str | None = None
            mapped_column: str | None = None
            mapped_rows: list[dict[str, str]] = []
            cardinality = "1:1"
            if locator is not None:
                mapped_source = str(locator["source"])
                mapped_column = str(locator["column"])
                source_data = source_rows.get(mapped_source, {})
                mapped_rows = list(source_data.get("rows", {}).get(key, []))
                cardinality = str(source_data.get("cardinality") or "1:1")
            translations = codes_mapping.get("fields", {}).get(field_path, {})
            chain = list(field.get("repeat_chain") or ([] if not field.get("repeat") else [field.get("repeat")]))

            if chain and mapped_source is not None and mapped_column is not None:
                occurrence_rows = (
                    mapped_rows if cardinality == "1:n" else mapped_rows[:1]
                )
                keys_cfg = source_rows.get(mapped_source, {}).get(
                    "occurrence_keys", {}
                )
                for index, row in enumerate(occurrence_rows):
                    row_number = int(row.get("__decor2hl7_row__") or 0)
                    occurrence_ids: list[str] = []
                    for depth, repeat in enumerate(chain):
                        column_name = keys_cfg.get(str(repeat))
                        if column_name:
                            occurrence_key = str(row.get(column_name) or "").strip()
                            if not occurrence_key:
                                raise ValueError(
                                    f"source {mapped_source!r} has empty occurrence key {column_name!r} "
                                    f"for repeat {repeat!r} on row {row_number}"
                                )
                        elif len(chain) == 1 and len(repeat_sources.get(str(repeat), set())) == 1:
                            occurrence_key = f"#{index}"
                        else:
                            raise ValueError(
                                f"source {mapped_source!r} requires occurrence_keys[{repeat!r}] for {field_path!r}"
                            )
                        occurrence_ids.append(occurrence_key)
                    leaf_key = tuple(occurrence_ids)
                    occurrence = _ensure_occurrence(
                        instances,
                        [str(item) for item in chain],
                        occurrence_ids,
                        mapped_source,
                        row_number,
                    )
                    raw = row.get(mapped_column)
                    try:
                        normalized = normalize_input_value(raw, field, translations, site, locator)
                    except (ValueError, TypeError) as error:
                        problems.append({
                            "severity": "error", "path": f"{field_path}[{index}]",
                            "message": str(error),
                        })
                        normalized = None
                    existing = occurrence["values"].get(field_path, _MISSING)
                    if existing is not _MISSING and existing != normalized:
                        raise ValueError(
                            f"source {mapped_source!r} gives conflicting values for occurrence {leaf_key!r} "
                            f"and field {field_path!r}: {existing!r} vs {normalized!r}"
                        )
                    occurrence["values"][field_path] = normalized
                continue

            if len(mapped_rows) > 1:
                _, _, _, primary, _ = _source_spec(str(mapped_source), input_dir, site)
                selected, selection_problems = _order_rows(mapped_rows, primary)
                column = str(primary.get("column") or "") if primary else ""
                true_values = {
                    str(item).casefold() for item in (primary or {}).get("true_values", ["1", "true", "yes", "ja", "j"])
                }
                marked = sum(str(row.get(column) or "").strip().casefold() in true_values for row in mapped_rows) if column else 0
                if selection_problems or marked != 1:
                    problems.append({"severity": "error", "path": field_path, "message": _msg('ui.singleton_primary_required')})
                    continue
                mapped_rows = selected
            raw = (
                mapped_rows[0].get(mapped_column)
                if mapped_rows and mapped_column is not None
                else None
            )
            try:
                normalized = (
                    normalize_input_value(raw, field, translations, site, locator)
                    if mapped_source is not None
                    else None
                )
            except (ValueError, TypeError) as error:
                problems.append({"severity": "error", "path": field_path, "message": str(error)})
                normalized = None
            if normalized is not None:
                values[field_path] = normalized
        _complete_missing_required_values(
            values,
            instances,
            model,
            str(site.get("null_flavor", {}).get("missing_required") or "NI"),
        )

        records.append(normalized_record({"key": key, "values": values, "instances": instances, "problems": problems}))
    return records


@overload
def input_dir(
    root: Path,
    override: str | Path | None = None,
    *,
    required: Literal[True] = True,
) -> Path: ...


@overload
def input_dir(
    root: Path,
    override: str | Path | None = None,
    *,
    required: Literal[False],
) -> Path | None: ...


def input_dir(
    root: Path,
    override: str | Path | None = None,
    *,
    required: bool = True,
) -> Path | None:
    """Resolve the external CSV input root.

    Command-line input wins over the optional deployment default in
    ``decor2hl7.json``.
    The path is external to the decor2hl7 workspace and is never created here.
    """
    explicit = override is not None
    value: str | Path | None = override
    if value is None:
        configured = load_settings(root).get("input", {}) if settings_path(root).is_file() else {}
        if isinstance(configured, Mapping):
            value = configured.get("directory")
    if value in (None, ""):
        if required:
            raise ValueError(
                "no input directory configured; pass `--input PATH` or set "
                "`input.directory` in decor2hl7.json"
            )
        return None
    path = Path(str(value)).expanduser()
    if not path.is_absolute():
        # Explicit CLI paths follow ordinary shell semantics; a stored relative
        # The stored deployment default is anchored at its owning workspace.
        path = path.resolve() if explicit else (root / path).resolve()
    else:
        path = path.resolve()
    if required and not path.is_dir():
        raise ValueError(f"input directory does not exist or is not a directory: {path}")
    return path

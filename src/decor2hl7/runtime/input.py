"""CSV ingestion and target-neutral normalization."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping
from ..i18n import message as _msg
from .csv import read_csv_table
from ..lib.records import NormalizedRecord, normalized_record
from .normalize import is_null, normalize_input_value, _null
from ..lib.records import field_required_in_scope, occurrence_scopes, get_field, relative_path, repeat_chain

def set_field(data: dict[str, Any], path: str, value: Any) -> None:
    if value is None:
        return
    parts = path.split('.')
    for part in parts[:-1]:
        data = data.setdefault(part, {})
    data[parts[-1]] = value


def complete_required_values(record: dict[str, Any], model: Mapping[str, Any], null_flavor: str) -> None:
    """Determine activation before adding required null flavors."""
    by_chain: dict[tuple[str, ...], list[tuple[str, Mapping[str, Any]]]] = {}
    for path, field in model.get('fields', {}).items():
        by_chain.setdefault(repeat_chain(field), []).append((path, field))
    for chain, fields in by_chain.items():
        prefix = chain[-1] if chain else ''
        for scope, _ in occurrence_scopes(record, chain):
            pending = [relative_path(path, prefix) for path, field in fields
                       if get_field(scope, relative_path(path, prefix)) is None
                       and field_required_in_scope(path, field, scope, model)]
            if not isinstance(scope, dict):
                raise ValueError('record occurrence must be an object')
            for path in pending:
                set_field(scope, path, _null(null_flavor))


def ensure_occurrence(data: dict[str, Any], chain: tuple[str, ...], keys: list[str]) -> dict[str, Any]:
    if not chain or len(keys) != len(chain):
        raise ValueError('occurrence keys must match the repeat chain')
    prefix = ''
    for group, key in zip(chain, keys, strict=True):
        relative = relative_path(group, prefix)
        parts = relative.split('.')
        for part in parts[:-1]:
            data = data.setdefault(part, {})
        bucket = data.setdefault(parts[-1], [])
        row = next((item for item in bucket if item['key'] == key), None)
        if row is None:
            row = {'key': key, 'data': {}}
            bucket.append(row)
        data = row['data']
        prefix = group
    return data


_MISSING = object()

def _source_spec(name: str, input_dir: Path, site: Mapping[str, Any]) -> tuple[Path, str, str, Mapping[str, Any] | None, dict[str, str]]:
    cfg = site["input"]
    row = cfg["sources"][name]
    path = row["path"] if cfg["adapter"] == "csv" else snapshot_filename(name)
    return (input_dir / path, row["cardinality"], row.get("record_key", cfg["record_key"]),
            row.get("primary"), row.get("occurrences", {}))


def snapshot_filename(name: str) -> str:
    # SQL source names are checked as simple names by the site contract.
    return f"{name}.csv"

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
    site: Mapping[str, Any],
) -> list[NormalizedRecord]:
    """Read configured CSV sources into normalized records.

    Repeating dataset groups are represented as occurrence rows instead of
    independent field lists.  This preserves positional identity when one
    value in an occurrence is absent.
    """
    groups = model.get("groups", {})

    config = site["input"]
    mappings = config["fields"]
    source_names = sorted(config["sources"])
    configured_case_source = config["case_source"]
    source_rows: dict[str, dict[str, Any]] = {}
    mapped_columns: dict[str, set[str]] = {}
    for locator in mappings.values():
        mapped_columns.setdefault(locator["source"], set()).add(locator["column"])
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
        join = source_join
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
    case_source = configured_case_source
    if case_source not in source_rows:
        raise ValueError(f"configured case source {case_source!r} is not available")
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

    records: list[NormalizedRecord] = []
    for key in keys:
        data: dict[str, Any] = {}
        seen: dict[tuple[str, tuple[str, ...]], Any] = {}
        problems: list[dict[str, str]] = []
        for source_data in source_rows.values():
            problems.extend(source_data.get("problems", {}).get(key, []))
        for field_path, field in model.get("fields", {}).items():
            locator = mappings.get(field_path)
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
            translations = (locator or {}).get("aliases", {})
            chain = repeat_chain(field)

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
                        else:
                            raise ValueError(
                                f"source {mapped_source!r} requires occurrence_keys[{repeat!r}] for {field_path!r}"
                            )
                        occurrence_ids.append(occurrence_key)
                    leaf_key = tuple(occurrence_ids)
                    occurrence = ensure_occurrence(data, chain, occurrence_ids)
                    raw = row.get(mapped_column)
                    try:
                        normalized = normalize_input_value(raw, field, translations, site, locator)
                    except (ValueError, TypeError) as error:
                        problems.append({
                            "severity": "error", "path": f"{field_path}[{index}]",
                            "message": str(error),
                        })
                        normalized = None
                    identity = (field_path, leaf_key)
                    existing = seen.get(identity, _MISSING)
                    if existing is not _MISSING and existing != normalized:
                        raise ValueError(
                            f"source {mapped_source!r} gives conflicting values for occurrence {leaf_key!r} "
                            f"and field {field_path!r}: {existing!r} vs {normalized!r}"
                        )
                    seen[identity] = normalized
                    set_field(occurrence, relative_path(field_path, chain[-1]), normalized)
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
                set_field(data, field_path, normalized)
        record = {"key": key, "data": data, "problems": problems}
        complete_required_values(record, model, str(site.get("null_flavor", {}).get("missing_required") or "NI"))
        records.append(normalized_record(record))
    return records


def input_dir(root: Path, override: str | Path | None, configured: str | None = None) -> Path:
    """Resolve an explicitly selected input directory or local runtime setting."""
    value = override if override is not None else configured
    if not value:
        raise ValueError("no input directory configured; pass --input PATH or set input_directory in connections.json")
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (root / path if override is None else path).resolve()
    if not path.is_dir():
        raise ValueError(f"input directory does not exist or is not a directory: {path}")
    return path

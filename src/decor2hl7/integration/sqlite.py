"""Create a synthetic SQLite input and site bundle from an authored fixture."""
from __future__ import annotations

from contextlib import closing
import datetime as dt
from pathlib import Path
import sqlite3
import tempfile
from typing import Any

from ..i18n import message as _msg
from ..lib.io import load_json, write_json
from ..runtime.csv import read_csv_table


def _quote(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def create_source(fixture: Path, output: Path, *, written_at: str) -> dict[str, Any]:
    """Seed raw strings and explicit joins; no clinical semantics are inferred."""
    timestamp = dt.datetime.fromisoformat(written_at.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError(_msg("cli.sqlite_fixture_timezone_required"))
    stamp = timestamp.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    fixture, output = fixture.resolve(), output.resolve()
    if output.exists():
        raise ValueError(_msg("cli.sqlite_fixture_output_exists", path=output))
    site = load_json(fixture / "config" / "site.json")
    expected = load_json(fixture / "expected.json")
    if not expected.get("scenario") or not isinstance(expected.get("cases"), list):
        raise ValueError(_msg("cli.sqlite_fixture_authored_required"))
    config = site["input"]
    sources = config["sources"]
    case_source, join = config["case_source"], config["record_key"]
    written_column = "_decor2hl7_written_at"
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f".{output.name}-", dir=output.parent) as tmp:
        staging = Path(tmp) / "bundle"
        (staging / "sql").mkdir(parents=True)
        queries: dict[str, str] = {}
        counts: dict[str, int] = {}
        with closing(sqlite3.connect(staging / "source.sqlite")) as connection:
            with connection:
                for name, spec in sources.items():
                    filename = spec["path"]
                    relative = Path(filename)
                    if relative.is_absolute() or ".." in relative.parts:
                        raise ValueError(_msg("cli.sqlite_fixture_relative_file", path=filename))
                    table = read_csv_table(
                        fixture / "input" / relative, encoding=config.get("encoding") or "utf-8-sig",
                        delimiter=config.get("delimiter"),
                    )
                    columns = table.columns
                    rows = [[row[column] for column in columns] for row in table.rows]
                    if written_column in columns:
                        raise ValueError(_msg("cli.sqlite_fixture_reserved_column", column=written_column))
                    if name == case_source:
                        columns.append(written_column)
                        rows = [row + [stamp] for row in rows]
                    declaration = ", ".join(f"{_quote(column)} TEXT" for column in columns)
                    connection.execute(f"CREATE TABLE {_quote(name)} ({declaration})")
                    placeholders = ", ".join("?" for _ in columns)
                    connection.executemany(
                        f"INSERT INTO {_quote(name)} VALUES ({placeholders})", rows,
                    )
                    if name == case_source:
                        query = (
                            f"SELECT * FROM {_quote(name)} "
                            f"WHERE {_quote(written_column)} >= ?\n"
                        )
                    else:
                        source_join = spec.get("record_key", join)
                        query = (
                            f"SELECT s.* FROM {_quote(name)} AS s "
                            f"JOIN {_quote(case_source)} AS c "
                            f"ON s.{_quote(source_join)} = c.{_quote(join)} "
                            f"WHERE c.{_quote(written_column)} >= ?\n"
                        )
                    # Source names can be arbitrary logical identifiers; use
                    # numeric filenames rather than interpreting them as paths.
                    query_file = f"sql/source-{len(queries) + 1}.sql"
                    (staging / query_file).write_text(query, encoding="utf-8-sig")
                    queries[name] = query_file
                    counts[name] = len(rows)
        config["adapter"] = "sqlite"
        config["extraction"] = {"written_at_column": written_column, "window_days": 90,
                                "require_snapshot_advance": False}
        for name, query in queries.items():
            sources[name]["path"] = query
        site["transport"] = {"adapter": "spool"}
        write_json(staging / "site.json", site, bom=True)
        write_json(staging / "connections.json", {
            "source": {"database": "source.sqlite"}, "transport": {"directory": str(output / "spool")},
        }, bom=True)
        evidence = {
            "scenario": expected["scenario"], "cases": expected["cases"],
            "written_at": stamp, "row_counts": counts,
        }
        write_json(staging / "fixture.json", evidence)
        staging.rename(output)
    return evidence

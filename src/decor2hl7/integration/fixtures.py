"""Synthetic CSV fixtures for cross-stage integration rehearsals, not mapping tests."""
from __future__ import annotations

import csv
import hashlib
import shutil
import tempfile
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..lib.domain import accepted_values
from ..lib.io import json_digest
from ..lib.io import write_json
from ..specification.scenario import case_filename_key
from .scenario import prepare_scenario_input
from ..specification.mapping.fixtures import synthetic_value, synthetic_site, _replace_managed_fixture
from ..specification.narrative import narrative_source_rules

def _source_name(chain: tuple[str, ...]) -> str:
    label = case_filename_key(chain[-1].rsplit(".", 1)[-1])
    digest = hashlib.sha1("\0".join(chain).encode("utf-8")).hexdigest()[:7]
    return f"repeat-{label}-{digest}"


def _write_csv(
    path: Path, headers: list[str], rows: Iterable[Mapping[str, str]],
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers)
        writer.writeheader()
        writer.writerows(rows)


def setup_input_fixture(
    test_dir: Path,
    release: Mapping[str, Any],
    transaction: Mapping[str, Any],
    model: Mapping[str, Any],
    cda: Mapping[str, Any],
    cda_mapping: Mapping[str, Any],
    *,
    force: bool = False,
    scenario_dir: Path | None = None,
) -> dict[str, Any]:
    """Create generated or authored CSV/config input for a compiled model."""
    managed = [test_dir / "input", test_dir / "config", test_dir / "expected.json"]
    input_root = test_dir / "input"
    config_root = test_dir / "config"
    out_root = test_dir / "out"
    fields = model.get("fields", {})
    site = synthetic_site(cda, cda_mapping)
    site["input"] = {
        "adapter": "csv", "record_key": "case_id", "case_source": "cases",
        "encoding": "utf-8-sig", "delimiter": ",", "decimal_separator": ".",
        "empty_is_null": True, "null_values": ["NULL", "NA", "N/A"], "sources": {},
    }
    scenario_meta: dict[str, Any] | None = None
    repeat_sources: list[dict[str, Any]] = []
    if scenario_dir is not None:
        # Validate and stage the complete authored source before replacing an
        # existing fixture, so a malformed new scenario cannot destroy the
        # last usable one even when --force was explicit.
        with tempfile.TemporaryDirectory(prefix="decor2hl7-scenario-") as tmp:
            staged_input = Path(tmp) / "input"
            scenario = prepare_scenario_input(
                scenario_dir.resolve(), staged_input,
                release, transaction, model, site,
            )
            csv_fields = scenario.fields
            scenario_meta = scenario.metadata
            repeat_sources = scenario.repeats
            _replace_managed_fixture(test_dir, managed, force=force)
            input_root.mkdir(parents=True, exist_ok=True)
            shutil.copytree(staged_input, input_root, dirs_exist_ok=True)
        expected_cfg = scenario_meta["expected"]
        expected_cases = list(expected_cfg["cases"])
        expected_documents = int(
            expected_cfg.get("documents", len(expected_cases))
        )
    else:
        _replace_managed_fixture(test_dir, managed, force=force)
        input_root.mkdir(parents=True, exist_ok=True)
        by_chain: dict[tuple[str, ...], list[str]] = {}
        for path, field in fields.items():
            chain = tuple(str(item) for item in field.get("repeat_chain", []))
            by_chain.setdefault(chain, []).append(str(path))

        generated_csv_fields: dict[str, str | None] = {}
        scalar_paths = sorted(by_chain.pop((), []))
        case_headers = ["case_id", *scalar_paths]
        case_row = {"case_id": "TEST-1"}
        for path in scalar_paths:
            case_row[path] = synthetic_value(path, fields[path])
            generated_csv_fields[path] = f"cases:{path}"
        _write_csv(input_root / "cases.csv", case_headers, [case_row])
        site["input"]["sources"]["cases"] = {
            "path": "cases.csv", "cardinality": "1:1"
        }

        for chain, paths in sorted(by_chain.items()):
            source = _source_name(chain)
            occurrence_columns = {
                repeat: f"occurrence_{index + 1}"
                for index, repeat in enumerate(chain)
            }
            headers = ["case_id", *occurrence_columns.values(), *sorted(paths)]
            # Two rows prove repetition; up to four rows also exercise small
            # coded domains such as diagnosis certainty V/A/Z/G without
            # exploding large terminology sets into unwieldy fixtures.
            row_count = max(
                [2, *[
                    min(4, len(accepted_values(fields[path])))
                    for path in paths if accepted_values(fields[path])
                ]]
            )
            rows: list[dict[str, str]] = []
            for occurrence in range(row_count):
                row = {"case_id": "TEST-1"}
                for index, column in enumerate(occurrence_columns.values()):
                    row[column] = f"{index + 1}-{occurrence + 1}"
                for path in sorted(paths):
                    row[path] = synthetic_value(path, fields[path], occurrence)
                    generated_csv_fields[path] = f"{source}:{path}"
                rows.append(row)
            _write_csv(input_root / f"{source}.csv", headers, rows)
            site["input"]["sources"][source] = {
                "path": f"{source}.csv",
                "cardinality": "1:n",
                "occurrences": occurrence_columns,
            }
            repeat_sources.append({
                "source": source, "repeat_chain": list(chain), "rows": row_count
            })
        csv_fields = generated_csv_fields
        expected_cases = ["TEST-1"]
        expected_documents = 1

    config_root.mkdir(parents=True, exist_ok=True)
    out_root.mkdir(parents=True, exist_ok=True)
    config = site["input"]
    aliases = scenario_meta["codes"] if scenario_meta is not None else {}
    config["fields"] = {}
    for path, locator in csv_fields.items():
        if locator is None:
            continue
        source, column = locator.split(":", 1)
        config["fields"][path] = {"source": source, "column": column}
        if path in aliases:
            config["fields"][path]["aliases"] = aliases[path]
    write_json(config_root / "site.json", site)

    all_mapped = sorted({
        path for path, selected in cda_mapping.get("fields", {}).items()
        if selected is not None
    } | set(narrative_source_rules(cda_mapping)))
    coverage = (
        scenario_meta["expected"].get("coverage", "all-mapped")
        if scenario_meta is not None else "all-mapped"
    )
    if coverage == "all-mapped":
        mapped = all_mapped
    elif (
        isinstance(coverage, Mapping)
        and isinstance(coverage.get("all_mapped_except"), list)
    ):
        excluded = [str(path) for path in coverage["all_mapped_except"]]
        unknown = sorted(set(excluded) - set(all_mapped))
        if unknown:
            raise ValueError(
                "scenario expected.coverage.all_mapped_except contains "
                "unselected model path(s): " + ", ".join(unknown)
            )
        mapped = sorted(set(all_mapped) - set(excluded))
    elif isinstance(coverage, list) and all(
        isinstance(path, str) and path in all_mapped for path in coverage
    ):
        mapped = sorted(coverage)
    else:
        raise ValueError(
            "scenario expected.coverage must be 'all-mapped', an "
            "all_mapped_except object, or a list of selected model paths"
        )
    generated_fields = sorted(
        path for path, locator in csv_fields.items() if locator is not None
    )
    expected = {
        "version": 1,
        "release": release.get("key"),
        "transaction": {
            "key": transaction.get("key"),
            "id": transaction.get("id"),
            "effective_date": transaction.get("effective_date"),
        },
        "model_sha256": json_digest(model),
        "cda_sha256": json_digest(cda),
        "cda_mapping_sha256": json_digest(cda_mapping),
        "cases": expected_cases,
        "expected_documents": expected_documents,
        "generated_fields": generated_fields,
        "mapped_fields": mapped,
        "unmapped_fields": sorted(set(fields) - set(all_mapped)),
        "repeat_sources": repeat_sources,
        "limitations": (
            list(scenario_meta["expected"].get("limitations", []))
            if scenario_meta is not None else [
                "One generated document cannot cover mutually exclusive template branches.",
                "Unbound coded fields use target-neutral SYNTHETIC wording.",
            ]
        ),
    }
    if scenario_meta is not None:
        expected["scenario"] = {
            key: scenario_meta[key] for key in ("name", "source", "sha256")
        }
        expected["case_fields"] = dict(
            scenario_meta["expected"].get("case_fields", {})
        )
    write_json(test_dir / "expected.json", expected)
    return expected

"""Locate exact scenario data and define safe fixture filenames."""
from __future__ import annotations
import re
from pathlib import Path
from typing import Any, Mapping
from ..lib.io import load_json
from ..lib.records import NormalizedRecord, normalized_record
from ..i18n import message as _msg

def packaged_scenario(release: str, transaction: str, name: str) -> Path:
    """Locate exact installed scenario data, without a nearest-version fallback."""
    for part in (release, transaction, name):
        if part in {".", ".."} or re.fullmatch(r"[A-Za-z0-9_.-]+", part) is None:
            raise ValueError(_msg("cli.integration_scenario_name", name=part))
    path = Path(__file__).parent / "scenarios" / release / transaction / name
    if not (path / "scenario.json").is_file():
        raise ValueError(_msg(
            "cli.integration_scenario_missing", name=name,
            release=release, transaction=transaction,
        ))
    return path


def case_filename_key(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower() or "repeat"
    return text[:56]


def read_authored_scenario(
    directory: Path, release: Mapping[str, Any], transaction: Mapping[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], list[NormalizedRecord], dict[str, Any]]:
    """Read the authored manifest, normalized records and canonical site policy."""
    identity = {"release": {key: release[key] for key in ("key", "date")},
                "transaction": {key: transaction[key] for key in ("key", "id", "effective_date")}}
    scenario = load_json(directory / "scenario.json")
    if (not isinstance(scenario, dict) or scenario.get("version") != 1
        or scenario.get("release") != release["key"] or scenario.get("transaction") != identity["transaction"]):
        raise ValueError("scenario identity mismatch")
    if not {"version", "name", "release", "transaction", "expected"} <= set(scenario) <= {"version", "name", "release", "transaction", "expected", "description", "case_descriptions"}:
        raise ValueError("scenario.json contains unexpected or missing keys")
    source = load_json(directory / "records.json")
    if any(source.get(key) != value for key, value in identity.items()):
        raise ValueError("scenario record identity mismatch")
    if not isinstance(source.get("records"), list) or not source["records"]:
        raise ValueError("scenario requires explicit normalized records")
    records = [normalized_record(record) for record in source["records"]]
    cases = scenario["expected"]["cases"]
    if [record["key"] for record in records] != cases or len(set(cases)) != len(cases):
        raise ValueError("scenario normalized records do not match expected.cases")
    if len({case_filename_key(key) for key in cases}) != len(cases):
        raise ValueError("scenario case identifiers collide when converted to CDA filenames")
    site = load_json(directory / "site.json")
    if not isinstance(site, dict):
        raise ValueError("scenario site.json must contain an object")
    return identity, scenario, records, site

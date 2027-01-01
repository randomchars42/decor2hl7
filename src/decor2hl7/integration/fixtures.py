"""Copy explicitly authored CSV input and canonical site policy for rehearsals."""
from __future__ import annotations

import shutil
import json
from pathlib import Path
from typing import Any, Iterable, Mapping

from ..lib.io import json_digest, sha256_file, write_json, load_json
from ..runtime.input import ingest
from ..specification.scenario import read_authored_scenario


def _replace_managed_fixture(
    test_dir: Path, managed: Iterable[Path], *, force: bool,
) -> None:
    existing = [path for path in managed if path.exists()]
    if existing and not force:
        raise ValueError(
            f"test fixture already exists: {test_dir}; pass --force to replace "
            "fixture input/config"
        )
    if not force:
        return
    resolved = test_dir.resolve()
    if resolved == Path(resolved.anchor) or resolved == Path.home().resolve():
        raise ValueError(f"refusing to replace an unsafe test fixture path: {resolved}")
    expected_path = test_dir / "expected.json"
    generated_directories = [
        path for path in existing if path.name in {"input", "config"}
    ]
    if generated_directories:
        try:
            contract = load_json(expected_path)
        except (OSError, ValueError, json.JSONDecodeError):
            contract = {}
        if not isinstance(contract, Mapping):
            contract = {}
        if not (
            contract.get("version") == 1
            and isinstance(contract.get("transaction"), Mapping)
            and isinstance(contract.get("represented_fields"), list)
        ):
            raise ValueError(
                f"refusing to replace input/config without a decor2hl7 "
                f"fixture contract at {expected_path}"
            )
    for path in existing:
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)


def setup_input_fixture(
    test_dir: Path, release: Mapping[str, Any], transaction: Mapping[str, Any],
    model: Mapping[str, Any],
    *, scenario_dir: Path, force: bool = False,
) -> dict[str, Any]:
    """Admit actual input against separately authored records before copying."""
    identity, scenario, records, site = read_authored_scenario(scenario_dir, release, transaction)
    cfg = site["input"]
    if cfg["adapter"] != "csv":
        raise ValueError("integration scenario requires explicit CSV input")
    if set(cfg["fields"]) - model["fields"].keys():
        raise ValueError("integration scenario contains unknown field mapping")
    root = (scenario_dir / "input").resolve()
    files: dict[str, Path] = {}
    for spec in cfg["sources"].values():
        relative = Path(spec["path"])
        source = (root / relative).resolve()
        if relative.is_absolute() or ".." in relative.parts or not source.is_relative_to(root) or not source.is_file():
            raise ValueError(f"invalid scenario source: {relative}")
        if str(relative) in files:
            raise ValueError(f"scenario source configured twice: {relative}")
        files[str(relative)] = source
    actual = ingest(root, model, site)
    if actual != records:
        raise ValueError("scenario CSV does not normalize to its authored records")
    expected = {
        "version": 1, "release": release["key"], "transaction": identity["transaction"],
        "cases": scenario["expected"]["cases"],
        "scenario": {"name": scenario["name"], "source": str(scenario_dir.resolve()),
                     "sha256": json_digest({"scenario": scenario, "site": site, "records": records,
                                            "files": {name: sha256_file(path) for name, path in files.items()}})},
        "represented_fields": sorted(cfg["fields"]),
    }
    managed = [test_dir / name for name in ("input", "config", "expected.json")]
    _replace_managed_fixture(test_dir, managed, force=force)
    for name, source in files.items():
        target = test_dir / "input" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    write_json(test_dir / "config/site.json", site, bom=True)
    write_json(test_dir / "expected.json", expected)
    return expected

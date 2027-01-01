"""Explicit restoration of reviewed, identity-pinned Stage 1 configuration."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
from typing import Any, Mapping

from ..i18n import message
from ..lib.handoff import array, object_at, shape
from ..lib.io import json_digest, load_json, write_json
from .workspace import init_workspace, settings_path

SECTIONS = frozenset({"fields", "structures", "narratives", "field_reviews",
                      "target_defaults", "site_requirements", "defaults"})


def read_recovery(path: Path) -> dict[str, Any]:
    recovery = load_json(path)
    shape(recovery, "recovery", "version release transaction bases overrides",
          "decision model_extensions cda_extensions removals order")
    if type(recovery["version"]) is not int or recovery["version"] != 2:
        raise ValueError(message("ui.recovery_mismatch", part="version"))
    for name, keys in (("release", "key date"), ("transaction", "key id effective_date")):
        row = shape(recovery[name], name, keys)
        if not all(isinstance(value, str) and value for value in row.values()):
            raise ValueError(message("ui.recovery_mismatch", part=name))
        if row["key"] in (".", "..") or not re.fullmatch(r"[A-Za-z0-9._-]+", row["key"]):
            raise ValueError(message("ui.recovery_mismatch", part=name + ".key"))
    bases = array(recovery["bases"], "bases")
    if not bases:
        raise ValueError(message("ui.recovery_mismatch", part="bases"))
    for base in bases:
        identity = shape(base, "base", "model_sha256 cda_sha256", "proposal_sha256")
        if any(not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
               for value in identity.values()):
            raise ValueError(message("ui.recovery_mismatch", part="sha256"))
    for name in ("model_extensions", "cda_extensions"):
        if name in recovery:
            object_at(recovery[name], name)
    for name in ("overrides", "removals", "order"):
        sections = object_at(recovery.get(name, {}), name)
        if sections.keys() - SECTIONS:
            raise ValueError(message("ui.recovery_mismatch", part=name))
        for section, entries in sections.items():
            if name == "overrides":
                object_at(entries, section)
            elif (not isinstance(entries, list) or not all(isinstance(key, str) for key in entries)
                  or len(set(entries)) != len(entries)):
                raise ValueError(message("ui.recovery_mismatch", part=f"{name}.{section}"))
    return recovery


def init_recovery_workspace(root: Path, recovery: Mapping[str, Any], prefix: str,
                            language: str, output_language: str) -> Path:
    """Seed a new workspace without modifying existing reviewed configuration."""
    extensions = root / "config" / "cda-extensions.json"
    for path in (settings_path(root), extensions):
        if path.exists() or path.is_symlink():
            raise ValueError(message("ui.recovery_output_exists", path=path))
    path = init_workspace(root, prefix, language, output_language)
    settings = load_json(path)
    for name in ("release", "transaction", "model_extensions"):
        if name in recovery:
            settings[name] = recovery[name]
    write_json(path, settings, bom=True)
    if "cda_extensions" in recovery:
        write_json(extensions, recovery["cda_extensions"], bom=True)
    return path


def restore_mapping(recovery: Mapping[str, Any], release: Mapping[str, Any],
                    transaction: Mapping[str, Any], model: Mapping[str, Any],
                    cda: Mapping[str, Any], proposal: Mapping[str, Any]) -> dict[str, Any]:
    """Apply whole rules to the exact base; never infer or migrate reviewed choices."""
    from .mapping.analysis import mapping_target_identities

    for name, selected in (("release", release), ("transaction", transaction)):
        if recovery[name] != {key: selected.get(key) for key in recovery[name]}:
            raise ValueError(message("ui.recovery_mismatch", part=name))
    bases = recovery["bases"]
    for name, value in (("model_sha256", model), ("cda_sha256", cda), ("proposal_sha256", proposal)):
        digest = json_digest(value)
        bases = [base for base in bases if base.get(name, digest) == digest]
        if not bases:
            raise ValueError(message("ui.recovery_mismatch", part=name))

    mapping = deepcopy(dict(proposal))
    for section, keys in recovery.get("removals", {}).items():
        entries = mapping.get(section, {})
        for key in keys:
            if key not in entries:
                raise ValueError(message("ui.recovery_mismatch", part=f"{section}.{key}"))
            del entries[key]
    for section, overrides in recovery["overrides"].items():
        mapping.setdefault(section, {}).update(deepcopy(overrides))
    for section, keys in recovery.get("order", {}).items():
        entries = mapping.get(section, {})
        if set(keys) != set(entries):
            raise ValueError(message("ui.recovery_mismatch", part=f"order.{section}"))
        mapping[section] = {key: entries[key] for key in keys}
    mapping["target_identities"] = mapping_target_identities(cda, mapping)
    return mapping

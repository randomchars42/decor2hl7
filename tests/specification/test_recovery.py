"""Restoration must be exact, explicit and non-destructive."""
from copy import deepcopy
from pathlib import Path
import tempfile
from typing import Any
import unittest

from decor2hl7.lib.io import json_digest, load_json, write_json
from decor2hl7.specification.cli import main
from decor2hl7.specification.recovery import read_recovery, restore_mapping


def example() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    model: dict[str, Any] = {"fields": {}}
    cda: dict[str, Any] = {"targets": {}}
    proposal: dict[str, Any] = {
        "fields": {"a": {"target": "one", "transform": {"type": "not"}}, "b": "two"},
        "structures": {"obsolete": {"type": "coalesce"}},
    }
    recovery: dict[str, Any] = {
        "version": 2,
        "release": {"key": "1", "date": "2026-01-01"},
        "transaction": {"key": "example", "id": "1.2.3", "effective_date": "2026-01-01"},
        "bases": [{"model_sha256": json_digest(model), "cda_sha256": json_digest(cda),
                   "proposal_sha256": json_digest(proposal)}],
        "overrides": {"fields": {"a": "one", "b": None}},
        "removals": {"structures": ["obsolete"]},
        "order": {"fields": ["b", "a"]},
    }
    return recovery, model, cda, proposal


class RecoveryTests(unittest.TestCase):
    def test_complete_rule_replacement_null_removal_and_order(self) -> None:
        recovery, model, cda, proposal = example()
        original = deepcopy(proposal)
        restored = restore_mapping(recovery, recovery["release"], recovery["transaction"], model, cda, proposal)
        self.assertEqual(restored["fields"], {"a": "one", "b": None})
        self.assertEqual(list(restored["fields"]), ["b", "a"])
        self.assertEqual(restored["structures"], {})
        self.assertEqual(proposal, original)

    def test_rejects_mismatched_selection_models_proposal_or_order(self) -> None:
        for part in ("release", "transaction", "model_sha256", "cda_sha256", "proposal_sha256", "order", "removals"):
            with self.subTest(part=part):
                recovery, model, cda, proposal = example()
                selected = deepcopy(recovery)
                if part in ("release", "transaction"):
                    selected[part]["key"] = "other"
                elif part in recovery["bases"][0]:
                    recovery["bases"][0][part] = "0" * 64
                else:
                    recovery[part] = {"fields": ["missing"]}
                with self.assertRaises(ValueError):
                    restore_mapping(recovery, selected["release"], selected["transaction"], model, cda, proposal)

    def test_exact_base_pins_cannot_be_mixed(self) -> None:
        recovery, model, cda, proposal = example()
        base = recovery["bases"][0]
        recovery["bases"] = [
            {**base, "cda_sha256": "0" * 64},
            {**base, "model_sha256": "0" * 64},
        ]
        with self.assertRaises(ValueError):
            restore_mapping(recovery, recovery["release"], recovery["transaction"], model, cda, proposal)

    def test_init_recovery_requires_new_destination_and_current_format(self) -> None:
        recovery, _, _, _ = example()
        recovery["model_extensions"] = {"status": "reviewed"}
        recovery["cda_extensions"] = {"format": 1, "attachments": []}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / "recovery.json"
            write_json(path, recovery)
            workspace = root / "workspace"
            args = ["--root", str(workspace), "init", "--recovery", str(path)]
            self.assertEqual(main(args), 0)
            settings = workspace / "decor2hl7.json"
            extensions = workspace / "config/cda-extensions.json"
            for name in ("release", "transaction", "model_extensions"):
                self.assertEqual(load_json(settings)[name], recovery[name])
            self.assertEqual(load_json(extensions), recovery["cda_extensions"])
            for editable in (settings, extensions):
                self.assertTrue(editable.read_bytes().startswith(b"\xef\xbb\xbf"))
            original = settings.read_bytes()
            self.assertEqual(main(args), 2)
            self.assertEqual(settings.read_bytes(), original)
            write_json(path, {**recovery, "version": 1})
            with self.assertRaises(ValueError):
                read_recovery(path)
            write_json(path, {**recovery, "order": {"fields": ["a", "a"]}})
            with self.assertRaises(ValueError):
                read_recovery(path)

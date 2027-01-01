"""Path convenience and stateless command boundaries."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from decor2hl7.site.cli import main as site_main
from decor2hl7.runtime.cli import main as runtime_main
from decor2hl7.lib.io import write_json
from tests.lib.test_handoff_contracts import definition


class PathConfigTests(unittest.TestCase):
    def test_explicit_flags_win_and_relative_paths_have_distinct_anchors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "configs" / "config.json"
            write_json(config, {
                "template_dir": "../compiled", "site_config": "wrong.json",
                "runtime_dir": "../runtime", "input": "missing", "connections": "irrelevant.json",
            }, bom=True)
            spec = definition()
            spec["site_values"] = {}
            write_json(root / "compiled/input-definition.json", spec)
            site = {"input": {"adapter": "csv", "record_key": "id", "case_source": "cases",
                              "sources": {"cases": {"path": "cases.csv", "cardinality": "1:1"}}, "fields": {}}}
            write_json(root / "site.json", site, bom=True)
            # Even an unrelated malformed workspace selection must not be read.
            (root / "decor2hl7.json").write_text("not JSON")
            old = Path.cwd()
            try:
                os.chdir(root)
                with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                    self.assertEqual(site_main(["check-site", "--config", str(config), "--site-config", "site.json"]), 0)
                    with self.assertRaises(SystemExit) as error:
                        site_main(["--root", str(root), "check-site", "--config", str(config), "--site-config", "site.json"])
                    self.assertEqual(error.exception.code, 2)
                    with patch("decor2hl7.runtime.diagnostics.ingest", return_value=[]) as ingest:
                        (root / "input").mkdir()
                        self.assertEqual(runtime_main(["check-input", "--config", str(config), "--site-config", "site.json",
                                                      "--input", "input"]), 0)
                        self.assertEqual(ingest.call_args.args[0], root / "input")
                    self.assertFalse((root / "runtime").exists())
                    self.assertFalse((root / "compiled/template.json").exists())
            finally:
                os.chdir(old)

    def test_config_is_explicit_and_paths_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "config.json"
            values: list[dict[str, object]] = [{"portable": "compiled"}, {"send": "yes"}, {"runtime_dir": False}, {"site_config": {}}, {"input": ""}, {"report": []}]
            for value in values:
                with self.subTest(value=value), redirect_stdout(StringIO()), redirect_stderr(StringIO()) as error:
                    write_json(config, value)
                    self.assertEqual(runtime_main(["status", "--config", str(config), "--runtime-dir", str(root / "runtime")]), 2)
                    self.assertIn("invalid path entry", error.getvalue())
            write_json(config, {"runtime_dir": "runtime"})
            old = Path.cwd()
            try:
                os.chdir(root)
                with redirect_stdout(StringIO()), redirect_stderr(StringIO()) as error:
                    self.assertEqual(runtime_main(["status"]), 2)
                    self.assertIn("--runtime-dir", error.getvalue())
                    self.assertEqual(runtime_main(["status", "--config", str(config)]), 0)
                    self.assertEqual(runtime_main(["status", "--runtime-dir", str(root / "other")]), 0)
            finally:
                os.chdir(old)
            self.assertTrue((root / "runtime/state/state.sqlite").is_file())
            self.assertTrue((root / "other/state/state.sqlite").is_file())

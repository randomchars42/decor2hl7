from __future__ import annotations

from pathlib import Path
from contextlib import redirect_stdout, redirect_stderr
from io import StringIO
from unittest.mock import patch
import tempfile
import unittest

from decor2hl7.specification.bundle import mapping_lock
from decor2hl7.integration.setup import setup_integration_test
from decor2hl7.integration.cli import main
from decor2hl7.specification.scenario import packaged_scenario
from decor2hl7.lib.io import load_json, write_json


class IntegrationSetupTests(unittest.TestCase):
    @staticmethod
    def prepare(root: Path) -> Path:
        release = {"key": "example", "date": "2026-01-01"}
        transaction = {"key": "example--1", "id": "1.2.3", "effective_date": "2026-01-01"}
        model = {"fields": {"note": {"type": "text", "repeat_chain": [], "min": 0, "max": 1}}, "groups": {}}
        cda: dict[str, object] = {"targets": {}, "document": [{
            "kind": "element", "name": "hl7:ClinicalDocument", "min": 1, "max": 1,
            "attributes": [], "children": [], "targets": [],
        }]}
        mapping = {"version": 2, "fields": {"note": None}}
        write_json(root / "decor2hl7.json", {"release": release, "transaction": transaction})
        model_dir = root / "model/example/example--1"
        write_json(model_dir / "model.json", model)
        write_json(model_dir / "cda.json", cda)
        mapping_dir = root / "mapping/example/example--1"
        write_json(mapping_dir / "cda-mapping.json", mapping)
        write_json(mapping_dir / "mapping-lock.json", mapping_lock(release, transaction, model, cda, mapping))
        scenario = root / "authored"
        write_json(scenario / "scenario.json", {
            "version": 1, "name": "custom", "release": "example", "transaction": transaction,
            "expected": {"cases": ["A"], "documents": 1},
        })
        write_json(scenario / "records.json", {"release": release, "transaction": transaction,
                   "records": [{"key": "A", "data": {"note": "Authored note"}, "problems": []}]})
        write_json(scenario / "site.json", {"input": {"adapter": "csv", "record_key": "case_id",
                   "case_source": "cases", "sources": {"cases": {"path": "cases.csv", "cardinality": "1:1"}},
                   "fields": {"note": {"source": "cases", "column": "note"}}}})
        (scenario / "input").mkdir()
        (scenario / "input/cases.csv").write_text("case_id,note\nA,Authored note\n")
        return scenario

    def test_packaged_scenarios_require_the_exact_version_and_safe_identity(self) -> None:
        with self.assertRaisesRegex(ValueError, "no packaged scenario"):
            packaged_scenario("unpublished-release", "example--1", "valid-reference-cases")
        with self.assertRaisesRegex(ValueError, "identity component"):
            packaged_scenario("example", "../example--1", "valid-reference-cases")

    def test_rehearsal_cli_has_only_integration_setup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with redirect_stdout(StringIO()) as help_output, self.assertRaises(SystemExit) as exit:
                main(["--help"])
            self.assertEqual(exit.exception.code, 0)
            self.assertIn("setup-integration-test", help_output.getvalue())
            self.assertNotIn("check-runtime", help_output.getvalue())
            self.assertNotIn("check-cda-mapping", help_output.getvalue())
            with patch("decor2hl7.integration.setup.setup_integration_test",
                       return_value={"cases": ["A"]}) as setup:
                with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                    self.assertEqual(main(["--root", str(root), "setup-integration-test",
                                           "--output", str(root / "output"),
                                           "--scenario", "custom"]), 0)
                self.assertEqual(setup.call_args.args, (root.resolve(), (root / "output").resolve()))
                self.assertEqual(setup.call_args.kwargs["scenario"], "custom")

    def test_existing_output_and_overlap_are_rejected_without_changes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / "source"
            root.mkdir()
            existing = parent / "existing"
            existing.mkdir()
            marker = existing / "keep"
            marker.write_text("unchanged")
            with self.assertRaisesRegex(ValueError, "already exists"):
                setup_integration_test(root, existing)
            self.assertEqual(marker.read_text(), "unchanged")
            with self.assertRaisesRegex(ValueError, "separate"):
                setup_integration_test(root, root / "nested")
            self.assertFalse((root / "nested").exists())

    def test_mapping_lock_mismatch_leaves_no_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / "source"
            scenario = self.prepare(root)
            write_json(root / "model/example/example--1/model.json", {"fields": {}, "groups": {}})
            with self.assertRaisesRegex(ValueError, "model_sha256"):
                setup_integration_test(root, parent / "output", scenario=str(scenario))
            self.assertFalse((parent / "output").exists())

    def test_output_cannot_be_nested_in_an_external_scenario(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / "source"
            scenario = self.prepare(root)
            external = parent / "scenario"
            scenario.rename(external)
            with self.assertRaisesRegex(ValueError, "separate"):
                setup_integration_test(root, external / "generated", scenario=str(external))
            self.assertFalse((external / "generated").exists())

    def test_wrong_scenario_and_naive_timestamp_leave_no_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / "source"
            scenario = self.prepare(root)
            with self.assertRaisesRegex(ValueError, "timezone"):
                setup_integration_test(root, parent / "output", scenario=str(scenario), written_at="2026-01-01T12:00:00")
            manifest = load_json(scenario / "scenario.json")
            manifest["release"] = "another-release"
            write_json(scenario / "scenario.json", manifest)
            with self.assertRaisesRegex(ValueError, "scenario identity mismatch"):
                setup_integration_test(root, parent / "output", scenario=str(scenario))
            self.assertFalse((parent / "output").exists())
            self.assertEqual(sorted(path.name for path in parent.iterdir()), ["source"])

    def test_invalid_receiver_configuration_fails_before_publication(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            parent = Path(tmp)
            root = parent / "source"
            scenario = self.prepare(root)
            with self.assertRaisesRegex(ValueError, "transport.url"):
                setup_integration_test(root, parent / "output", scenario=str(scenario), receiver_url="file:///tmp/receiver")
            self.assertFalse((parent / "output").exists())


if __name__ == "__main__":
    unittest.main()

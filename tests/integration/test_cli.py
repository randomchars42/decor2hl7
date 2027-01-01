from __future__ import annotations

import csv
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import patch

from decor2hl7.runtime.input import ingest
from decor2hl7.specification.validation import validate_record
from decor2hl7.runtime.execution import _prune_absent_pending, _prune_stale_pending
from decor2hl7.specification.cli import main as spec_main
from decor2hl7.site.cli import main as site_main
from decor2hl7.specification.mapping.commands import _merge_mapping_configuration_notes
from decor2hl7.lib.io import load_json, write_json
from decor2hl7.specification.workspace import (
    set_release,
    set_transaction,
    transaction_mapping_dir,
    transaction_model_dir,
    transaction_test_dir,
)

RELEASES = [{"key": "release-v1", "label": "release-v1", "date": "2024-01-02T03:04:05", "status": "final"}]
TRANSACTIONS = [{
    "key": "example--1", "id": "1.2.3.4.1",
    "effective_date": "2024-01-01T00:00:00", "version_label": "v1",
    "status": "active", "name": "Example transaction",
}]


def authored_scenario(directory: Path, records: list[dict[str, Any]], *, name: str = "authored",
                      site: dict[str, Any] | None = None) -> None:
    transaction = {key: TRANSACTIONS[0][key] for key in ("key", "id", "effective_date")}
    write_json(directory / "scenario.json", {
        "version": 1, "name": name, "release": RELEASES[0]["key"],
        "transaction": transaction, "expected": {"cases": [record["key"] for record in records]},
    })
    write_json(directory / "records.json", {
        "release": {key: RELEASES[0][key] for key in ("key", "date")},
        "transaction": transaction, "records": records,
    })
    write_json(directory / "site.json", site if site is not None else {
        "timezone": "Europe/Berlin",
        "organization": {"name": "Fictional test", "oid": "1.2.3"},
        "identifiers": {"document_root": "1.2.3.1", "patient_root": "1.2.3.2",
                        "encounter_root": "1.2.3.3", "roots": {}},
        "null_flavor": {"missing_required": "NI"}, "values": {},
    })


class CliTests(unittest.TestCase):
    def test_fetch_fail_on_degraded_is_an_explicit_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(spec_main(["--root", str(root), "init"]), 0)
            set_release(root, RELEASES[0])
            set_transaction(root, TRANSACTIONS[0])
            result = {"closure": {
                "summary": {}, "build_resources": [], "evidence_resources": [],
                "errors": [], "truncated": False, "build_ready": True,
                "degraded_resources": ["valueset:1.2.3"],
                "degradation_warnings": ["dependency unavailable: valueset:1.2.3"],
            }}
            with patch(
                "decor2hl7.specification.retrieval.fetch.fetch_spec", return_value=result
            ):
                self.assertEqual(spec_main(["--root", str(root), "fetch"]), 0)
                self.assertEqual(spec_main([
                    "--root", str(root), "fetch", "--fail-on-degraded",
                ]), 2)

    def test_build_fail_on_degraded_gates_on_the_consulted_closure(self) -> None:
        """CI gates on what this build consumes, not on the whole crawl.

        `fetch --fail-on-degraded` can only judge the retrieval closure. Whether
        a gap is actually consulted is known after compilation, so the build
        gate reads `build_degraded` (`DEC-010`).
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(spec_main(["--root", str(root), "init"]), 0)
            set_release(root, RELEASES[0])
            set_transaction(root, TRANSACTIONS[0])
            model: dict[str, Any] = {"meta": {}, "fields": {}, "groups": {}}
            diagnostics: dict[str, Any] = {
                "status": "complete", "build_degraded": [],
                "summary": {
                    "build_degraded": 0, "crawl_degraded": 4,
                    "unresolved_templates": 0,
                },
            }
            cda_model = {"stats": {
                "reachable_templates": 0, "targets": 0, "datapoints": 0,
            }}
            with (
                patch("decor2hl7.specification.build._compiler_inputs", return_value={
                    "transaction_source": root, "transaction_analysis": root,
                    "model_resources": [], "terminology_resources": [],
                    "templates": [], "mapping_evidence": [], "cda_extensions": [],
                    "unavailable_artifacts": [], "build_artifacts": [],
                    "evidence_artifacts": [],
                }),
                patch(
                    "decor2hl7.specification.compile.transaction.write_transaction_model",
                    return_value=model,
                ),
                patch(
                    "decor2hl7.specification.compile.cda.compile_cda", return_value=cda_model
                ),
                patch(
                    "decor2hl7.specification.mapping.analysis.write_cda_mapping",
                    return_value={"fields": {}},
                ),
                patch(
                    "decor2hl7.specification.conformance.build_conformance_artifacts",
                    return_value={"status": "passed", "summary": {}},
                ),
                patch(
                    "decor2hl7.specification.compile.artifacts.write_build_diagnostics",
                    return_value=diagnostics,
                ) as write_diagnostics,
            ):
                self.assertEqual(spec_main([
                    "--root", str(root), "build", "--fail-on-degraded",
                ]), 0)
                diagnostics["status"] = "degraded"
                diagnostics["build_degraded"] = [{"request_key": "valueset:1.2.3"}]
                diagnostics["summary"]["build_degraded"] = 1
                write_diagnostics.return_value = diagnostics
                self.assertEqual(spec_main(["--root", str(root), "build"]), 0)
                self.assertEqual(spec_main([
                    "--root", str(root), "build", "--fail-on-degraded",
                ]), 2)

    def test_generated_mapping_notes_refresh_without_replacing_user_notes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            proposed = root / "proposed.json"
            current = root / "current.json"
            write_json(proposed, {"configuration_notes": [{
                "generated": True, "source": "config/sources.json",
                "note": "Current generated note",
            }]})
            write_json(current, {"fields": {}, "configuration_notes": [
                {"note": "Reviewer note"},
                {"generated": True, "note": "Stale generated note"},
            ]})
            self.assertEqual(
                _merge_mapping_configuration_notes(proposed, current), 1
            )
            self.assertTrue(current.read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertEqual(load_json(current)["configuration_notes"], [
                {"note": "Reviewer note"},
                {
                    "generated": True, "source": "config/sources.json",
                    "note": "Current generated note",
                },
            ])

    def test_build_completes_with_reported_auxiliary_gaps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(spec_main(["--root", str(root), "init"]), 0)
            set_release(root, RELEASES[0])
            set_transaction(root, TRANSACTIONS[0])
            source = root / "transaction.source.xml"
            analysis = root / "transaction.xml"
            template = root / "template.xml"
            source.write_text('''<transaction id="tx" effectiveDate="2026">
              <representingTemplate ref="doc" flexibility="2026">
                <concept ref="c" minimumMultiplicity="0" maximumMultiplicity="1"/>
              </representingTemplate>
            </transaction>''', encoding="utf-8")
            analysis.write_text('''<dataset transactionId="tx" transactionEffectiveDate="2026"
                templateId="doc" templateEffectiveDate="2026">
              <concept id="c" shortName="note" type="item">
                <name>Note</name><valueDomain type="string"/>
              </concept>
            </dataset>''', encoding="utf-8")
            template.write_text('''<template id="doc" effectiveDate="2026" name="Doc">
              <element name="hl7:ClinicalDocument">
                <include ref="old-entry" flexibility="2005"/>
              </element>
            </template>''', encoding="utf-8")
            unavailable = [{
                "request_key": "dataset:old@2005", "type": "dataset",
                "status": "missing", "roles": ["structure"],
                "reasons": ["dataset:old@2005: artifact status is missing"],
            }]
            inputs = {
                "transaction_source": source,
                "transaction_analysis": analysis,
                "model_resources": [],
                "terminology_resources": [],
                "templates": [template],
                "mapping_evidence": [source, analysis, template],
                "unavailable_artifacts": unavailable,
                "crawl_degraded_artifacts": unavailable + [{
                    "request_key": "valueset:partial",
                    "type": "valueset", "status": "partial-expansion",
                    "roles": ["formal-terminology"], "reasons": ["partial"],
                }],
                "warnings": unavailable[0]["reasons"],
            }
            stderr = StringIO()
            with patch("decor2hl7.specification.build._compiler_inputs", return_value=inputs), redirect_stderr(stderr):
                self.assertEqual(spec_main(["--root", str(root), "build"]), 0)
            model_dir = transaction_model_dir(root)
            diagnostics = load_json(model_dir / "build-diagnostics.json")
            self.assertEqual(diagnostics["status"], "degraded")
            self.assertEqual(diagnostics["summary"]["unavailable_artifacts"], 1)
            self.assertEqual(diagnostics["summary"]["crawl_degraded"], 2)
            self.assertEqual(diagnostics["summary"]["unresolved_templates"], 1)
            model = load_json(model_dir / "model.json")
            self.assertEqual(
                model["meta"]["artifact_closure"]["crawl_degraded_artifacts"],
                ["dataset:old@2005", "valueset:partial"],
            )
            self.assertIn("warning: degraded build", stderr.getvalue())

    def test_symmetric_release_and_transaction_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(spec_main(["--root", str(root), "init"]), 0)
            with patch("decor2hl7.specification.retrieval.catalog.releases", return_value=RELEASES):
                self.assertEqual(spec_main(["--root", str(root), "set-version", "release-v1"]), 0)
            settings = load_json(root / "decor2hl7.json")
            self.assertEqual(settings["release"]["key"], "release-v1")
            self.assertIsNone(settings["transaction"])
            with patch("decor2hl7.specification.retrieval.catalog.transactions", return_value=TRANSACTIONS):
                self.assertEqual(spec_main(["--root", str(root), "set-transaction", "example--1"]), 0)
            settings = load_json(root / "decor2hl7.json")
            self.assertEqual(settings["transaction"]["key"], "example--1")
            # Set commands still have no artifact-directory side effects.
            self.assertFalse((root / "spec" / "release-v1").exists())


    def test_selection_lists_put_key_first_and_use_verb_commands(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(spec_main(["--root", str(root), "init"]), 0)
            out = StringIO()
            with patch("decor2hl7.specification.retrieval.catalog.releases", return_value=RELEASES), redirect_stdout(out):
                self.assertEqual(spec_main(["--root", str(root), "list-versions"]), 0)
            lines = out.getvalue().splitlines()
            self.assertTrue(lines[0].startswith("KEY"))
            self.assertTrue(lines[1].startswith("release-v1"))

            with patch("decor2hl7.specification.retrieval.catalog.releases", return_value=RELEASES):
                self.assertEqual(spec_main(["--root", str(root), "set-version", "release-v1"]), 0)
            out = StringIO()
            with patch("decor2hl7.specification.retrieval.catalog.transactions", return_value=TRANSACTIONS), redirect_stdout(out):
                self.assertEqual(spec_main(["--root", str(root), "list-transactions"]), 0)
            lines = out.getvalue().splitlines()
            self.assertTrue(lines[0].startswith("KEY"))
            self.assertTrue(lines[1].startswith("example--1"))

    def test_keyboard_interrupt_exits_130_without_traceback(self) -> None:
        err = StringIO()
        with patch("decor2hl7.specification.selection.init_workspace", side_effect=KeyboardInterrupt), redirect_stderr(err):
            self.assertEqual(spec_main(["init"]), 130)
        self.assertEqual(err.getvalue().strip(), "aborted by user")

    def test_input_commands_accept_external_input_root_and_build_is_uncoupled(self) -> None:
        from decor2hl7.cli_support import command_parser
        from decor2hl7.specification.cli import COMMANDS as spec_commands
        from decor2hl7.runtime.cli import COMMANDS as runtime_commands
        from decor2hl7.site.cli import COMMANDS as site_commands
        spec = command_parser("decor2hl7-spec", spec_commands, "en", workspace=True)
        runtime = command_parser("decor2hl7-runtime", runtime_commands, "en")
        site = command_parser("decor2hl7-site", site_commands, "en")
        transform = runtime.parse_args(["transform", "--input", "/tmp/input"])
        self.assertEqual(transform.input, "/tmp/input")
        run = runtime.parse_args(["run", "--input", "/tmp/input"])
        self.assertEqual(run.input, "/tmp/input")
        check_input = runtime.parse_args(["check-input", "--input", "/tmp/input"])
        self.assertEqual(check_input.input, "/tmp/input")
        build = spec.parse_args(["build"])
        self.assertFalse(hasattr(build, "input"))
        self.assertFalse(hasattr(build, "join_column"))
        check = site.parse_args(["check-site"])
        self.assertFalse(hasattr(check, "input"))
        test = spec.parse_args(["test-cda-mapping", "--out", "/tmp/results"])
        self.assertEqual(test.out, "/tmp/results")
        self.assertTrue(hasattr(test, "cda_mapping"))
        fetch = spec.parse_args(["fetch", "--offline"])
        self.assertTrue(fetch.offline)
        self.assertFalse(fetch.retry_missing)
        conformance = spec.parse_args([
            "validate-cda", "document.xml", "--report", "/tmp/conformance",
        ])
        self.assertEqual(conformance.files, ["document.xml"])
        self.assertEqual(conformance.report, "/tmp/conformance")

    def test_initializers_never_overwrite_user_mappings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(spec_main(["--root", str(root), "init"]), 0)
            set_release(root, RELEASES[0])
            set_transaction(root, TRANSACTIONS[0])
            model = transaction_model_dir(root)
            model.mkdir(parents=True)
            write_json(model / "model.json", {"fields": {"a": {"type": "text"}}})
            write_json(model / "cda.json", {"document": [], "targets": {}})
            write_json(model / "mapping-audit.json", {"fields": {path: {} for path in load_json(model / "model.json")["fields"]}, "groups": {}})
            (model / "cda-mapping.proposed.json").write_text('{"fields":{"a":"Doc.value"}}')
            (model / "cda-mapping.proposed.md").write_text(
                "# CDA guide", encoding="utf-8"
            )
            (model / "cda-mapping-details.md").write_text("# CDA details", encoding="utf-8")
            (model / "cda-mapping-trees.md").write_text("# CDA trees", encoding="utf-8")
            (model / "cda-mapping-trees-extended.md").write_text(
                "# Extended CDA trees", encoding="utf-8"
            )
            self.assertEqual(spec_main(["--root", str(root), "init-cda-mapping"]), 0)
            config = transaction_mapping_dir(root) / "cda-mapping.json"
            self.assertTrue(config.read_bytes().startswith(b"\xef\xbb\xbf"))
            config.write_text('{"fields":{"a":null}}')
            self.assertEqual(spec_main(["--root", str(root), "init-cda-mapping"]), 0)
            self.assertEqual(load_json(config), {"fields": {"a": None}})
            mapping_dir = transaction_mapping_dir(root)
            self.assertTrue((mapping_dir / "mapping-lock.json").exists())
            self.assertIn("Dataset-to-CDA mapping decisions", (mapping_dir / "cda-mapping.md").read_text())
            self.assertIn("# Accepted mappings", (mapping_dir / "cda-mapping-details.md").read_text())
            self.assertIn("Dataset-to-CDA coverage trees", (mapping_dir / "cda-mapping-trees.md").read_text())
            self.assertTrue((mapping_dir / "cda-mapping-trees-extended.md").is_file())
            self.assertFalse((mapping_dir / "codes-mapping.md").exists())

    def test_init_cda_mapping_reset_replaces_review_and_refreshes_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(spec_main(["--root", str(root), "init"]), 0)
            set_release(root, RELEASES[0])
            set_transaction(root, TRANSACTIONS[0])
            model_dir = transaction_model_dir(root)
            model_dir.mkdir(parents=True)
            write_json(model_dir / "model.json", {
                "meta": {"transaction_id": TRANSACTIONS[0]["id"]},
                "fields": {"a": {"type": "text"}}, "groups": {},
            })
            write_json(model_dir / "cda.json", {
                "document": [], "targets": {}, "validation_rules": [],
                "unresolved_templates": [],
            })
            write_json(model_dir / "mapping-audit.json", {"fields": {path: {} for path in load_json(model_dir / "model.json")["fields"]}, "groups": {}})
            proposal = {"version": 7, "fields": {"a": None}}
            write_json(model_dir / "cda-mapping.proposed.json", proposal)
            for guide in (
                "cda-mapping.proposed.md", "cda-mapping-details.md",
                "cda-mapping-trees.md", "cda-mapping-trees-extended.md",
            ):
                (model_dir / guide).write_text("# guide", encoding="utf-8")

            self.assertEqual(spec_main(["--root", str(root), "init-cda-mapping"]), 0)
            mapping_dir = transaction_mapping_dir(root)
            mapping_path = mapping_dir / "cda-mapping.json"
            lock_path = mapping_dir / "mapping-lock.json"
            old_lock = load_json(lock_path)
            write_json(mapping_path, {"version": 7, "fields": {"a": "reviewed"}})
            write_json(model_dir / "model.json", {
                "meta": {"transaction_id": TRANSACTIONS[0]["id"]},
                "fields": {"a": {"type": "text", "description": "changed"}},
                "groups": {},
            })

            self.assertEqual(spec_main(["--root", str(root), "init-cda-mapping"]), 0)
            self.assertEqual(load_json(mapping_path)["fields"]["a"], "reviewed")
            self.assertEqual(load_json(lock_path), old_lock)

            self.assertEqual(spec_main([
                "--root", str(root), "init-cda-mapping", "--reset",
            ]), 0)
            self.assertEqual(load_json(mapping_path), proposal)
            self.assertTrue(mapping_path.read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertNotEqual(load_json(lock_path)["model_sha256"], old_lock["model_sha256"])

    def test_setup_and_run_cda_mapping_test_are_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(spec_main(["--root", str(root), "init"]), 0)
            set_release(root, RELEASES[0])
            set_transaction(root, TRANSACTIONS[0])
            model_dir = transaction_model_dir(root)
            model_dir.mkdir(parents=True)
            model: dict[str, Any] = {
                "meta": {"transaction_id": TRANSACTIONS[0]["id"]},
                "groups": {"case": {"min": 0, "max": 1}},
                "fields": {"case.note": {"name": "Note", "type": "text", "parent": "case", "min": 0, "max": 1, "repeat_chain": []}},
            }
            cda = {
                "document": [{
                    "kind": "element", "name": "hl7:ClinicalDocument", "min": 1, "max": 1,
                    "attributes": [], "children": [{
                        "kind": "element", "name": "hl7:text", "datatype": "ST",
                        "min": 0, "max": 1, "attributes": [], "children": [],
                        "targets": ["Document.note"],
                    }], "targets": [],
                }],
                "targets": {
                    "Document.note": {
                        "renderable": True, "prohibited": False, "locations": ["0.0"],
                        "writable": True, "logical_types": ["text"],
                        "value_representation": {
                            "kind": "element_text", "logical_types": ["text"],
                        },
                        "datatype": "ST", "path": "hl7:ClinicalDocument/hl7:text",
                        "repeat_ancestors": [],
                    }
                },
                "validation_rules": [], "unresolved_templates": [],
            }
            mapping = {"version": 2, "fields": {"case.note": "Document.note"}, "structures": {}}
            write_json(model_dir / "model.json", model)
            write_json(model_dir / "cda.json", cda)
            write_json(model_dir / "cda-mapping.proposed.json", mapping)
            write_json(model_dir / "mapping-audit.json", {"fields": {path: {} for path in load_json(model_dir / "model.json")["fields"]}, "groups": {}})
            (model_dir / "cda-mapping-details.md").write_text("# CDA details", encoding="utf-8")
            (model_dir / "cda-mapping-trees.md").write_text("# CDA trees", encoding="utf-8")
            (model_dir / "cda-mapping-trees-extended.md").write_text(
                "# Extended CDA trees", encoding="utf-8"
            )
            self.assertEqual(spec_main(["--root", str(root), "init-cda-mapping"]), 0)
            with patch(
                "decor2hl7.specification.mapping.commands._verify_compiled_sources", return_value=([], None)
            ), patch("decor2hl7.specification.retrieval.cache.verify_manifest", return_value=[]):
                self.assertEqual(spec_main(["--root", str(root), "check-cda-mapping"]), 0)
            one = root / "authored-one"
            authored_scenario(one, [{"key": "TEST-1", "data": {"case": {"note": "Note"}}, "problems": []}])
            self.assertEqual(spec_main(["--root", str(root), "setup-test", "--scenario", str(one)]), 0)
            fixture = transaction_test_dir(root)
            self.assertTrue((fixture / "records.json").exists())
            self.assertFalse((fixture / "input").exists())
            self.assertTrue((fixture / "site.json").read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertTrue((fixture / "records.json").read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertTrue((fixture / "expected.json").exists())
            external_out = root / "review-results"
            from decor2hl7.specification.mapping.fixtures import _stage_cli
            with patch("decor2hl7.specification.mapping.fixtures._stage_cli", wraps=_stage_cli) as cli:
                self.assertEqual(spec_main([
                    "--root", str(root), "test-cda-mapping", "--out", str(external_out)
                ]), 0)
            calls = [call.args for call in cli.call_args_list]
            self.assertEqual([call[0] for call in calls], ["specification", "runtime", "specification"])
            self.assertEqual(calls[0][3], "compile-template")
            self.assertEqual(calls[1][3], "construct")
            self.assertEqual(calls[2][3], "validate-transformation")
            self.assertIsNone(calls[1][1])
            isolated = Path(calls[1][calls[1].index("--template-dir") + 1]).parent
            self.assertFalse(isolated.exists(), "temporary compiled artifacts must be deleted")
            self.assertNotIn("--send", calls[1])
            self.assertTrue((external_out / "test-1.xml").exists())
            self.assertEqual(load_json(external_out / "results.json")["status"], "PASS")
            self.assertFalse((root / "out" / RELEASES[0]["key"] / TRANSACTIONS[0]["key"]).exists())
            self.assertFalse((root / "state").exists())

            scenario = root / "authored-scenario"
            scenario.mkdir()
            write_json(scenario / "scenario.json", {
                "version": 1,
                "name": "two-authored-cases",
                "release": RELEASES[0]["key"],
                "transaction": {
                    "key": TRANSACTIONS[0]["key"],
                    "id": TRANSACTIONS[0]["id"],
                    "effective_date": TRANSACTIONS[0]["effective_date"],
                },
                "expected": {
                    "cases": ["CASE-A", "CASE-B"],
                    "documents": 2,
                    "coverage": {"all_mapped_except": []},
                    "case_fields": {
                        "CASE-A": {"present": ["case.note"]},
                        "CASE-B": {"present": ["case.note"]},
                    },
                },
            })
            write_json(scenario / "records.json", {
                "release": {key: RELEASES[0][key] for key in ("key", "date")},
                "transaction": {key: TRANSACTIONS[0][key] for key in ("key", "id", "effective_date")},
                "records": [
                    {'key': key, 'problems': [], 'data': {'case': {'note': text}}}
                    for key, text in [("CASE-A", "First authored note"), ("CASE-B", "Second authored note")]
                ],
            })
            write_json(scenario / "site.json", load_json(one / "site.json"))
            self.assertEqual(spec_main([
                "--root", str(root), "setup-test", "--force",
                "--scenario", str(scenario),
            ]), 0)
            expected = load_json(fixture / "expected.json")
            self.assertEqual(expected["cases"], ["CASE-A", "CASE-B"])
            self.assertEqual(expected["scenario"]["name"], "two-authored-cases")
            authored_out = root / "authored-results"
            self.assertEqual(spec_main([
                "--root", str(root), "test-cda-mapping", "--out", str(authored_out)
            ]), 0)
            authored = load_json(authored_out / "results.json")
            self.assertEqual(authored["status"], "PASS")
            self.assertEqual(
                authored["documents"], ["case-a.xml", "case-b.xml"]
            )
            self.assertEqual(authored["scenario"]["name"], "two-authored-cases")
            self.assertEqual(authored["coverage"]["assigned_targets"], 1)
            self.assertEqual(authored["coverage"]["exercised_fields"], 1)
            # Authored field expectations are evaluated using runtime evidence,
            # even if a different field could satisfy the CDA structure.
            expected["case_fields"]["CASE-B"]["absent"] = ["case.note"]
            write_json(fixture / "expected.json", expected)
            self.assertEqual(spec_main([
                "--root", str(root), "test-cda-mapping", "--out", str(authored_out)
            ]), 1)
            self.assertIn("CASE-B: expected model field case.note to be absent",
                          load_json(authored_out / "results.json")["configuration_errors"])
            record_path = fixture / "records.json"
            valid_records = load_json(record_path)
            write_json(record_path, {**valid_records, "records": ["invalid"]})
            with patch("decor2hl7.specification.mapping.fixtures._stage_cli", wraps=_stage_cli) as cli:
                self.assertEqual(spec_main([
                    "--root", str(root), "test-cda-mapping", "--out", str(root / "bad-input-results")
                ]), 1)
            self.assertEqual([call.args[0] for call in cli.call_args_list], ["specification", "runtime"])
            self.assertEqual(load_json(root / "bad-input-results/results.json")["documents"], [])
            write_json(record_path, valid_records)
            # Compilation, not an alternative test-only renderer, rejects a bad lock.
            lock_path = transaction_mapping_dir(root) / "mapping-lock.json"
            write_json(lock_path, {**load_json(lock_path), "model_sha256": "wrong"})
            with patch("decor2hl7.specification.mapping.fixtures._stage_cli", wraps=_stage_cli) as cli:
                self.assertEqual(spec_main([
                    "--root", str(root), "test-cda-mapping", "--out", str(root / "failed-results")
                ]), 1)
            self.assertEqual([call.args[0] for call in cli.call_args_list], ["specification"])
            failed = load_json(root / "failed-results/results.json")
            self.assertEqual(failed["documents"], [])
            self.assertIn("model_sha256", " ".join(failed["configuration_errors"]))
            self.assertFalse((root / "state").exists())

    def test_check_cda_mapping_reports_site_requirement_as_note(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(spec_main(["--root", str(root), "init"]), 0)
            set_release(root, RELEASES[0])
            set_transaction(root, TRANSACTIONS[0])
            model_dir = transaction_model_dir(root)
            model_dir.mkdir(parents=True)
            model = {
                "meta": {"transaction_id": TRANSACTIONS[0]["id"]},
                "groups": {}, "fields": {},
            }
            leaf = {
                "kind": "element", "name": "hl7:confidentialityCode",
                "datatype": "CE", "min": 1, "max": 1,
                "mandatory": True, "conformance": "M",
                "attributes": [], "children": [], "fixed": {},
                "targets": ["Header.confidentialityCode"],
            }
            cda = {
                "document": [{
                    "kind": "element", "name": "hl7:ClinicalDocument",
                    "min": 1, "max": 1, "mandatory": True,
                    "attributes": [], "children": [leaf], "fixed": {},
                    "targets": [],
                }],
                "targets": {"Header.confidentialityCode": {
                    **leaf,
                    "name": "Header.confidentialityCode",
                    "locations": ["0.0"], "renderable": True,
                    "writable": True, "prohibited": False,
                    "logical_types": ["code"],
                    "value_representation": {
                        "kind": "coded", "attributes": ["code"],
                        "scalar_attribute": "code",
                    },
                }},
                "validation_rules": [], "unresolved_templates": [],
            }
            mapping = {
                "version": 8, "fields": {}, "structures": {},
                "site_requirements": {"Header.confidentialityCode": {
                    "channel": "values",
                    "reason": "Confidentiality is deployment policy.",
                }},
            }
            write_json(model_dir / "model.json", model)
            write_json(model_dir / "cda.json", cda)
            write_json(model_dir / "mapping-audit.json", {"fields": {path: {} for path in load_json(model_dir / "model.json")["fields"]}, "groups": {}})
            write_json(model_dir / "cda-mapping.proposed.json", mapping)
            for guide in (
                "cda-mapping.proposed.md", "cda-mapping-details.md",
                "cda-mapping-trees.md", "cda-mapping-trees-extended.md",
            ):
                (model_dir / guide).write_text("# guide", encoding="utf-8")
            self.assertEqual(spec_main(["--root", str(root), "init-cda-mapping"]), 0)

            from decor2hl7.lib.io import json_digest
            recovery = root / "recovery.json"
            recovered = root / "recovered"
            overlay: dict[str, Any] = {
                "version": 2,
                "release": {key: RELEASES[0][key] for key in ("key", "date")},
                "transaction": {key: TRANSACTIONS[0][key] for key in ("key", "id", "effective_date")},
                "bases": [{"model_sha256": json_digest(load_json(model_dir / "model.json")),
                           "cda_sha256": json_digest(load_json(model_dir / "cda.json")),
                           "proposal_sha256": "0" * 64}],
                "overrides": {"site_requirements": {"Header.confidentialityCode": {
                    "channel": "values", "reason": "Reviewed policy.",
                }}},
            }
            write_json(recovery, overlay)
            args_recover = ["--root", str(root), "init-cda-mapping", "--recovery", str(recovery),
                            "--cda-mapping", str(recovered)]
            self.assertEqual(spec_main(args_recover), 2)
            self.assertFalse(recovered.exists())
            overlay["bases"][0]["proposal_sha256"] = json_digest(mapping)
            write_json(recovery, overlay)
            self.assertEqual(spec_main(args_recover), 0)
            restored_file = recovered / "cda-mapping.json"
            self.assertTrue(restored_file.read_bytes().startswith(b"\xef\xbb\xbf"))
            self.assertEqual(load_json(restored_file)["site_requirements"], overlay["overrides"]["site_requirements"])
            self.assertTrue((recovered / "mapping-lock.json").is_file())
            original = restored_file.read_bytes()
            self.assertEqual(spec_main(args_recover), 2)
            self.assertEqual(restored_file.read_bytes(), original)

            output = StringIO()
            with redirect_stdout(output), patch(
                "decor2hl7.specification.mapping.commands._verify_compiled_sources", return_value=([], None)
            ), patch("decor2hl7.specification.retrieval.cache.verify_manifest", return_value=[]):
                result = spec_main(["--root", str(root), "check-cda-mapping"])

            self.assertEqual(result, 0)
            self.assertIn("CDA site requirements: 1", output.getvalue())
            self.assertIn(
                "site config required: "
                "site.values['Header.confidentialityCode'] (values)",
                output.getvalue(),
            )
            self.assertIn("CDA mapping: OK", output.getvalue())

            # Only these files cross the stage boundary. No site settings or
            # original mapping/lock are needed when compiling locally.
            site_root = root / "independent-site"
            portable = site_root / "portable"
            self.assertEqual(spec_main(["--root", str(root), "compile-template", "--output", str(portable)]), 0)
            self.assertEqual({path.name for path in portable.iterdir()}, {"input-definition.json", "template.json"})
            self.assertEqual({name: row["channel"] for name, row in load_json(portable / "input-definition.json")["site_values"].items()},
                             {"Header.confidentialityCode": "values"})
            for language, title in (("en", "# Input definition"), ("de", "# Eingabedefinition")):
                compiled = site_root / language
                self.assertEqual(spec_main(["--root", str(root), "--output-language", language,
                                            "compile-template", "--output", str(compiled), "--catalogue"]), 0)
                self.assertEqual({path.name for path in compiled.iterdir()},
                                 {"input-definition.json", "template.json", "input-definition.md"})
                for filename in ("input-definition.json", "template.json"):
                    self.assertEqual((compiled / filename).read_bytes(), (portable / filename).read_bytes())
                report = (compiled / "input-definition.md").read_text(encoding="utf-8")
                self.assertTrue(report.startswith(title))
                self.assertIn("`Header.confidentialityCode`", report)

            config = site_root / "config"
            site_path = config / "site.json"
            write_json(site_path, {"input": {"adapter": "csv", "record_key": "id", "case_source": "cases", "sources": {"cases": {"path": "cases.csv", "cardinality": "1:1"}}, "fields": {}}, "values": {'Header.confidentialityCode': None}})
            site = load_json(site_path)
            self.assertIsNone(site["values"]["Header.confidentialityCode"])
            output = StringIO()
            args = ["check-site", "--site-config", str(site_path), "--input-definition", str(portable / "input-definition.json")]
            with redirect_stderr(output):
                self.assertEqual(site_main(args), 2)
            self.assertIn("Header.confidentialityCode", output.getvalue())
            site["values"]["Header.confidentialityCode"] = "N"
            site["values"]["Undeclared.target"] = "N"
            write_json(site_path, site)
            output = StringIO()
            with redirect_stderr(output):
                self.assertEqual(site_main(args), 2)
            self.assertIn("not a declared site requirement", output.getvalue())
            site["values"].pop("Undeclared.target")
            write_json(site_path, site)
            self.assertEqual(site_main(args), 0)
            self.assertFalse((site_root / "deployment").exists())
            self.assertFalse((site_root / "decor2hl7.json").exists())


    def test_authored_scenario_copies_explicit_sources_and_preserves_existing_fixture(self) -> None:
        from decor2hl7.integration.fixtures import setup_input_fixture

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            scenario, fixture = root / "scenario", root / "fixture"
            (scenario / "input").mkdir(parents=True)
            (scenario / "input/cases.csv").write_text("case_id,note\nA,One\nB,Two\n")
            (scenario / "input/events.csv").write_text("case_id,event_id,value\nA,1,Alpha\nA,2,Beta\nB,1,Gamma\n")
            site = {"input": {
                "adapter": "csv", "record_key": "case_id", "case_source": "cases",
                "sources": {"cases": {"path": "cases.csv", "cardinality": "1:1"},
                            "events": {"path": "events.csv", "cardinality": "1:n",
                                       "occurrences": {"events": "event_id"}}},
                "fields": {"case.note": {"source": "cases", "column": "note"},
                           "events.value": {"source": "events", "column": "value"}},
            }}
            records = [
                {"key": "A", "problems": [], "data": {"case": {"note": "One"}, "events": [
                    {"key": "1", "data": {"value": "Alpha"}}, {"key": "2", "data": {"value": "Beta"}}]}},
                {"key": "B", "problems": [], "data": {"case": {"note": "Two"}, "events": [
                    {"key": "1", "data": {"value": "Gamma"}}]}},
            ]
            authored_scenario(scenario, records, site=site)
            model = {"groups": {"events": {"repeating": True}}, "fields": {
                "case.note": {"type": "text", "repeat_chain": []},
                "events.value": {"type": "text", "repeat_chain": ["events"]},
            }}
            def prepare(force: bool = False) -> dict[str, Any]:
                return setup_input_fixture(fixture, RELEASES[0], TRANSACTIONS[0], model,
                                           scenario_dir=scenario, force=force)
            expected = prepare()
            self.assertEqual(load_json(fixture / "config/site.json"), site)
            self.assertEqual(expected["cases"], ["A", "B"])
            original = (fixture / "input/events.csv").read_bytes()
            (scenario / "input/events.csv").write_text("case_id,event_id,value\nA,1,Wrong\n")
            with self.assertRaisesRegex(ValueError, "does not normalize"):
                prepare(force=True)
            self.assertEqual((fixture / "input/events.csv").read_bytes(), original)
            manifest = load_json(scenario / "scenario.json")
            manifest["release"] = "wrong"
            write_json(scenario / "scenario.json", manifest)
            with self.assertRaisesRegex(ValueError, "scenario identity mismatch"):
                prepare(force=True)
            self.assertEqual((fixture / "input/events.csv").read_bytes(), original)

    def test_force_refuses_to_delete_unmarked_input_directories(self) -> None:
        from decor2hl7.integration.fixtures import _replace_managed_fixture
        with tempfile.TemporaryDirectory() as tmp:
            fixture = Path(tmp) / "not-a-fixture"
            (fixture / "input").mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "without a decor2hl7 fixture"):
                _replace_managed_fixture(fixture, [fixture / "input"], force=True)
            self.assertTrue((fixture / "input").is_dir())

    def test_stale_pending_output_is_pruned_when_source_changes_or_reverts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            xml = out / "case-v2.xml"
            sidecar = out / "case-v2.json"
            xml.write_text("<old/>", encoding="utf-8")
            write_json(sidecar, {"state_key": "tx::case", "fingerprint": "old"})
            removed = _prune_stale_pending(out, "tx::case", "current", out / "state")
            self.assertEqual(removed, 1)
            self.assertFalse(xml.exists())
            self.assertFalse(sidecar.exists())


    def test_absent_pending_output_is_pruned_but_sent_artifact_is_kept(self) -> None:
        from decor2hl7.runtime import state
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            state_path = root / "state"
            out.mkdir()
            (out / "pending.xml").write_text("<pending/>", encoding="utf-8")
            write_json(out / "pending.json", {"state_key": "tx::gone", "fingerprint": "new"})
            (out / "sent.xml").write_text("<sent/>", encoding="utf-8")
            write_json(out / "sent.json", {"state_key": "tx::sent", "fingerprint": "same", "document_version": 1})
            state.record_delivery(state_path, key="tx::sent", digest="same", document_version=1, file="sent.xml", spec_version="v")
            removed = _prune_absent_pending(out, set(), state_path)
            self.assertEqual(removed, 1)
            self.assertFalse((out / "pending.xml").exists())
            self.assertTrue((out / "sent.xml").exists())




class RecordHandoffTests(unittest.TestCase):
    def test_required_fields_are_inactive_inside_absent_optional_group(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp)
            (raw / "cases.csv").write_text("patient_id\nP1\n", encoding="utf-8")
            (raw / "events.csv").write_text(
                "patient_id,event_id,code,time,duration\nP1,e1,X,,\n",
                encoding="utf-8",
            )
            model = {
                "groups": {
                    "events": {"min": 0, "parent": None},
                    "events.timing": {"min": 0, "parent": "events"},
                },
                "fields": {
                    "events.code": {
                        "type": "text", "parent": "events",
                        "repeat_chain": ["events"], "required": True,
                    },
                    "events.timing.time": {
                        "type": "datetime", "parent": "events.timing",
                        "repeat_chain": ["events"], "required": True,
                    },
                    "events.timing.duration": {
                        "type": "duration", "parent": "events.timing",
                        "repeat_chain": ["events"], "required": True,
                    },
                },
            }
            csv_mapping = {
                "join": {"column": "patient_id"},
                "fields": {
                    "events.code": "events:code",
                    "events.timing.time": "events:time",
                    "events.timing.duration": "events:duration",
                },
            }
            site = {"input": {
                "case_source": "cases", "empty_is_null": True,
                "sources": {
                    "cases": {"file": "cases.csv", "cardinality": "1:1"},
                    "events": {
                        "file": "events.csv", "cardinality": "1:n",
                        "occurrence_keys": {"events": "event_id"},
                    },
                },
            }}
            record = ingest(
                raw, model, {**site, "input": {**site["input"], "adapter": "csv", "record_key": "patient_id", "fields": {path: {"source": locator.split(":")[0], "column": locator.split(":")[1]} for path, locator in csv_mapping["fields"].items()}, "sources": {"cases": {"path": "cases.csv", "cardinality": "1:1"}, "events": {"path": "events.csv", "cardinality": "1:n", "occurrences": {"events": "event_id"}}}}},
            )[0]
            row = record["data"]["events"][0]
            self.assertEqual(row["data"]["code"], "X")
            self.assertNotIn("timing", row["data"])
            self.assertEqual(validate_record(record, model), [])

            (raw / "events.csv").write_text(
                "patient_id,event_id,code,time,duration\n"
                "P1,e1,X,2026-01-01T12:00:00Z,\n",
                encoding="utf-8",
            )
            active = ingest(
                raw, model, {**site, "input": {**site["input"], "adapter": "csv", "record_key": "patient_id", "fields": {path: {"source": locator.split(":")[0], "column": locator.split(":")[1]} for path, locator in csv_mapping["fields"].items()}, "sources": {"cases": {"path": "cases.csv", "cardinality": "1:1"}, "events": {"path": "events.csv", "cardinality": "1:n", "occurrences": {"events": "event_id"}}}}},
            )[0]["data"]["events"][0]["data"]
            self.assertEqual(
                active["timing"]["duration"], {"nullFlavor": "NI"},
            )


if __name__ == "__main__":
    unittest.main()

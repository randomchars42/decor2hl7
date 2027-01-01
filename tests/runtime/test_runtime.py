from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import os
import subprocess
import sys
import shutil
import json
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

from decor2hl7.runtime import state
from decor2hl7.runtime.cli import main as runtime_main
from decor2hl7.site.cli import main as site_main
from decor2hl7.specification.bundle import mapping_lock
from decor2hl7.specification.workspace import selected_release, selected_transaction
from decor2hl7.cli import main
from decor2hl7.specification.workspace import (
    init_workspace,
    set_release,
    set_transaction,
    transaction_model_dir,
    transaction_mapping_dir,
)
from decor2hl7.lib.io import load_json, write_json
from decor2hl7.lib.paths import transaction_out_dir
from decor2hl7.specification.workspace import transaction_site_dir


class RuntimeRecoveryTests(unittest.TestCase):
    def prepare(self, root: Path, *, compile: bool = True) -> Path:
        init_workspace(root)
        set_release(root, {"key": "example-release", "date": "2024-01-01T00:00:00"})
        set_transaction(root, {"key": "example", "id": "1.2.3", "effective_date": "2024-01-01T00:00:00"})
        write_json(transaction_model_dir(root) / "model.json", {
            "groups": {}, "fields": {"note": {
                "type": "text", "min": 0, "max": 1, "repeat_chain": [], "description": "Review evidence",
            }},
        })
        write_json(transaction_model_dir(root) / "cda.json", {
            "document": [{
                "kind": "element", "name": "hl7:ClinicalDocument", "min": 1, "max": 1,
                "children": [{
                    "kind": "element", "name": "hl7:text", "datatype": "ST",
                    "min": 0, "max": 1, "attributes": [], "children": [], "targets": ["Document.note"],
                    "provenance": [{"source": "review evidence"}],
                }, {
                    "kind": "element", "name": "hl7:relatedDocument", "min": 0, "max": None,
                    "content_role": "document_replacement", "attributes": [], "children": [], "targets": [],
                }], "attributes": [], "targets": [],
            }],
            "targets": {"Document.note": {
                "renderable": True, "writable": True, "prohibited": False,
                "locations": ["0.0"], "logical_types": ["text"], "datatype": "ST",
                "value_representation": {"kind": "element_text", "logical_types": ["text"]},
                "path": "hl7:ClinicalDocument/hl7:text", "repeat_ancestors": [],
                "provenance": [{"source": "review evidence"}],
            }}, "validation_rules": [], "unresolved_templates": [],
        })
        write_json(transaction_mapping_dir(root) / "cda-mapping.json", {
            "version": 2, "fields": {"note": "Document.note"}, "structures": {},
        })
        write_json(transaction_mapping_dir(root) / "mapping-lock.json", mapping_lock(
            selected_release(root), selected_transaction(root),
            load_json(transaction_model_dir(root) / "model.json"),
            load_json(transaction_model_dir(root) / "cda.json"),
            load_json(transaction_mapping_dir(root) / "cda-mapping.json"),
        ))
        bundle = transaction_site_dir(root)
        bundle.mkdir(parents=True, exist_ok=True)
        (bundle / "cases.sql").write_text("SELECT * FROM cases WHERE written_at >= ?")
        site_path = bundle / "site.json"
        write_json(site_path, {
            "timezone": "UTC", "identifiers": {"document_root": "1.2.3.4"},
            "input": {"adapter": "sqlite", "case_source": "cases", "record_key": "case_id", "delimiter": ",",
                      "fields": {"note": {"source": "cases", "column": "note"}},
                      "sources": {"cases": {"path": "cases.sql", "cardinality": "1:1"}},
                      "extraction": {"written_at_column": "written_at", "require_snapshot_advance": False}},
            "transport": {"adapter": "spool"},
        })
        write_json(root / "connections.json", {"source": {"database": str((site_path.parent / "source.sqlite").relative_to(root))},
                                               "transport": {"directory": "spool"}})
        with sqlite3.connect(site_path.parent / "source.sqlite") as connection:
            connection.execute("CREATE TABLE cases (case_id TEXT, note TEXT, written_at TEXT)")
            connection.execute("INSERT INTO cases VALUES ('case', 'First note', '2026-06-01T12:00:00+00:00')")
        if compile:
            self.compile(root)
        return site_path

    def compile(self, root: Path, destination: Path | None = None) -> None:
        from decor2hl7.site.deployment import compile_deployment
        from decor2hl7.specification.template import compile_template
        if not (root / "portable").exists():
            compile_template(root, root / "portable")
        compile_deployment(root, destination or root / "deployment")

    def run_source(self, root: Path, *, send: bool = True, deployment: Path | None = None) -> tuple[int, str]:
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            status = runtime_main(["--root", str(root), "run-source", "--since", "2026-01-01", *(["--deployment", str(deployment)] if deployment else []), *(["--send"] if send else [])])
        return status, output.getvalue()

    def test_each_stage_runs_with_only_its_code_and_handoff_files(self) -> None:
        source = Path(__file__).resolve().parents[2] / "src" / "decor2hl7"
        stages = {"specification", "site", "runtime"}

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)

            def run_stage(stage: str, root: Path, *args: str) -> None:
                code = base / "code" / stage
                excluded = (stages - {stage}) | {"cli.py", "__main__.py", "integration"}

                def ignore(directory: str, names: list[str]) -> set[str]:
                    omitted = {"__pycache__"}
                    if Path(directory) == source:
                        omitted |= excluded
                    if stage != "runtime" and Path(directory) == source / "lib":
                        omitted.add("csv.py")  # Neither setup stage reads source CSV.
                    if stage == "site" and Path(directory) == source / "lib":
                        omitted.add("template.py")  # Stage 2 does not read the renderer plan.
                    return omitted & set(names)

                if not code.exists():
                    shutil.copytree(source, code / "decor2hl7", ignore=ignore)
                result = subprocess.run(
                    [sys.executable, "-S", "-m", f"decor2hl7.{stage}.cli",
                     "--root", str(root), *args],
                    cwd=base, env={**os.environ, "PYTHONPATH": str(code)},
                    capture_output=True, text=True, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

            specification = base / "specification"
            site_path = self.prepare(specification, compile=False)
            run_stage("specification", specification, "compile-template",
                      "--output", str(specification / "portable"))

            site = base / "site"
            shutil.copytree(specification / "portable", site / "portable")
            shutil.copytree(specification / "site", site / "site")
            run_stage("site", site, "compile-deployment", "--output", str(site / "deployment"))
            self.assertFalse((site / "model").exists())
            for name in ("input-definition.json", "template.json"):
                self.assertEqual((site / "deployment" / name).read_bytes(),
                                 (specification / "portable" / name).read_bytes())

            runtime = base / "runtime"
            shutil.copytree(site / "deployment", runtime / "deployment")
            # The operator needs only live connections, not the setup-side mappings.
            local = runtime / "connections"
            local.mkdir()
            shutil.copyfile(site_path.parent / "source.sqlite", local / "source.sqlite")
            write_json(local / "site.json", {
                "source": {"database": "source.sqlite"}, "transport": {"directory": "spool"},
            })
            run_stage("runtime", runtime, "check-deployment", "--connections", str(local / "site.json"))
            run_stage("runtime", runtime, "run-source", "--connections", str(local / "site.json"),
                      "--since", "2026-01-01", "--send")
            documents = list((runtime / "out").rglob("*.xml"))
            self.assertEqual(len(documents), 1)
            self.assertIn(b"First note", documents[0].read_bytes())
            self.assertEqual(len(list((runtime / "spool").rglob("*.xml"))), 1)
            self.assertFalse((runtime / "model").exists())
            self.assertFalse((runtime / "mapping").exists())
            self.assertFalse((runtime / "site").exists())
            record_file = runtime / "records.json"
            constraints = load_json(runtime / "deployment" / "input-definition.json")
            write_json(record_file, {
                "release": constraints["specification"]["release"], "transaction": constraints["specification"]["transaction"],
                "records": [{'key': 'case', 'problems': [], 'data': {'note': 'Construction only'}}],
            })
            diagnostic_site = runtime / "diagnostic-site.json"
            write_json(diagnostic_site, {
                "timezone": "UTC", "identifiers": {"document_root": "1.2.3.4"},
                "source": {"adapter": "invalid"}, "transport": {"adapter": "invalid"},
            })
            run_stage("runtime", runtime, "construct", "--portable", str(runtime / "deployment"),
                      "--records", str(record_file), "--site-config", str(diagnostic_site),
                      "--output", str(runtime / "constructed"))
            self.assertIn(b"Construction only", (runtime / "constructed" / "0001.xml").read_bytes())

    def test_deployment_and_site_checks_use_compiled_artifacts_without_source_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            (root / "spec").rmdir()
            options = ["--root", str(root)]
            combined, scoped = StringIO(), StringIO()
            with redirect_stdout(combined), redirect_stderr(combined):
                self.assertEqual(main([*options, "check-deployment"]), 0, combined.getvalue())
            with redirect_stdout(scoped), redirect_stderr(scoped):
                self.assertEqual(runtime_main([*options, "check-deployment"]), 0, scoped.getvalue())
            self.assertEqual(combined.getvalue(), scoped.getvalue())

            snapshot = root / "snapshot"
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(runtime_main([
                    *options, "extract-source", "--output", str(snapshot), "--since", "2026-01-01",
                ]), 0)
                (root / "portable/template.json").unlink()
                (root / "deployment/template.json").rename(root / "template-for-transform.json")
                self.assertEqual(runtime_main([*options, "check-input", "--input", str(snapshot)]), 0)
                (root / "template-for-transform.json").rename(root / "deployment/template.json")
                self.assertEqual(runtime_main([*options, "transform", "--input", str(snapshot)]), 0)
                self.assertNotEqual(main([*options, "check-cda-mapping"]), 0)

            lock_path = transaction_mapping_dir(root) / "mapping-lock.json"
            write_json(lock_path, {**load_json(lock_path), "model_sha256": "mismatched"})
            error = StringIO()
            with redirect_stderr(error), patch("decor2hl7.runtime.source.check_connection") as connect:
                self.assertEqual(runtime_main([*options, "check-deployment"]), 0)
                connect.assert_called_once()
            self.assertNotIn("model_sha256", error.getvalue())

    def test_portable_projection_removes_unmapped_targets_and_expansions(self) -> None:
        from decor2hl7.specification.template import compile_template
        from decor2hl7.site.deployment import compile_deployment
        from decor2hl7.runtime.deployment import load_deployment

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root, compile=False)
            cda_path = transaction_model_dir(root) / "cda.json"
            cda = load_json(cda_path)
            unused = {
                "kind": "element", "name": "hl7:unused", "min": 0, "max": 1,
                "children": [{
                    "kind": "element", "name": "hl7:text", "datatype": "ST",
                    "min": 1, "max": 1, "targets": ["Unused.text"],
                }],
            }
            cda["document"][0]["children"].insert(1, unused)
            cda["targets"]["Unused.text"] = {
                **cda["targets"]["Document.note"], "locations": ["0.1.0"],
            }
            write_json(cda_path, cda)
            write_json(transaction_mapping_dir(root) / "mapping-lock.json", mapping_lock(
                selected_release(root), selected_transaction(root),
                load_json(transaction_model_dir(root) / "model.json"), cda,
                load_json(transaction_mapping_dir(root) / "cda-mapping.json"),
            ))
            compile_template(root, root / "portable")
            constraints = load_json(root / "portable/input-definition.json")
            template = load_json(root / "portable/template.json")
            self.assertEqual(set(template["slots"]), {"Document.note"})
            self.assertEqual(constraints["site_values"], {})
            self.assertNotIn("Unused.text", json.dumps(template))
            self.assertNotIn("0.1.0", json.dumps(template))
            self.assertNotIn("target_locations", json.dumps(template))
            self.assertNotIn("subtree_targets", json.dumps(template))
            # The next sibling retains its original source index for diagnostics.
            self.assertIn("0.2", json.dumps(template))
            site = load_json(site_path)
            site["values"] = {"Document.note": "not delegated"}
            write_json(site_path, site)
            with self.assertRaisesRegex(ValueError, "not a declared site requirement"):
                compile_deployment(root, root / "deployment")
            site.pop("values")
            write_json(site_path, site)
            compile_deployment(root, root / "deployment")
            deployment = load_deployment(root / "deployment")
            self.assertEqual(deployment.template.tree.nodes[(0,)].subtree_targets, {"Document.note"})
            self.assertEqual(deployment.template.tree.target_locations["Document.note"], ((0, 0),))

    def test_projection_preserves_required_choice_construction(self) -> None:
        from decor2hl7.specification.bindings import compile_bindings
        from decor2hl7.specification.narrative import compile_narratives
        from decor2hl7.specification.tree import compile_tree
        from decor2hl7.runtime.render import emit
        from decor2hl7.lib.template import PreparedTemplate
        from decor2hl7.runtime.template import read_template
        from decor2hl7.specification.handoff import compile_handoff
        from decor2hl7.specification.execution_projection import project_template, placeholder_constraints

        model: dict[str, object] = {"fields": {}}
        mapping: dict[str, object] = {"fields": {}}
        target = {
            "datatype": "CS", "locations": ["0.0.0.0"],
            "value_representation": {"kind": "coded", "scalar_attribute": "code", "attributes": ["code", "codeSystem"]},
            "required_binding_constraints": ["required"],
        }
        leaf = {
            "kind": "element", "name": "hl7:code", "min": 0, "max": 1,
            "targets": ["Fixed.code"], "codes": [{"code": "A"}],
        }
        cda = {
            "document": [{
                "kind": "element", "name": "hl7:ClinicalDocument", "min": 1, "max": 1,
                "children": [{
                    "kind": "choice", "min": 1, "max": 1,
                    "children": [{"kind": "choice", "min": 0, "max": 1, "children": [leaf]}],
                }],
            }],
            "targets": {"Fixed.code": target},
            "terminology_constraints": {
                "required": {"resolved": True, "members": [["A", "1.2.3"]]},
                "unused": {"resolved": True, "members": [["B", "1.2.3"]]},
            },
        }
        full = PreparedTemplate(
            compile_bindings(model, cda, mapping), compile_tree(cda),
            compile_narratives(model, cda, mapping),
        )
        projected = project_template(full, {})
        constraints = placeholder_constraints(projected.tree.targets, projected.tree.domains)
        self.assertEqual(set(constraints["targets"]), {"Fixed.code"})
        self.assertEqual(set(constraints["terminology_constraints"]), {"required"})
        self.assertEqual(projected.tree.document[0]["children"][0]["children"][0]["children"][0]["targets"], [])
        definition, canonical = compile_handoff(
            {"key": "test", "date": "2026-01-01"},
            {"key": "test", "id": "1.2.3", "effective_date": "2026-01-01"}, model, cda, mapping,
        )
        restored = read_template(definition, canonical)
        record = {"key": "case"}
        site = {"identifiers": {"document_root": "1.2.3"}}
        def render(plan: PreparedTemplate) -> tuple[bytes, list[str]]:
            return emit(record, site, binding_plan=plan.bindings, tree_plan=plan.tree,
                        narrative_plan=plan.narratives)
        self.assertEqual(render(full), render(restored))
        self.assertIn(b'<code code="A"', render(restored)[0])

    def test_compile_deployment_freezes_reviewed_inputs_and_restores_the_plans(self) -> None:
        from decor2hl7.runtime import input as data
        from decor2hl7.specification import validation as validate
        from decor2hl7.site.configuration import load_site_bundle
        from decor2hl7.runtime.render import emit
        from tests.render_helpers import emit as prepare_and_emit
        from decor2hl7.runtime.deployment import load_deployment
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root, compile=False)
            output = root / "deployment"
            snapshot = root / "snapshot"
            options = ["--root", str(root)]
            from decor2hl7.runtime import source
            from datetime import date
            source.extract({**load_json(transaction_site_dir(root) / "site.json"), "source": load_json(root / "connections.json")["source"]}, transaction_site_dir(root), snapshot,
                           since=date(2026, 1, 1), config_dir=root)
            # Edit the reviewed mapping after the informational creation hash.
            mapping_path = transaction_mapping_dir(root) / "cda-mapping.json"
            mapping = load_json(mapping_path)
            mapping["fields"]["note"] = {"target": "Document.note"}
            write_json(mapping_path, mapping)
            from decor2hl7.specification.template import compile_template
            compile_template(root, root / "portable")
            site_config, _ = load_site_bundle(root, root / "portable")
            model = load_json(transaction_model_dir(root) / "model.json")
            cda = load_json(transaction_model_dir(root) / "cda.json")
            records = data.ingest(snapshot, model, site_config)
            self.assertEqual(validate.validate_records(records, model)["errors"], 0)
            expected = prepare_and_emit(records[0], model, cda, mapping, site_config)
            query = transaction_site_dir(root) / "cases.sql"
            query.write_text(query.read_text(), encoding="utf-8-sig")
            source_sql = query.read_bytes()

            # Stage 2 has no original specification, mapping, or selection.
            for name in ("model", "mapping", "spec"):
                shutil.rmtree(root / name)
            (root / "decor2hl7.json").unlink()
            with (
                redirect_stdout(StringIO()), redirect_stderr(StringIO()),
                patch("decor2hl7.runtime.source._connect", side_effect=AssertionError("database connection")),
                patch("decor2hl7.specification.bindings.compile_bindings", side_effect=AssertionError("compile")),
                patch("decor2hl7.specification.tree.compile_tree", side_effect=AssertionError("compile")),
                patch("decor2hl7.specification.narrative.compile_narratives", side_effect=AssertionError("compile")),
            ):
                self.assertEqual(site_main([*options, "compile-deployment", "--output", str(output)]), 0)
                self.assertEqual(main([*options, "compile-deployment", "--output", str(output)]), 2)
            for name in ("input-definition.json", "template.json"):
                self.assertEqual((output / name).read_bytes(), (root / "portable" / name).read_bytes())
            # The bundle is independent of the original compiled models,
            # reviewed mappings, site policy and SQL files.
            for name in ("site", "portable"):
                shutil.rmtree(root / name)
            with (
                patch("decor2hl7.specification.bindings.compile_bindings", side_effect=AssertionError("compile")),
                patch("decor2hl7.specification.tree.compile_tree", side_effect=AssertionError("compile")),
                patch("decor2hl7.specification.narrative.compile_narratives", side_effect=AssertionError("compile")),
            ):
                deployment = load_deployment(output)
                template = deployment.template
                self.assertEqual(
                    {path.relative_to(output).as_posix() for path in output.rglob("*") if path.is_file()},
                    {"input-definition.json", "template.json", "site.json", "sql/0000.sql"},
                )
                constraints = load_json(output / "input-definition.json")
                self.assertNotIn("mapping_sha256", constraints)
                self.assertEqual(deployment.release, constraints["specification"]["release"])
                self.assertEqual(deployment.transaction, constraints["specification"]["transaction"])
                self.assertEqual(set(deployment.model["fields"]), set(constraints["dataset"]))
                self.assertEqual(set(template.bindings.targets), set(load_json(output / "template.json")["slots"]))
                self.assertFalse(hasattr(template.tree, "cda"))
                self.assertNotIn("description", deployment.model["fields"]["note"])
                self.assertNotIn("provenance", template.bindings.targets["Document.note"])
                self.assertNotIn("provenance", template.tree.document[0]["children"][0])
                self.assertEqual(deployment.site["input"]["fields"], site_config["input"]["fields"])
                self.assertNotIn("database", deployment.site.get("source") or {})
                self.assertEqual((output / "sql/0000.sql").read_bytes(), source_sql)
                restored = data.ingest(snapshot, deployment.model, deployment.site)
                self.assertEqual(restored, records)
                actual = emit(restored[0], deployment.site,
                              binding_plan=template.bindings, tree_plan=template.tree,
                              narrative_plan=template.narratives)
                self.assertEqual(actual, expected)

    def test_compile_deployment_does_not_copy_connection_values(self) -> None:
        from decor2hl7.runtime.deployment import load_deployment

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root, compile=False)
            site = load_json(site_path)
            site["input"]["adapter"] = "odbc"
            site["transport"] = {"adapter": "http-post", "timeout": 17}
            write_json(site_path, site)
            write_json(root / "connections.json", {"source": {"dsn": "PRIVATE-DSN", "username": "PRIVATE-USER", "password": "PRIVATE-PASSWORD"},
                "transport": {"url": "https://example.invalid/PRIVATE-TOKEN", "headers": {"Authorization": "PRIVATE-HEADER"}}})
            # Explicit override includes SQL and mappings beside the site JSON.
            config = transaction_site_dir(root)
            path = config / "site.json"
            write_json(path, site)
            output = root / "deployment"
            from decor2hl7.specification.template import compile_template
            compile_template(root, root / "portable")
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(main([
                    "--root", str(root), "compile-deployment", "--site-config", str(path),
                    "--output", str(output),
                ]), 0)
            deployment = load_deployment(output)
            self.assertEqual(deployment.site["transport"], {"adapter": "http-post", "timeout": 17})
            self.assertEqual(deployment.site["input"]["adapter"], "odbc")
            for file in output.rglob("*"):
                if file.is_file():
                    self.assertNotIn(b"PRIVATE-", file.read_bytes())
            self.assertEqual(load_json(path), site)

    def test_deployment_requires_execution_products_not_an_inventory(self) -> None:
        from decor2hl7.runtime.deployment import load_deployment
        from decor2hl7.site.deployment import compile_deployment

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root, compile=False)
            output = root / "deployment"
            from decor2hl7.specification.template import compile_template
            compile_template(root, root / "portable")
            query = transaction_site_dir(root) / "cases.sql"
            sql = query.read_bytes()
            query.unlink()
            with self.assertRaisesRegex(ValueError, "query file does not exist"):
                compile_deployment(root, output)
            self.assertFalse(output.exists())
            query.write_bytes(sql)
            lock_path = transaction_mapping_dir(root) / "mapping-lock.json"
            lock = load_json(lock_path)
            write_json(lock_path, {**lock, "model_sha256": "wrong"})
            with self.assertRaisesRegex(ValueError, "model_sha256"):
                compile_template(root, root / "bad-portable")
            self.assertFalse((root / "bad-portable").exists())
            write_json(lock_path, lock)
            compile_deployment(root, output)
            self.assertFalse((output / "deployment.json").exists())
            target = output / "sql/0000.sql"
            target.write_bytes(sql + b" -- revised query")
            (output / "README.txt").write_text("Local notes")
            # No checksum or inventory check: the actual files are used.
            deployment = load_deployment(output)
            template_path = output / "template.json"
            template_path.write_bytes(template_path.read_bytes() + b"\n")
            self.assertEqual(load_deployment(output).execution_digest, deployment.execution_digest)
            constraints_path = output / "input-definition.json"
            constraints = load_json(constraints_path)
            altered = {**constraints, "dataset": {**constraints["dataset"], "meta": {"transaction_id": "wrong"}}}
            write_json(constraints_path, altered)
            with self.assertRaisesRegex(ValueError, "meta"):
                load_deployment(output)
            write_json(constraints_path, constraints)
            site_path = output / "site.json"
            site = load_json(site_path)
            site["input"]["sources"]["cases"]["path"] = "sql/../site.json"
            write_json(site_path, site)
            with self.assertRaisesRegex(ValueError, "relative file path"):
                load_deployment(output)
            site["input"]["sources"]["cases"]["path"] = "sql/0000.sql"
            write_json(site_path, site)
            target.unlink()
            with self.assertRaisesRegex(ValueError, "query file does not exist"):
                load_deployment(output)
            target.write_bytes(sql)
            template = load_json(template_path)
            del template["document"]["id"]
            write_json(template_path, template)
            with self.assertRaisesRegex(ValueError, "invalid prepared CDA template"):
                load_deployment(output)
            template_path.unlink()
            with self.assertRaisesRegex(FileNotFoundError, "template.json"):
                load_deployment(output)

    def test_runtime_restores_all_three_plans_once_for_multiple_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root)
            with sqlite3.connect(site_path.parent / "source.sqlite") as connection:
                connection.execute(
                    "INSERT INTO cases VALUES ('second', 'Second note', '2026-06-02T12:00:00+00:00')"
                )
            from decor2hl7.runtime.deployment import load_deployment
            with (
                patch("decor2hl7.runtime.configuration.load_deployment", wraps=load_deployment) as load,
                patch("decor2hl7.specification.bindings.compile_bindings", side_effect=AssertionError("compile")),
                patch("decor2hl7.specification.tree.compile_tree", side_effect=AssertionError("compile")),
                patch("decor2hl7.specification.narrative.compile_narratives", side_effect=AssertionError("compile")),
            ):
                status, output = self.run_source(root, send=False)
            self.assertEqual(status, 0, output)
            load.assert_called_once()
            documents = list(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.xml"))
            self.assertEqual(len(documents), 2)
            self.assertEqual(
                {ET.fromstring(path.read_bytes()).findtext("{urn:hl7-org:v3}text")
                 for path in documents},
                {"First note", "Second note"},
            )

    def test_transform_report_describes_actual_bindings_without_rerendering(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            snapshot = root / "input"
            snapshot.mkdir()
            (snapshot / "cases.csv").write_text("case_id,note\ncase,First note\n")
            args = ["--root", str(root), "transform", "--input", str(snapshot)]
            first = root / "transform.json"
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                self.assertEqual(runtime_main([*args, "--report", str(first)]), 0, output.getvalue())
            evidence = load_json(first)
            row, = evidence["records"]
            self.assertEqual(evidence["summary"]["emitted"], 1)
            self.assertEqual(row["status"], "emitted")
            self.assertEqual(row["present_fields"], ["note"])
            self.assertEqual(row["assigned_targets"], ["Document.note"])
            document = Path(row["document"])
            before = (document.read_bytes(), document.with_suffix(".json").read_bytes())
            with patch("decor2hl7.runtime.render.emit", side_effect=AssertionError("rerender")), redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                second = root / "second.json"
                self.assertEqual(runtime_main([*args, "--report", str(second)]), 0)
                self.assertEqual(runtime_main([*args, "--report", str(first)]), 2)
            reused, = load_json(second)["records"]
            self.assertEqual(reused["status"], "reused")
            self.assertNotIn("assigned_targets", reused)
            self.assertEqual((document.read_bytes(), document.with_suffix(".json").read_bytes()), before)
            self.assertEqual(state.load_state(root / "state")["documents"], {})

    def test_formal_dataset_validation_is_specification_only(self) -> None:
        from decor2hl7.specification.cli import main as spec_main

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root, compile=False)
            model_path = transaction_model_dir(root) / "model.json"
            model = load_json(model_path)
            model["fields"]["note"]["max_length"] = 2
            write_json(model_path, model)
            write_json(transaction_mapping_dir(root) / "mapping-lock.json", mapping_lock(
                selected_release(root), selected_transaction(root), model,
                load_json(transaction_model_dir(root) / "cda.json"),
                load_json(transaction_mapping_dir(root) / "cda-mapping.json"),
            ))
            self.compile(root)
            snapshot = root / "input"
            snapshot.mkdir()
            (snapshot / "cases.csv").write_text("case_id,note\ncase,First note\n")
            report = root / "report.json"
            args = ["--root", str(root)]
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(runtime_main([*args, "check-input", "--input", str(snapshot)]), 0)
                self.assertEqual(runtime_main([*args, "transform", "--input", str(snapshot), "--report", str(report)]), 0)
            output = StringIO()
            with redirect_stdout(output):
                self.assertEqual(spec_main([*args, "validate-dataset", str(report)]), 1)
            self.assertIn("longer than maximum length", output.getvalue())
            self.assertNotIn("max_length", load_json(root / "portable/input-definition.json")["dataset"]["note"])
            self.assertEqual(load_json(report)["records"][0]["status"], "emitted")
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(spec_main([*args, "validate-transformation", str(report)]), 1)
            from decor2hl7.runtime.cli import COMMANDS
            self.assertNotIn("validate-cda", {command.name for command in COMMANDS})

    def test_execution_products_determine_fingerprint_and_pending_identity(self) -> None:
        from datetime import date
        from decor2hl7 import __version__
        from decor2hl7.runtime import input as data
        from decor2hl7.site.configuration import load_site_bundle
        from decor2hl7.lib.io import json_digest
        from decor2hl7.runtime import source

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root, compile=False)
            transaction = dict(selected_transaction(root), name="Example", status="active")
            set_transaction(root, transaction)
            self.compile(root)
            site_config, _ = load_site_bundle(root, root / "portable")
            snapshot = root / "old-snapshot"
            old_source = source.extract(
                {**site_config, "source": load_json(root / "connections.json")["source"]}, transaction_site_dir(root), snapshot,
                since=date(2026, 1, 1), config_dir=root,
            )
            release = selected_release(root)
            record, = data.ingest(snapshot, load_json(transaction_model_dir(root) / "model.json"), site_config)
            context = {
                "decor2hl7": __version__,
                "release": {key: release.get(key) for key in ("key", "date")},
                "transaction": {key: transaction.get(key) for key in ("id", "effective_date")},
                "execution": json_digest({
                    "input_definition": load_json(root / "deployment/input-definition.json"),
                    "template": load_json(root / "deployment/template.json"),
                }),
                "site": json_digest({key: site_config.get(key, {}) for key in ("identifiers", "null_flavor", "values")}),
            }
            fingerprint = state.fingerprint(record, context)
            status, output = self.run_source(root, send=False)
            self.assertEqual(status, 0, output)
            document = next(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.xml"))
            sidecar = document.with_suffix(".json")
            info = load_json(sidecar)
            self.assertEqual(info["fingerprint"], fingerprint)
            for key in ("source_identity_sha256", "query_sha256"):
                self.assertEqual(info["source_snapshot"][key], old_source[key])
            before = (document.read_bytes(), sidecar.read_bytes())
            self.assertEqual(self.run_source(root, send=False)[0], 0)
            self.assertEqual((document.read_bytes(), sidecar.read_bytes()), before)
            self.assertEqual(self.run_source(root)[0], 0)
            self.assertEqual(self.run_source(root)[0], 0)
            self.assertEqual(len(state.load_state(root / "state")["documents"]), 1)
            # Changing the template is not an integrity failure; it is a
            # new document revision for the same unchanged source record.
            template_path = root / "deployment/template.json"
            template = load_json(template_path)
            template["expressions"][template["assignments"][0]["expression"]]["transform"] = {
                "type": "enum", "map": {"First note": "Revised binding"},
            }
            write_json(template_path, template)
            status, output = self.run_source(root)
            self.assertEqual(status, 0, output)
            revised = next(path for path in transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.xml") if path != document)
            self.assertIn("Revised binding", "".join(ET.parse(revised).getroot().itertext()))
            self.assertNotEqual(load_json(revised.with_suffix(".json"))["fingerprint"], fingerprint)
            self.assertEqual(load_json(revised.with_suffix(".json"))["document_version"], 2)

    def test_retry_after_publication_preserves_bytes_and_commits_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            with patch("decor2hl7.runtime.state.record_delivery", side_effect=RuntimeError("interrupted after publication")):
                status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            document = next(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.xml"))
            before = (document.read_bytes(), document.with_suffix(".json").read_bytes())
            self.assertEqual(state.load_state(root / "state")["documents"], {})
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(main(["--root", str(root), "run-source", "--since", "2026-01-01", "--dry-run"]), 0)
            self.assertEqual(state.load_state(root / "state")["documents"], {})
            status, output = self.run_source(root)
            self.assertEqual(status, 0, output)
            self.assertIn("already published", output)
            self.assertEqual((document.read_bytes(), document.with_suffix(".json").read_bytes()), before)
            self.assertEqual(len(state.load_state(root / "state")["documents"]), 1)
            status, output = self.run_source(root)
            self.assertEqual(status, 0, output)
            self.assertIn('"unchanged": 1', output)
            with sqlite3.connect(root / "state/state.sqlite") as connection:
                self.assertEqual(connection.execute("SELECT COUNT(*) FROM history").fetchone(), (1,))

    def test_pending_bytes_are_reused_before_delivery_and_tampering_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            self.assertEqual(self.run_source(root, send=False)[0], 0)
            document = next(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.xml"))
            original = document.with_suffix(".json").read_bytes()
            self.assertEqual(self.run_source(root, send=False)[0], 0)
            self.assertEqual(document.with_suffix(".json").read_bytes(), original)
            document.write_bytes(b"<tampered/>")
            status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            self.assertIn("checksum", output)
            self.assertFalse((root / "spool").exists())

    def test_published_revision_is_recovered_before_source_correction_is_rendered(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root)
            with patch("decor2hl7.runtime.state.record_delivery", side_effect=RuntimeError("interrupted")):
                self.assertEqual(self.run_source(root)[0], 2)
            with sqlite3.connect(site_path.parent / "source.sqlite") as connection:
                connection.execute("UPDATE cases SET note = 'Corrected note'")
            status, output = self.run_source(root)
            self.assertEqual(status, 0, output)
            self.assertIn('"recovered": 1', output)
            self.assertEqual(len(list(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*-v1.xml"))), 1)
            self.assertEqual(len(list(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*-v1.json"))), 1)
            delivered = state.load_state(root / "state")["documents"]["1.2.3::case"]
            self.assertEqual(delivered["document_version"], 2)
            self.assertEqual(len(list((root / "spool").glob("*/*"))), 2)
            with sqlite3.connect(root / "state/state.sqlite") as connection:
                self.assertEqual(connection.execute("SELECT document_version FROM history ORDER BY document_version").fetchall(), [(1,), (2,)])

    def test_status_and_send_skip_committed_archived_revisions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root)
            self.assertEqual(self.run_source(root)[0], 0)
            with sqlite3.connect(site_path.parent / "source.sqlite") as connection:
                connection.execute("UPDATE cases SET note = 'Corrected note'")
            self.assertEqual(self.run_source(root)[0], 0)
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                self.assertEqual(main(["--root", str(root), "status"]), 0)
            self.assertEqual(json.loads(output.getvalue())["pending_documents"], 0)
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(output), patch("decor2hl7.runtime.transport.send") as send:
                self.assertEqual(main(["--root", str(root), "send"]), 0)
            send.assert_not_called()
            self.assertEqual(json.loads(output.getvalue()), {"sent": 0, "failed": 0})
            self.assertEqual(len(list(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.xml"))), 2)

    def test_status_rejects_missing_current_pending_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            self.assertEqual(self.run_source(root, send=False)[0], 0)
            sidecar = next(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.json"))
            info = load_json(sidecar)
            del info["state_key"]
            write_json(sidecar, info)
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                self.assertEqual(main(["--root", str(root), "status"]), 2)
            self.assertIn("state_key", output.getvalue())

    def test_runtime_uses_local_connection_but_compiled_policy_and_sql(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root)
            isolated = root / "operational"
            isolated.mkdir()
            deployment = root / "deployment"
            shutil.copyfile(site_path.parent / "source.sqlite", isolated / "other.sqlite")
            with sqlite3.connect(isolated / "other.sqlite") as connection:
                connection.execute("UPDATE cases SET note = 'New datasource'")
            connection_path = isolated / "connections.json"
            write_json(connection_path, {
                "source": {"database": "other.sqlite"},
                "transport": {"directory": "spool"},
            })
            for name in ("model", "mapping", "site", "spec"):
                shutil.rmtree(root / name)
            output = StringIO()
            args = ["--root", str(isolated), "run-source", "--deployment", str(deployment),
                    "--connections", str(connection_path), "--since", "2026-01-01", "--send"]
            with redirect_stdout(output), redirect_stderr(output):
                self.assertEqual(runtime_main(args), 0, output.getvalue())
            document = next((isolated / "out/example-release/example").glob("*.xml"))
            self.assertIn("New datasource", "".join(ET.parse(document).getroot().itertext()))
            delivered = next(iter(state.load_state(isolated / "state")["documents"].values()))
            self.assertEqual(delivered["document_id"]["root"], "1.2.3.4")
            self.assertTrue((isolated / "spool").is_dir())
            self.assertFalse((isolated / "decor2hl7.json").exists())

    def test_compiled_adapter_and_immutable_output_boundaries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self.prepare(root)
            path = root / "connections.json"
            site = load_json(path)
            site["transport"] = {"adapter": "http-post", "url": "https://example.invalid"}
            write_json(path, site)
            with patch("decor2hl7.runtime.source.extract") as extract:
                status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            self.assertIn("unknown", output)
            extract.assert_not_called()
            site["transport"] = {"directory": "deployment/spool"}
            write_json(path, site)
            status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            self.assertIn("outside the compiled deployment", output)
            self.assertFalse((root / "deployment/spool").exists())
            site["transport"]["directory"] = "spool"
            write_json(path, site)
            output_buffer = StringIO()
            with redirect_stdout(output_buffer), redirect_stderr(output_buffer):
                self.assertEqual(runtime_main(["--root", str(root), "extract-source", "--output",
                                               str(root / "deployment/snapshot")]), 2)
            self.assertIn("outside the compiled deployment", output_buffer.getvalue())
            self.assertFalse((root / "deployment/snapshot").exists())

    def test_source_switch_and_query_change_have_independent_watermarks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root, compile=False)
            site = load_json(site_path)
            site["input"]["extraction"]["require_snapshot_advance"] = True
            write_json(site_path, site)
            self.compile(root)
            status, output = self.run_source(root)
            self.assertEqual(status, 0, output)
            shutil.copy(site_path.parent / "source.sqlite", site_path.parent / "other.sqlite")
            with sqlite3.connect(site_path.parent / "other.sqlite") as connection:
                connection.execute("UPDATE cases SET written_at = '2026-05-01T12:00:00+00:00'")
            local = load_json(root / "connections.json")
            local["source"]["database"] = str((site_path.parent / "other.sqlite").relative_to(root))
            write_json(root / "connections.json", local)
            status, output = self.run_source(root)
            self.assertEqual(status, 0, output)
            status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            self.assertIn("has not advanced", output)
            query = transaction_site_dir(root) / "cases.sql"
            query.write_text(query.read_text() + " -- revised query")
            status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            revised = root / "revised"
            self.compile(root, revised)
            status, output = self.run_source(root, deployment=revised)
            self.assertEqual(status, 0, output)
            streams = {run["source_stream"] for run in state.recent_runs(root / "state")}
            self.assertEqual(len(streams), 3)
            # A different transaction must not inherit even the same source's watermark.
            for directory in (transaction_model_dir(root), transaction_mapping_dir(root), transaction_site_dir(root)):
                shutil.copytree(directory, directory.with_name("other-example"))
            set_transaction(root, {"key": "other-example", "id": "1.2.99", "effective_date": "2024-01-01T00:00:00"})
            write_json(transaction_mapping_dir(root) / "mapping-lock.json", mapping_lock(
                selected_release(root), selected_transaction(root),
                load_json(transaction_model_dir(root) / "model.json"),
                load_json(transaction_model_dir(root) / "cda.json"), {},
            ))
            other = root / "other-deployment"
            from decor2hl7.specification.template import compile_template
            from decor2hl7.site.deployment import compile_deployment
            compile_template(root, root / "other-portable")
            compile_deployment(root, other, portable_override=root / "other-portable")
            status, output = self.run_source(root, send=False, deployment=other)
            self.assertEqual(status, 0, output)

    def test_deployment_admission_precedes_extraction_and_handover(self) -> None:
        for missing in (True, False):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.prepare(root, compile=not missing)
                if not missing:
                    (root / "deployment/sql/0000.sql").unlink()
                with patch("decor2hl7.runtime.source.extract") as extract:
                    status, output = self.run_source(root)
                self.assertEqual(status, 2, output)
                self.assertIn("input-definition.json" if missing else "query file does not exist", output)
                extract.assert_not_called()
                with patch("decor2hl7.runtime.transport.send") as send, redirect_stderr(StringIO()):
                    self.assertEqual(runtime_main(["--root", str(root), "send"]), 2)
                send.assert_not_called()

    def test_send_rejects_a_stale_artifact_before_transport_io(self) -> None:
        from decor2hl7.runtime.execution import _send_paths
        from decor2hl7.runtime.configuration import admit_deployment
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            self.assertEqual(self.run_source(root, send=False)[0], 0)
            document = next(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.xml"))
            info = load_json(document.with_suffix(".json"))
            state.record_delivery(root / "state", key=info["state_key"], digest="different", document_version=1, file="other.xml", spec_version="example-release", document_id=info["document_id"], set_id=info["set_id"])
            with patch("decor2hl7.runtime.transport.send") as send, redirect_stderr(StringIO()):
                self.assertEqual(_send_paths(root, admit_deployment(root), [document]), (0, 1))
            send.assert_not_called()

    def test_missing_current_sidecar_fields_are_rejected(self) -> None:
        for key in ("state_key", "document_id", "set_id", "previous_document", "prepared_at", "payload_sha256"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.prepare(root)
                self.assertEqual(self.run_source(root, send=False)[0], 0)
                sidecar = next(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.json"))
                value = load_json(sidecar)
                del value[key]
                write_json(sidecar, value)
                status, output = self.run_source(root)
                self.assertEqual(status, 2, output)
                self.assertFalse((root / "spool").exists())
                self.assertEqual(state.load_state(root / "state")["documents"], {})

    def test_naive_pending_timestamp_has_a_timezone_diagnostic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            self.assertEqual(self.run_source(root, send=False)[0], 0)
            sidecar = next(transaction_out_dir(root, selected_release(root), selected_transaction(root)).glob("*.json"))
            value = load_json(sidecar)
            value["prepared_at"] = "2026-06-01T12:00:00"
            write_json(sidecar, value)
            status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            self.assertIn("timezone", output)
            self.assertFalse((root / "spool").exists())

    def test_transport_options_fail_before_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = self.prepare(root)
            path = root / "connections.json"
            site = load_json(path)
            site["transport"]["typo"] = True
            write_json(path, site)
            with patch("decor2hl7.runtime.source.extract") as extract:
                status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            self.assertIn("unknown", output)
            extract.assert_not_called()

    def test_all_committed_revision_artifacts_survive_corrections_and_absence(self) -> None:
        from decor2hl7.runtime.execution import _prune_absent_pending
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site = self.prepare(root)
            for note in ("First", "Second", "Third"):
                with sqlite3.connect(site.parent / "source.sqlite") as connection:
                    connection.execute("UPDATE cases SET note = ?", (note,))
                status, output = self.run_source(root)
                self.assertEqual(status, 0, output)
            out = transaction_out_dir(root, selected_release(root), selected_transaction(root))
            self.assertEqual(len(list(out.glob("*.xml"))), 3)
            self.assertEqual(_prune_absent_pending(out, set(), root / "state"), 0)
            with sqlite3.connect(root / "state/state.sqlite") as connection:
                for (filename,) in connection.execute("SELECT file FROM history"):
                    self.assertTrue(Path(filename).is_file())
                    self.assertTrue(Path(filename).with_suffix(".json").is_file())


if __name__ == "__main__":
    unittest.main()

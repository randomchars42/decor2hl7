from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import shutil
import json
import sqlite3
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest.mock import patch

from decor2hl7.runtime import state
from decor2hl7.runtime.cli import main as runtime_main
from decor2hl7.lib.io import load_json, write_json


def out_dir(root: Path) -> Path:
    return root / "out/example-release/example"


class RuntimeRecoveryTests(unittest.TestCase):
    def prepare(self, root: Path, *, portable: bool = True) -> Path:
        # A small canonical deployment fixture, independent of the setup stages.
        if portable:
            shutil.copytree(Path(__file__).parent / "fixtures/portable", root / "portable")
        shutil.copytree(Path(__file__).parent / "fixtures/site", root / "site")
        write_json(root / "config.json", {"template_dir": "portable", "site_config": "site/site.json",
                                         "connections": "connections.json", "runtime_dir": "."})
        source = root / "source"
        source.mkdir()
        write_json(root / "connections.json", {
            "source": {"database": "source/source.sqlite"},
            "transport": {"directory": "spool"},
        })
        database = source / "source.sqlite"
        with sqlite3.connect(database) as connection:
            connection.execute("CREATE TABLE cases (case_id TEXT, note TEXT, written_at TEXT)")
            connection.execute("INSERT INTO cases VALUES ('case', 'First note', '2026-06-01T12:00:00+00:00')")
        return database

    def run_source(self, root: Path, *, send: bool = True, portable: Path | None = None, site_config: Path | None = None) -> tuple[int, str]:
        output = StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            status = runtime_main(["run-source", "--config", str(root / "config.json"), "--since", "2026-01-01", *(["--template-dir", str(portable)] if portable else []), *(["--site-config", str(site_config)] if site_config else []), *(["--send"] if send else [])])
        return status, output.getvalue()

    def test_runtime_restores_all_three_plans_once_for_multiple_records(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root)
            with sqlite3.connect(site_path.parent / "source.sqlite") as connection:
                connection.execute(
                    "INSERT INTO cases VALUES ('second', 'Second note', '2026-06-02T12:00:00+00:00')"
                )
            from decor2hl7.runtime.configuration import load_execution
            from decor2hl7.runtime import template
            with (
                patch("decor2hl7.runtime.execution.load_execution", wraps=load_execution) as load,
                patch.object(template, "read_tree", wraps=template.read_tree) as tree,
                patch.object(template, "read_bindings", wraps=template.read_bindings) as bindings,
                patch.object(template, "read_narratives", wraps=template.read_narratives) as narratives,
            ):
                status, output = self.run_source(root, send=False)
            self.assertEqual(status, 0, output)
            for prepare in (load, tree, bindings, narratives):
                prepare.assert_called_once()
            documents = list(out_dir(root).glob("*.xml"))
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
            args = ["transform", "--config", str(root / "config.json"), "--input", str(snapshot)]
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

    def test_retry_after_publication_preserves_bytes_and_commits_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            with patch("decor2hl7.runtime.state.record_delivery", side_effect=RuntimeError("interrupted after publication")):
                status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            document = next(out_dir(root).glob("*.xml"))
            before = (document.read_bytes(), document.with_suffix(".json").read_bytes())
            self.assertEqual(state.load_state(root / "state")["documents"], {})
            with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                self.assertEqual(runtime_main(["run-source", "--config", str(root / "config.json"), "--since", "2026-01-01", "--dry-run"]), 0)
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
            document = next(out_dir(root).glob("*.xml"))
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
            self.assertEqual(len(list(out_dir(root).glob("*-v1.xml"))), 1)
            self.assertEqual(len(list(out_dir(root).glob("*-v1.json"))), 1)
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
                self.assertEqual(runtime_main(["status", "--config", str(root / "config.json")]), 0)
            self.assertEqual(json.loads(output.getvalue())["pending_documents"], 0)
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(output), patch("decor2hl7.runtime.transport.send") as send:
                self.assertEqual(runtime_main(["send", "--config", str(root / "config.json")]), 0)
            send.assert_not_called()
            self.assertEqual(json.loads(output.getvalue()), {"sent": 0, "failed": 0})
            self.assertEqual(len(list(out_dir(root).glob("*.xml"))), 2)

    def test_status_rejects_missing_current_pending_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            self.assertEqual(self.run_source(root, send=False)[0], 0)
            sidecar = next(out_dir(root).glob("*.json"))
            info = load_json(sidecar)
            del info["state_key"]
            write_json(sidecar, info)
            output = StringIO()
            with redirect_stdout(output), redirect_stderr(output):
                self.assertEqual(runtime_main(["status", "--config", str(root / "config.json")]), 2)
            self.assertIn("state_key", output.getvalue())

    def test_runtime_uses_local_connection_but_compiled_policy_and_sql(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root)
            isolated = root / "operational"
            isolated.mkdir()
            portable = root / "portable"
            shutil.copyfile(site_path.parent / "source.sqlite", isolated / "other.sqlite")
            with sqlite3.connect(isolated / "other.sqlite") as connection:
                connection.execute("UPDATE cases SET note = 'New datasource'")
            connection_path = isolated / "connections.json"
            write_json(connection_path, {
                "source": {"database": "other.sqlite"},
                "transport": {"directory": "spool"},
            })
            output = StringIO()
            args = ["run-source", "--runtime-dir", str(isolated), "--template-dir", str(portable), "--site-config", str(root / "site/site.json"),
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
            self.prepare(root)
            path = root / "connections.json"
            site = load_json(path)
            site["transport"] = {"adapter": "http-post", "url": "https://example.invalid"}
            write_json(path, site)
            with patch("decor2hl7.runtime.source.extract") as extract:
                status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            self.assertIn("unknown", output)
            extract.assert_not_called()
            site["transport"] = {"directory": "portable/spool"}
            write_json(path, site)
            status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            self.assertIn("outside the compiled artifacts", output)
            self.assertFalse((root / "portable/spool").exists())
            site["transport"]["directory"] = "spool"
            write_json(path, site)
            output_buffer = StringIO()
            with redirect_stdout(output_buffer), redirect_stderr(output_buffer):
                self.assertEqual(runtime_main(["extract-source", "--config", str(root / "config.json"), "--output",
                                               str(root / "portable/snapshot")]), 2)
            self.assertIn("outside the compiled artifacts", output_buffer.getvalue())
            self.assertFalse((root / "portable/snapshot").exists())

    def test_source_switch_and_query_change_have_independent_watermarks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            site_path = self.prepare(root)
            config = root / "site/site.json"
            site = load_json(config)
            site["input"]["extraction"]["require_snapshot_advance"] = True
            write_json(config, site)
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
            status, output = self.run_source(root)
            self.assertEqual(status, 2, output)
            revised = root / "revised"
            shutil.copytree(root / "site", revised)
            query = revised / "sql/cases.sql"
            query.write_text(query.read_text() + " -- revised query")
            status, output = self.run_source(root, site_config=revised / "site.json")
            self.assertEqual(status, 0, output)
            streams = {run["source_stream"] for run in state.recent_runs(root / "state")}
            self.assertEqual(len(streams), 3)
            # A different transaction must not inherit even the same source's watermark.
            other = root / "other-deployment"
            shutil.copytree(root / "portable", other)
            definition_path = other / "input-definition.json"
            definition = load_json(definition_path)
            definition["specification"]["transaction"] = {
                "key": "other-example", "id": "1.2.99", "effective_date": "2024-01-01T00:00:00",
            }
            write_json(definition_path, definition)
            status, output = self.run_source(root, send=False, portable=other, site_config=revised / "site.json")
            self.assertEqual(status, 0, output)

    def test_deployment_admission_precedes_extraction_and_handover(self) -> None:
        for missing in (True, False):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.prepare(root, portable=not missing)
                if not missing:
                    (root / "site/sql/cases.sql").unlink()
                with patch("decor2hl7.runtime.source.extract") as extract:
                    status, output = self.run_source(root)
                self.assertEqual(status, 2, output)
                self.assertIn("input-definition.json" if missing else "query file does not exist", output)
                extract.assert_not_called()
                with patch("decor2hl7.runtime.transport.send") as send, redirect_stderr(StringIO()):
                    self.assertEqual(runtime_main(["send", "--config", str(root / "config.json")]), 2 if missing else 0)
                send.assert_not_called()

    def test_send_rejects_a_stale_artifact_before_transport_io(self) -> None:
        from decor2hl7.runtime.execution import _send_paths
        from decor2hl7.runtime.configuration import delivery_settings
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.prepare(root)
            self.assertEqual(self.run_source(root, send=False)[0], 0)
            document = next(out_dir(root).glob("*.xml"))
            info = load_json(document.with_suffix(".json"))
            state.record_delivery(root / "state", key=info["state_key"], digest="different", document_version=1, file="other.xml", spec_version="example-release", document_id=info["document_id"], set_id=info["set_id"])
            with patch("decor2hl7.runtime.transport.send") as send, redirect_stderr(StringIO()):
                self.assertEqual(_send_paths(root, *delivery_settings(root / "portable/input-definition.json", root / "site/site.json", root / "connections.json"), [document]), (0, 1))
            send.assert_not_called()

    def test_missing_current_sidecar_fields_are_rejected(self) -> None:
        for key in ("state_key", "document_id", "set_id", "previous_document", "prepared_at", "payload_sha256"):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                self.prepare(root)
                self.assertEqual(self.run_source(root, send=False)[0], 0)
                sidecar = next(out_dir(root).glob("*.json"))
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
            sidecar = next(out_dir(root).glob("*.json"))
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
            self.prepare(root)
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
            out = out_dir(root)
            self.assertEqual(len(list(out.glob("*.xml"))), 3)
            self.assertEqual(_prune_absent_pending(out, set(), root / "state"), 0)
            with sqlite3.connect(root / "state/state.sqlite") as connection:
                for (filename,) in connection.execute("SELECT file FROM history"):
                    self.assertTrue(Path(filename).is_file())
                    self.assertTrue(Path(filename).with_suffix(".json").is_file())

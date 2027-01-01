from __future__ import annotations

import json
import os
import hashlib
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import shutil
import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, cast
from unittest.mock import patch

from decor2hl7.specification.compile.parity import declared_endpoint_parity
from decor2hl7.specification.mapping import analysis as mapping_compiler
from decor2hl7.specification.compile.artifacts import compiler_inputs, selected_closure_templates
from decor2hl7.specification.mapping.analysis import mapping_field_delta
from decor2hl7.specification.compile.schematron import read_datatype_cooccurrences
from decor2hl7.specification.cooccurrence import unavoidable_targets_problems
from decor2hl7.lib.io import json_digest
from decor2hl7.specification.contracts import cda_target_name, mapping_rules


REFERENCE_RELEASE = "2026.1.2"
REFERENCE_TRANSACTION = "notaufnahmeregister--60"
# The reviewed terminology residue. The reference referral-actions value set cannot
# be expanded while its intension code system stays waived (`DEC-004`,
# `DEC-012`). Missing SPEC editor prototypes are reported separately and do not
# degrade executable closure (`DEC-037`).
ALLOWED_BUILD_DEGRADED = {
    "valueset:1.2.276.0.76.11.53",
    "codesystem:1.2.276.0.76.3.1.195.5.53@2019-12-30T00:00:00",
}
MAX_GENERATION_MESSAGES = 0
MAX_SELECTED_GENERATION_ERRORS = 0
MAX_CRAWL_DEGRADED = 2
MAX_UNAVAILABLE_ARTIFACTS = 1
EXPECTED_UNRESOLVED_TEMPLATES = 0
EXPECTED_UNRESOLVED_PROTOTYPES = 6
ASSEMBLED_SHA256 = "deb0b22a7ec2b53c1d4af8f73f9e023abe8316539e242624677b1b509e11fc0b"
SCHEMATRON_SHA256 = "517ba6a4dc62ea02de3d71946ea38520b3073528264872de75229c269f224e55"


class ReferenceClosureTests(unittest.TestCase):
    """Fail-closed regression guards for the companion reference workspace."""

    workspace: Path
    model_dir: Path

    @classmethod
    def setUpClass(cls) -> None:
        project_root = Path(__file__).resolve().parents[3]
        cls.workspace = Path(os.environ.get(
            "DECOR2HL7_REFERENCE_WORKSPACE", str(project_root / "test-workplace"),
        )).resolve()
        cls.model_dir = (
            cls.workspace / "model" / REFERENCE_RELEASE / REFERENCE_TRANSACTION
        )
        required = [
            cls.workspace / "decor2hl7.json",
            cls.model_dir / "build-diagnostics.json",
            cls.model_dir / "cda.json",
            cls.model_dir / "mapping-audit.json",
            cls.model_dir / "cda-mapping.proposed.json",
            cls.model_dir / "model.json",
            cls.model_dir / "conformance-validation" / "cda-template.xsl",
            cls.model_dir / "conformance-validation" / "validator-manifest.json",
        ]
        missing = [str(path) for path in required if not path.is_file()]
        if missing:
            raise RuntimeError(
                "required companion reference workspace is unavailable: "
                + ", ".join(missing)
            )
        selection = cls._load(cls.workspace / "decor2hl7.json")
        if (
            selection.get("release", {}).get("key") != REFERENCE_RELEASE
            or selection.get("transaction", {}).get("key")
            != REFERENCE_TRANSACTION
        ):
            raise RuntimeError(
                "local companion workspace has a different selected release/transaction"
            )

    def test_canonical_handoff_preserves_reviewed_execution_rules(self) -> None:
        from decor2hl7.lib.template import PreparedTemplate
        from decor2hl7.lib.handoff import dataset_index
        from decor2hl7.specification.bindings import compile_bindings, site_requirement_targets
        from decor2hl7.specification.bundle import admit_mapping
        from decor2hl7.specification.execution_projection import project_template
        from decor2hl7.specification.handoff import compile_handoff
        from decor2hl7.specification.narrative import compile_narratives
        from decor2hl7.specification.tree import compile_tree

        selection = self._load(self.workspace / "decor2hl7.json")
        release, transaction = selection["release"], selection["transaction"]
        model = self._load(self.model_dir / "model.json")
        cda = self._load(self.model_dir / "cda.json")
        mapping_path = self.workspace / "mapping" / release["key"] / transaction["key"] / "cda-mapping.json"
        mapping = self._load(mapping_path)
        admit_mapping(mapping_path, release, transaction, model, cda)
        definition, template = compile_handoff(release, transaction, model, cda, mapping)
        dataset, repeats = dataset_index(definition)
        self.assertEqual(set(dataset), set(model["fields"]) | set(model["groups"]))
        for name, field in model["fields"].items():
            self.assertEqual(dataset[name]["occurs"], [field["min"], field["max"]])
            self.assertEqual(repeats[name], tuple(field.get("repeat_chain", [])))
            self.assertEqual(dataset[name]["type"], field["type"])

        requirements = {name: channel for channel in ("values", "fallback_if_active")
                        for name in site_requirement_targets(cda, mapping, channels={channel})}
        self.assertEqual(set(definition["site_values"]), set(requirements))
        projected = project_template(PreparedTemplate(
            compile_bindings(model, cda, mapping), compile_tree(cda),
            compile_narratives(model, cda, mapping),
        ), requirements)

        def expression(key: str) -> tuple[str, Any]:
            row = template["expressions"][key]
            return row["field"], row.get("transform") or {"type": "identity"}

        self.assertEqual(
            [(rule["slot"], *expression(rule["expression"]), rule["mode"], rule.get("guard", ""))
             for rule in template["assignments"]],
            [(rule.name, field.path, rule.transform or {"type": "identity"}, rule.mode or "assign", rule.active_if)
             for field in projected.bindings.fields for rule in field.rules],
        )
        structures = {rule["id"]: rule for rule in template["structures"]}
        self.assertEqual({rule["type"] for rule in structures.values()},
                         {"for_each", "coalesce", "concatenate", "compose_coded", "repeat_by_discriminator"})
        for structure in projected.bindings.structures:
            entry = structures[structure.rule_id]
            self.assertEqual(entry["slot"], structure.target_name)
            self.assertEqual(entry["type"], structure.kind)
            if structure.kind == "repeat_by_discriminator":
                self.assertEqual(entry["depth"], structure.repeat_depth)
                self.assertEqual([branch["constants"] for branch in entry["branches"]], list(structure.branch_constants))
                sources = [branch["expression"] for branch in entry["branches"]]
            else:
                sources = entry["sources"]
                self.assertEqual(entry["options"], structure.rule)
            self.assertEqual([expression(key) for key in sources],
                             [(source.path, source.transform or {"type": "identity"}) for source in structure.sources])

        nodes: dict[str, Any] = {}
        placements: dict[str, list[str]] = {}

        def visit(node: dict[str, Any]) -> None:
            nodes[node["id"]] = node
            for name in node.get("slots", []):
                placements.setdefault(name, []).append(node["id"])
            for child in node.get("attributes", []) + node.get("children", []):
                visit(child)

        def location(parts: tuple[int, ...]) -> str:
            return ".".join(map(str, parts))

        visit(template["document"])
        self.assertEqual(set(template["slots"]), set(projected.bindings.targets))
        self.assertEqual(set(placements), set(projected.tree.target_locations))
        for name, locations in projected.tree.target_locations.items():
            expected = {location(parts) for parts in locations}
            # Projection discards unused optional expansions. Old shared
            # representation-only slots may still list their former locations.
            if expected - nodes.keys():
                self.assertFalse(projected.bindings.targets[name].get("writable"))
            self.assertEqual(set(placements[name]), expected & nodes.keys())
        for parts, node in projected.tree.nodes.items():
            actual = nodes[location(parts)]
            self.assertEqual([child["id"] for child in actual.get("children", [])],
                             [location((*parts, index)) for index, _ in node.ordered_children])
            self.assertEqual(actual.get("qname", actual["name"]), node.qname)
            self.assertEqual(actual.get("fixed_attributes", {}), dict(node.fixed_attributes))
            self.assertEqual(actual.get("fixed_code"), node.fixed_code)
        self.assertEqual(template["defaults"], projected.bindings.target_defaults)
        self.assertEqual(template["null_flavor"], projected.bindings.required_null_flavor)
        self.assertEqual(
            [(expression(source["expression"]), source["section"], source["target_name"], source["label"], source["coalesce"])
             for source in template["narratives"]["sources"]],
            [((source.source, source.transform or {"type": "identity"}),
              projected.narratives.sections[source.section_id].narrative_target,
              source.target_name, source.label, source.coalesce)
             for source in projected.narratives.sources],
        )
        for name, (policy, coalesce_sources) in projected.narratives.coalesces.items():
            self.assertEqual(structures[name]["options"].get("policy", "equal_or_error"), policy)
            self.assertEqual([expression(key) for key in structures[name]["sources"]],
                             [(source.path, source.transform or {"type": "identity"}) for source in coalesce_sources])

        # Test executable equivalence too, not just representability. Use the
        # exact authored normalized cases and one deterministic generation time.
        from datetime import datetime, timezone
        from decor2hl7.runtime.render import emit
        from decor2hl7.runtime.template import read_template
        from decor2hl7.specification.mapping.fixtures import synthetic_site
        from decor2hl7.specification.scenario import packaged_scenario

        restored = read_template(definition, template)
        scenario_dir = packaged_scenario(release["key"], transaction["key"], "valid-reference-cases")
        scenario = self._load(scenario_dir / "scenario.json")
        records = self._load(scenario_dir / "records.json")["records"]
        site = synthetic_site(release, cda, mapping)
        site["cda"].update(scenario.get("site", {}).get("cda", {}))

        def execute(record: dict[str, Any], plan: PreparedTemplate) -> tuple[Any, set[str], dict[str, Any]]:
            assigned: set[str] = set()
            evidence: dict[str, Any] = {}
            with patch("decor2hl7.runtime.render.datetime", wraps=datetime) as clock:
                clock.now.return_value = datetime(2026, 1, 1, tzinfo=timezone.utc)
                result = emit(record, site, binding_plan=plan.bindings, tree_plan=plan.tree,
                              narrative_plan=plan.narratives, assigned_targets=assigned,
                              validation_evidence=evidence)
            return result, assigned, evidence

        for record in records:
            with self.subTest(case=record["key"]):
                self.assertEqual(execute(record, projected), execute(record, restored))

    def test_native_sqlite_runs_reference_cases_and_replacement_lineage(self) -> None:
        from decor2hl7.runtime.cli import main
        from decor2hl7.runtime import state
        from decor2hl7.integration.setup import setup_integration_test
        from decor2hl7.lib.io import load_json
        from decor2hl7.lib.paths import release_site_dir, transaction_out_dir

        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "integration"
            evidence = setup_integration_test(self.workspace, output_dir)
            # An installed setup must remain runnable after relocation, with
            # no symlinks or dependence on the auxiliary test workspaces.
            relocated = Path(tmp) / "relocated"
            output_dir.rename(relocated)
            self.assertFalse(any(path.is_symlink() for path in relocated.rglob("*")))
            root = relocated / "workspace"
            release, transaction = evidence["release"], evidence["transaction"]
            bundle = root / "site" / REFERENCE_RELEASE / REFERENCE_TRANSACTION
            output = StringIO()

            def run(*arguments: str) -> None:
                with redirect_stdout(output), redirect_stderr(output), patch.dict(sys.modules, {"pyodbc": None}):
                    result = main(["--root", str(root), *arguments, *(["--site-config", str(root / "connections.json")] if (root / "connections.json").exists() else [])])
                report = root / "validation.md"
                detail = report.read_text(encoding="utf-8") if report.exists() else ""
                self.assertEqual(result, 0, output.getvalue() + detail)

            run("check-deployment")
            # Compare both ingestion paths against the independent mapping-only records.
            expected = load_json(relocated / "scenario/records.json")["records"]
            snapshot = relocated / "normalized-source"
            run("extract-source", "--output", str(snapshot), "--since", "2026-01-01")
            for label, inputs in (("sqlite", snapshot), ("csv", relocated / "fixture/input")):
                report = relocated / f"{label}-normalized.json"
                run("check-input", "--input", str(inputs), "--report", str(report))
                actual = [row["normalized"] for row in load_json(report)["records"]]
                self.assertEqual(actual, expected, label)
            self.assertFalse((root / "out").exists())
            run("run-source", "--since", "2026-01-01", "--dry-run")
            self.assertEqual(state.load_state(root / "state")["documents"], {})
            out_dir = transaction_out_dir(root, release, transaction)
            self.assertFalse(out_dir.exists())
            run("run-source", "--since", "2026-01-01", "--send")
            delivered = state.load_state(root / "state")["documents"]
            expected_cases = evidence["cases"]
            self.assertEqual({item["set_id"]["extension"] for item in delivered.values()}, set(expected_cases))
            self.assertTrue(all(item["document_version"] == 1 and item["status"] == "published" for item in delivered.values()))
            # Execute only compiled products; no selected setup workspace,
            # review files or original SQL are required after compilation.
            import shutil
            connection_path = release_site_dir(root, release) / "site.json"
            local = load_json(connection_path)
            from decor2hl7.lib.io import write_json
            local["source"]["database"] = str(relocated / "input/source.sqlite")
            write_json(root / "connections.json", local)
            for name in ("model", "mapping", "spec", "site", "config"):
                directory = root / name
                if directory.exists():
                    shutil.rmtree(directory)
            (root / "decor2hl7.json").unlink()

            ns = {"h": "urn:hl7-org:v3"}
            for path in out_dir.glob("*.xml"):
                document = ET.parse(path)
                for participant in document.findall("h:participant", ns):
                    template = participant.find("h:templateId", ns)
                    assert template is not None
                    if template.get("root") == "1.2.276.0.76.3.1.195.10.4":
                        self.assertIsNone(participant.find("h:associatedEntity/h:id", ns))
                    elif template.get("root") == "1.2.276.0.76.10.2022":
                        self.assertIsNotNone(participant.find("h:associatedEntity/h:id", ns))
                        self.assertIsNone(participant.find("h:associatedEntity/h:code/h:originalText", ns))
                for observation in document.findall(".//h:observation", ns):
                    template = observation.find("h:templateId", ns)
                    if template is not None and template.get("root") in {
                        "1.2.276.0.76.3.1.195.10.29", "1.2.276.0.76.10.4073",
                    }:
                        value = observation.find("h:value", ns)
                        assert value is not None
                        self.assertIsNotNone(value.get("code"))
                        self.assertIsNone(value.find("h:originalText", ns))
                for code in document.findall(".//h:manufacturedMaterial/h:code", ns):
                    if code.get("code"):
                        self.assertIsNone(code.find("h:originalText", ns))
                template_ids = {
                    item.get("root")
                    for item in document.findall(".//h:templateId", ns)
                }
                for suffix in ("85", "86", "87"):
                    self.assertNotIn(
                        "1.2.276.0.76.3.1.195.10." + suffix, template_ids,
                    )
                for suffix in ("75", "76", "77"):
                    self.assertIn(
                        "1.2.276.0.76.3.1.195.10." + suffix, template_ids,
                    )
                addenda = [
                    section for section in document.findall(".//h:section", ns)
                    if any(
                        item.get("root") == "1.2.276.0.76.3.1.195.10.73"
                        for item in section.findall("h:templateId", ns)
                    )
                ]
                self.assertEqual(len(addenda), 1)
                narrative = addenda[0].find("h:text", ns)
                assert narrative is not None
                cells = [
                    "".join(cell.itertext())
                    for cell in narrative.findall(".//h:td", ns)
                ]
                for expected in (
                    "Zeit bis zum Export", "180 Stunden",
                    "Name des EDIS", "decor2hl7 Referenz-EDIS",
                    "Version des EDIS", "2026.1",
                ):
                    self.assertEqual(cells.count(expected), 1, cells)
            run("run-source", "--since", "2026-01-01", "--send")
            self.assertEqual(state.load_state(root / "state")["documents"], delivered)
            self.assertEqual(len(list((root / "spool").rglob("*.xml"))), len(expected_cases))
            with sqlite3.connect(relocated / "input/source.sqlite") as connection:
                connection.execute(
                    'UPDATE cases SET "notfallanamnese.notfallanamnese_des_patienten" = ? WHERE case_id = ?',
                    ("Synthetic corrected history.", expected_cases[0]),
                )
            run("run-source", "--since", "2026-01-01", "--send")
            corrected = state.load_state(root / "state")["documents"]
            changed = [item for item in corrected.values() if item["document_version"] == 2]
            self.assertEqual(len(changed), 1)
            self.assertEqual(changed[0]["set_id"]["extension"], expected_cases[0])
            ns = {"h": "urn:hl7-org:v3"}
            xml = ET.parse(changed[0]["file"]).getroot()
            previous_id = xml.find("h:relatedDocument/h:parentDocument/h:id", ns)
            self.assertIsNotNone(previous_id)
            assert previous_id is not None
            self.assertEqual(previous_id.get("extension"), expected_cases[0] + "-1")
            sidecar = load_json(Path(changed[0]["file"]).with_suffix(".json"))
            self.assertEqual(sidecar["source_snapshot"]["adapter"], "sqlite")
            documents = sorted(out_dir.glob("*.xml"))
            from decor2hl7.specification.mapping.fixtures import _stage_cli
            validation = _stage_cli(
                "specification", self.workspace, "en", "validate-cda",
                *(str(path) for path in documents), "--report", str(root / "validation"),
            )
            self.assertEqual(validation.returncode, 0, validation.stdout + validation.stderr)

    def test_compiler_covers_every_declared_ig_endpoint(self) -> None:
        cda = self._load(self.model_dir / "cda.json")
        release_dir = self.workspace / "spec" / REFERENCE_RELEASE
        transaction_dir = (
            release_dir / "transactions" / REFERENCE_TRANSACTION
        )
        inputs = compiler_inputs(release_dir, transaction_dir)
        parity = declared_endpoint_parity(
            inputs["templates"], cda, selected_closure_templates(cda)
        )
        self.assertEqual(parity["declared"], 1525)
        # Six template-context attributes are executable endpoints and remain
        # attached to their owning elements instead of being flattened away.
        self.assertEqual(parity["compiled"], 1510)
        self.assertEqual(parity["declared_only"], 18)
        self.assertEqual(len(parity["fixed_structural_attributes"]), 18)
        self.assertEqual(len(parity["reviewed_branch_replacements"]), 0)
        self.assertEqual(parity["unexpected_missing"], [])

    def test_unmapped_fields_have_reproducible_possible_targets(self) -> None:
        model = self._load(self.model_dir / "model.json")
        cda = self._load(self.model_dir / "cda.json")
        audit = self._load(self.model_dir / "mapping-audit.json")
        proposal = self._load(self.model_dir / "cda-mapping.proposed.json")
        claimed_by, occurrence_claims = mapping_compiler._mapping_target_claims(
            proposal["fields"], cda
        )
        inventories: dict[str, dict[str, Any]] = {}
        for path, detail in audit["fields"].items():
            if detail.get("selected") is not None:
                continue
            inventory = mapping_compiler._possible_target_inventory(
                model["fields"][path], detail.get("context"), cda,
                claimed_by, occurrence_claims,
            )
            if inventory is not None:
                inventories[path] = inventory
        self.assertEqual(len(inventories), 31)
        self.assertTrue(all(value["items"] for value in inventories.values()))
        self.assertEqual(
            {value["document_pool_size"] for value in inventories.values()},
            {928},
        )

        xray_path = (
            "diagnostik.bildgebende_diagnostik.rontgen.untersuchungsregion"
        )
        by_name = {
            item["target"]: item for item in inventories[xray_path]["items"]
        }
        expected = {
            "Plainchestxray.value",
            "Radiographyofspine.value",
            "Pelvisxray.value",
            "Plainradiographylimbstructure.value",
            "Plainradiography.value",
        }
        self.assertLessEqual(expected, set(by_name))
        self.assertTrue(
            by_name["Plainchestxray.value"][
                "containing_instance_claimed_by"
            ]
        )

    def test_datatype_cooccurrence_narrows_cedis_after_mapping_reset(self) -> None:
        model = self._load(self.model_dir / "model.json")
        cda = self._load(self.model_dir / "cda.json")
        audit = self._load(self.model_dir / "mapping-audit.json")
        accepted = self._load(
            self.workspace / "mapping" / REFERENCE_RELEASE
            / REFERENCE_TRANSACTION / "cda-mapping.json"
        )
        rules, summary = read_datatype_cooccurrences(
            (
                self.model_dir / "conformance-validation" / "generated"
                / "include"
            ).glob("DTr1_*.sch")
        )
        self.assertEqual(summary["supported_assertions"], 42)
        self.assertEqual(summary["unresolved_extends"], [])
        self.assertEqual(summary["inheritance_cycles"], [])
        cda["datatype_constraints"] = {
            "version": 1, "source": "generated-datatype-schematron",
            "rules": rules,
        }

        selected_targets = [
            cda_target_name(rule)
            for value in accepted["fields"].values()
            for rule in mapping_rules(value)
        ]
        self.assertFalse(any(
            unavoidable_targets_problems(cda, selected_targets).values()
        ))

        claimed_by, occurrence_claims = mapping_compiler._mapping_target_claims(
            accepted["fields"], cda
        )
        path = (
            "notfallanamnese.beschwerden_bei_vorstellung.ereigniseintritt"
        )
        inventory = mapping_compiler._possible_target_inventory(
            model["fields"][path], audit["fields"][path].get("context"), cda,
            claimed_by, occurrence_claims,
        )
        self.assertIsNotNone(inventory)
        assert inventory is not None
        self.assertEqual(inventory["document_pool_size"], 928)
        by_name = {item["target"]: item for item in inventory["items"]}
        parent = by_name["Problemobservationcedis.effectiveTime"]
        low = by_name[
            "Problemobservationcedis.observation.effectiveTime.low"
        ]
        self.assertFalse(parent["available"])
        self.assertTrue(parent["conformance_conflicts"])
        self.assertTrue(low["available"])
        self.assertEqual(low["claimed_by"], [])
        self.assertEqual(low["conformance_conflicts"], [])

    @staticmethod
    def _load(path: Path) -> dict[str, Any]:
        with path.open(encoding="utf-8-sig") as handle:
            return cast(dict[str, Any], json.load(handle))

    def test_build_degradation_stays_inside_reviewed_boundary(self) -> None:
        """The allowed set may shrink only through a deliberate fixture edit."""
        diagnostics = self._load(self.model_dir / "build-diagnostics.json")
        actual = {
            str(item.get("request_key") or "")
            for item in diagnostics.get("build_degraded", [])
        }
        self.assertLessEqual(actual, ALLOWED_BUILD_DEGRADED)
        self.assertLessEqual(
            diagnostics.get("summary", {}).get("build_degraded", 0),
            diagnostics.get("summary", {}).get("crawl_degraded", 0),
        )

    def test_closure_counts_and_assembled_input_do_not_regress(self) -> None:
        diagnostics = self._load(self.model_dir / "build-diagnostics.json")
        summary = diagnostics.get("summary", {})
        self.assertLessEqual(summary.get("crawl_degraded", 0), MAX_CRAWL_DEGRADED)
        self.assertLessEqual(
            summary.get("unavailable_artifacts", 0), MAX_UNAVAILABLE_ARTIFACTS
        )
        self.assertEqual(
            summary.get("unresolved_templates"), EXPECTED_UNRESOLVED_TEMPLATES
        )
        self.assertEqual(
            summary.get("unresolved_template_prototypes"),
            EXPECTED_UNRESOLVED_PROTOTYPES,
        )
        manifest = self._load(
            self.model_dir / "conformance-validation" / "validator-manifest.json"
        )
        selected = {
            (str(item["id"]), str(item["effective_date"]))
            for item in manifest.get("selected_closure_template_revisions", [])
        }
        assembled = ET.parse(
            self.model_dir / "conformance-validation" / "decor-assembled.xml"
        ).getroot()
        rules = assembled.find("rules")
        definitions = {
            (str(item.get("id") or ""), str(item.get("effectiveDate") or ""))
            for item in (rules if rules is not None else ())
            if item.tag == "template"
        }
        self.assertEqual(len(selected), 119)
        self.assertEqual(definitions, selected)
        self.assertEqual(manifest.get("assembled_sha256"), ASSEMBLED_SHA256)
        self.assertEqual(manifest.get("schematron_sha256"), SCHEMATRON_SHA256)
        validator = (
            self.model_dir / "conformance-validation" / "cda-template.xsl"
        )
        validator_sha256 = hashlib.sha256(validator.read_bytes()).hexdigest()
        self.assertEqual(manifest.get("validator_sha256"), validator_sha256)

    def test_validator_generation_message_ceiling(self) -> None:
        manifest = self._load(
            self.model_dir / "conformance-validation" / "validator-manifest.json"
        )
        self.assertLessEqual(
            len(manifest.get("generation_messages", [])),
            MAX_GENERATION_MESSAGES,
        )
        self.assertTrue(manifest.get("executable"))

    def test_validator_selected_document_generation_is_complete(self) -> None:
        """Only the exact, formally closed selected revisions generate rules."""
        manifest = self._load(
            self.model_dir / "conformance-validation" / "validator-manifest.json"
        )
        scopes = manifest.get("generation_message_scopes", [])
        self.assertEqual(
            len(scopes), len(manifest.get("generation_messages", []))
        )
        selected_errors = [
            scope for scope in scopes
            if scope.get("severity") == "error"
            and scope.get("in_selected_closure")
        ]
        self.assertLessEqual(
            len(selected_errors), MAX_SELECTED_GENERATION_ERRORS,
        )
        self.assertEqual(len(selected_errors), MAX_SELECTED_GENERATION_ERRORS)
        self.assertTrue(manifest.get("complete"))
        self.assertTrue(manifest.get("executable"))

    def test_mapping_delta_matches_reviewed_reference_boundary(self) -> None:
        baseline = self._load(
            Path(__file__).parents[1] / "fixtures" / "reference-mapping-audit.json"
        )
        current = self._load(self.model_dir / "mapping-audit.json")
        delta = mapping_field_delta(baseline, current)
        self.assertEqual(delta["lost"], [
            "abschlussdiagnosen.abschlussdiagnose.freitext_abschlussdiagnose",
            "abschlussdiagnosen.abschlussdiagnose.icd10",
            "administrative_aufnahmeinformationen.aufnahmezeitpunkt",
            "administrative_verlegungsentlassungsinformationen.typ_verlegung",
            "dokumentationsinformationen.beginn_patientenbezogene_dokumentation.zeitpunkt_beginn_patientenbezogene_dokumentation",
            "masnahmen.medikamentose_therapie.medikation.dosierung.art_der_anwendung",
            "masnahmen.medikamentose_therapie.medikation.dosierung.freitext",
            "masnahmen.medikamentose_therapie.medikation.medikament.arzneimittel.arzneimittelcode",
            "masnahmen.medikamentose_therapie.medikation.medikament.arzneimittel.arzneimittelname",
            "notfallanamnese.zeitpunkt_erster_arztkontakt",
            "patient.anschrift.postleitzahl",
            "patient.identifikatoren.patienten_id",
        ])
        self.assertEqual(delta["gained"], [
            "abschlussdiagnosen.abschlussdiagnose.lateralitat",
            "administrative_verlegungsentlassungsinformationen.aufnehmende_fachabteilung",
            "hauptkostentrager.versicherungsverhaltnis.identifikation",
            "hauptkostentrager.versicherungsverhaltnis.kv_fall",
            "hauptkostentrager.versicherungsverhaltnis.versichertenstatus",
            "hauptkostentrager.versicherungsverhaltnis.versichertenstatus_gkv",
            "patient.geschlecht",
        ])
        current_counts = current["summary"]["coverage_headline"]
        self.assertEqual(current_counts["mapped_datapoints"], 90)
        self.assertEqual(current_counts["no_target_datapoints"], 34)

    def test_reviewed_recovery_overlay_matches_authoritative_mapping(self) -> None:
        repository = Path(__file__).resolve().parents[2]
        recovery = self._load(
            repository / "docs" / "recovery"
            / "2026.1.2-notaufnahmeregister--60-reviewed-cda-overrides.json"
        )
        proposal = self._load(self.model_dir / "cda-mapping.proposed.json")
        reviewed = self._load(
            self.workspace / "mapping" / REFERENCE_RELEASE
            / REFERENCE_TRANSACTION / "cda-mapping.json"
        )
        model = self._load(self.model_dir / "model.json")
        cda = self._load(self.model_dir / "cda.json")

        proposal_overridden_by_review = {
            path: value for path, value in reviewed["fields"].items()
            if (
                value is None and proposal["fields"].get(path) is not None
            ) or (
                value is not None and (
                    proposal["fields"].get(path) is None or [
                        cda_target_name(rule) for rule in mapping_rules(value)
                    ] != [
                        cda_target_name(rule) for rule in mapping_rules(
                            proposal["fields"].get(path)
                        )
                    ]
                )
            )
        }
        reviewed_only_defaults = {
            path: value for path, value in reviewed["target_defaults"].items()
            if path not in proposal.get("target_defaults", {})
        }
        self.assertEqual(
            recovery["field_overrides"], proposal_overridden_by_review,
        )
        self.assertEqual(
            recovery["narrative_overrides"], reviewed.get("narratives", {}),
        )
        reviewed_only_structures = {
            name: value for name, value in reviewed["structures"].items()
            if proposal.get("structures", {}).get(name) != value
        }
        self.assertEqual(
            recovery["structure_overrides"], reviewed_only_structures,
        )
        self.assertEqual(
            recovery["field_review_overrides"],
            reviewed.get("field_reviews", {}),
        )
        self.assertEqual(
            recovery["target_default_overrides"], reviewed_only_defaults,
        )
        self.assertEqual(
            recovery["site_requirement_overrides"],
            reviewed.get("site_requirements", {}),
        )
        self.assertEqual(
            recovery["expected"],
            {
                "dataset_fields": 128,
                "generated_mapped_fields": 90,
                "reviewed_mapped_fields": 118,
                "reviewed_narrative_fields": 5,
                "field_override_count": 41,
                "narrative_target_count": 2,
                "structure_override_count": 3,
                "field_review_override_count": 5,
                "target_default_override_count": 6,
                "site_requirement_override_count": 6,
            },
        )
        self.assertEqual(recovery["identity"]["model_sha256"], json_digest(model))
        self.assertEqual(recovery["identity"]["cda_sha256"], json_digest(cda))
        product_name = (
            "masnahmen.medikamentose_therapie.medikation.medikament."
            "arzneimittel.arzneimittelname"
        )
        lot_number = (
            "masnahmen.medikamentose_therapie.medikation.medikament."
            "chargennummer"
        )
        material_name = (
            "UVMedicationInformationsimple.manufacturedProduct."
            "manufacturedMaterial.name"
        )
        self.assertEqual(
            reviewed["fields"][product_name],
            [
                {
                    "target": "UVMedicationInformationsimple.code",
                    "structure": "compose-medication-product-code",
                },
                {
                    "target": "Medikation.text",
                    "structure": "concatenate-medication-narrative",
                    "transform": {
                        "type": "narrative",
                        "prefix": "Arzneimittel: ",
                    },
                },
            ],
        )
        self.assertEqual(
            reviewed["fields"][lot_number],
            "UVMedicationInformationsimple.lotNumberText",
        )
        medication_root = "masnahmen.medikamentose_therapie.medikation"
        narrative_fields = {
            f"{medication_root}.medikament.wirkstoff.wirkstoffname": {
                "type": "narrative",
                "prefix": "Wirkstoff: ",
            },
            f"{medication_root}.medikament.wirkstoff.wirkstoffcode": {
                "type": "narrative",
                "prefix": "Wirkstoff-Code: ",
            },
            (
                f"{medication_root}.medikament.wirkstoff."
                "arzneilich_wirksamer_bestandteilq"
            ): {
                "type": "enum",
                "map": {
                    "true": "Arzneilich wirksamer Bestandteil: ja",
                    "false": "Arzneilich wirksamer Bestandteil: nein",
                },
            },
            f"{medication_root}.medikament.wirkstoff.wirkstarke": {
                "type": "narrative",
                "prefix": "Wirkstärke: ",
            },
            f"{medication_root}.dosierung.zusatzliche_hinweise": {
                "type": "narrative",
                "prefix": "Zusätzlicher Hinweis: ",
            },
            f"{medication_root}.dosierung.anweisungen_zur_einnahme": {
                "type": "narrative",
                "prefix": "Einnahmeanweisung: ",
            },
        }
        for path, transform in narrative_fields.items():
            self.assertEqual(
                reviewed["fields"][path],
                {
                    "target": "Medikation.text",
                    "structure": "concatenate-medication-narrative",
                    "transform": transform,
                },
            )
        medication_sources = [
            item["source"]
            for item in reviewed["structures"][
                "concatenate-medication-narrative"
            ]["sources"]
        ]
        self.assertEqual(
            medication_sources[1:5],
            list(narrative_fields)[:4],
        )
        self.assertEqual(
            medication_sources[5:8],
            [
                f"{medication_root}.dosierung.freitext",
                f"{medication_root}.dosierung.zusatzliche_hinweise",
                f"{medication_root}.dosierung.anweisungen_zur_einnahme",
            ],
        )
        self.assertTrue(cda["targets"][material_name]["datatype_derived"])
        self.assertIsNone(cda["targets"][material_name]["element_id"])
        self.assertEqual(
            {item["source"] for item in cda["targets"][material_name]["provenance"]},
            {"cda-rim"},
        )
        self.assertFalse(
            cda["targets"]["UVMedicationInformationsimple.lotNumberText"].get(
                "datatype_derived", False,
            )
        )

    def test_suspended_edis_mappings_remain_recoverable_and_inactive(self) -> None:
        recovery_dir = Path(__file__).resolve().parents[2] / "docs" / "recovery"
        suspended = self._load(
            recovery_dir / "2026.1.2-notaufnahmeregister--60-suspended-cda-mappings.json"
        )
        recovery = self._load(
            recovery_dir / "2026.1.2-notaufnahmeregister--60-reviewed-cda-overrides.json"
        )
        proposal = self._load(self.model_dir / "cda-mapping.proposed.json")
        reviewed = self._load(
            self.workspace / "mapping" / REFERENCE_RELEASE
            / REFERENCE_TRANSACTION / "cda-mapping.json"
        )
        model = self._load(self.model_dir / "model.json")
        cda = self._load(self.model_dir / "cda.json")
        attachments = self._load(
            self.workspace / "config" / "cda-extensions.json"
        )["attachments"]
        self.assertEqual(suspended["identity"], recovery["identity"])
        entries = suspended["mappings"]
        self.assertEqual(
            {entry["original_target_identity"]["template_id"] for entry in entries},
            {"1.2.276.0.76.3.1.195.10." + n for n in ("85", "86", "87")},
        )
        self.assertEqual(len(entries), 3)
        restored = dict(proposal["fields"])
        restored.update(recovery["field_overrides"])
        blocks = reviewed["narratives"][
            suspended["current_behavior"]["narrative_target"]
        ]["blocks"]
        for entry in entries:
            source = entry["source"]
            original = entry["original_mapping"]
            self.assertEqual(model["fields"][source]["concept"], entry["source_concept_id"])
            self.assertEqual(proposal["fields"][source], original)
            self.assertIsNone(reviewed["fields"][source])
            self.assertIsNone(restored[source])
            self.assertEqual(entry["original_target_identity"], proposal["target_identities"][original])
            self.assertEqual(cda["targets"][original]["source_key"], entry["original_target_identity"]["source_key"])
            self.assertIn(entry["original_attachment"], attachments)
            self.assertEqual(
                [(block["type"], block["label"]) for block in blocks if block["source"] == source],
                [("fact", entry["label"])],
            )

    def test_mapping_gaps_are_persisted_and_rendered(self) -> None:
        audit = self._load(self.model_dir / "mapping-audit.json")
        for section in ("fields", "groups"):
            for path, detail in audit[section].items():
                formal = detail.get("formal_terminology", {})
                needs_gap = detail.get("selected") is None or (
                    isinstance(formal, dict)
                    and formal.get("status") == "unresolved"
                )
                if needs_gap:
                    self.assertIn("gap", detail, f"missing gap for {section}:{path}")
        terminology_gap = audit["fields"][
            "administrative_verlegungsentlassungsinformationen.typ_verlegung"
        ]["gap"]
        self.assertEqual(
            (terminology_gap["gate"], terminology_gap["kind"]),
            ("terminology", "closure"),
        )
        details = (self.model_dir / "cda-mapping-details.md").read_text(
            encoding="utf-8"
        )
        self.assertIn("**Gap:** `semantic:shared_target` — reopens with:", details)
        self.assertIn("**Gap:** `terminology:closure` — reopens with:", details)


if __name__ == "__main__":
    unittest.main()

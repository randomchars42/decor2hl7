"""Contract tests have no dependency on any of the three workflow packages."""
from copy import deepcopy
import unittest
from typing import Any

from decor2hl7.lib.handoff import (
    check_input_definition, input_index,
)
from decor2hl7.lib.execution_template import check_template, occurrence_alignments
from decor2hl7.lib.site_config import check_site_shape
from decor2hl7.lib.records import check_record_shape


def definition() -> dict[str, Any]:
    return {
        "specification": {
            "release": {"key": "1", "date": "2026-01-01"},
            "transaction": {"key": "example", "id": "1.2.3", "effective_date": "2026-01-01"},
            "dataset_id": "1.2.4",
        },
        "domains": {"d": {"accepted": {"A": {"code": "A", "codeSystem": "1.2.3"}},
                          "logical_only": ["Unknown"]}},
        "dataset": {"case": {"occurs": [1, 1], "children": {"number": {"occurs": [1, 1], "type": "string"}}},
                    "medication": {"occurs": [0, None], "children": {
                        "a": {"occurs": [0, 1], "type": "code", "domain": "d"},
                        "b": {"occurs": [0, 1], "type": "string"},
                        "dose": {"occurs": [0, None], "children": {
                            "amount": {"occurs": [0, 1], "type": "quantity"},
                        }},
                    }}},
        "site_values": {"sender": {"datatype": "II", "channel": "fallback_if_active"}},
        "identifier_roots": [],
    }


def template() -> dict[str, Any]:
    return {
        "document": {"id": "0", "name": "ClinicalDocument", "kind": "element", "occurs": [1, 1],
                     "slots": ["sender", "text"], "children": [
                         {"id": "0.0", "name": "entry", "kind": "element", "occurs": [0, None],
                          "slots": ["a", "b", "disc"], "repeat_sources": [["a", 0], ["b", 0], ["disc", 0], ["amount", 0]],
                          "children": [{"id": "0.0.0", "name": "dose", "kind": "element", "occurs": [0, None],
                                        "slots": ["amount"], "repeat_sources": [["amount", 1]]}]},
                     ]},
        "namespaces": {}, "slots": {"sender": {"site": "sender", "writable": True}, "text": {},
                                    "a": {}, "b": {}, "disc": {}, "amount": {}},
        "domains": {}, "expressions": {"e1": {"field": "medication.a"}, "e2": {"field": "medication.b"},
                                       "e3": {"field": "medication.dose.amount"}},
        "assignments": [{"slot": "a", "expression": "e1", "mode": "assign"},
                        {"slot": "b", "expression": "e2", "mode": "presence"},
                        {"slot": "a", "expression": "e2", "mode": "fallback"},
                        {"slot": "b", "expression": "e2", "mode": "fallback_if_active"},
                        {"slot": "amount", "expression": "e3", "mode": "if_active", "guard": "a"}],
        "structures": [
            {"id": "outer", "type": "for_each", "group": "medication", "location": "0.0"},
            {"id": "inner", "type": "for_each", "group": "medication.dose", "location": "0.0.0"},
            *[{"id": kind, "type": kind, "slot": "a", "sources": ["e1", "e2"], "options": {}}
              for kind in ("coalesce", "concatenate", "compose_coded")],
            {"id": "discriminate", "type": "repeat_by_discriminator", "slot": "a", "depth": 1,
             "options": {"discriminator": {"target": "disc"}},
             "branches": [{"expression": "e1", "constants": {"disc": {"code": "A", "codeSystem": "1.2.3"}}},
                          {"expression": "e2", "constants": {"disc": {"code": "B", "codeSystem": "1.2.3"}}}]},
        ],
        "defaults": {}, "null_flavor": "UNK",
        "narratives": {"sections": {"text": {}},
                       "sources": [{"expression": "e1", "section": "text", "target_name": "a", "coalesce": "coalesce"}],
                       "links": [], "activation": {"a": ["text", 0]}},
        "companions": [], "replacement": None,
    }


class HandoffContractTests(unittest.TestCase):
    def test_all_assignment_and_structure_forms_and_nested_alignment(self) -> None:
        spec, plan = definition(), template()
        check_template(spec, plan)
        self.assertEqual(occurrence_alignments(spec, plan), [([0], 1), None, ([0], 1), ([0], 1), ([0, 1], 2)])
        plan["structures"].pop(1)
        self.assertEqual(occurrence_alignments(spec, plan)[-1], (None, 2))

    def test_sparse_particle_identities_and_complete_choice_branches(self) -> None:
        spec, plan = definition(), template()
        plan["document"]["children"].append({
            "id": "0.9", "name": "required", "kind": "element", "occurs": [1, 1],
            "complex": True,
        })
        check_template(spec, plan)
        plan["document"]["children"][-1] = {
            "id": "0.9", "name": "choice", "kind": "choice", "occurs": [0, 1],
            "children": [{"id": "0.9.1", "name": "b", "kind": "element", "occurs": [0, 1]}],
        }
        with self.assertRaisesRegex(ValueError, "incomplete choice"):
            check_template(spec, plan)

    def test_every_existing_transform_is_representable(self) -> None:
        spec, plan = definition(), template()
        value_set = {"id": "1.2.3", "effective_date": "2026-01-01"}
        transforms: list[dict[str, Any] | None] = [
            None, {"type": "enum", "select": "raw", "map": {"A": "B"}},
            {"type": "ordinal", "map": {"A": 1}}, {"type": "not"},
            {"type": "code_system", "code_system": "1.2.3"},
            {"type": "coded_fallback", "allowed": [{"code": "A", "codeSystem": "1.2.3"}], "null_flavor": "UNK"},
            {"type": "coded_only"}, {"type": "coded_or_original_text", "null_flavor": "OTH"},
            {"type": "narrative", "prefix": "Test", "only_if_uncoded": True},
            {"type": "reviewed_coded_map", "reason": "Reviewed", "value_set": value_set,
             "source_options": {"A": "1.2.4"}, "map": {"1.2.4": {"reason": "Reviewed", "value": {"code": "B", "codeSystem": "1.2.3"}}}},
            {"type": "quarter_end"},
        ]
        for transform in transforms:
            with self.subTest(transform=transform):
                plan["expressions"]["e1"] = {"field": "medication.a", **({"transform": transform} if transform else {})}
                check_template(spec, plan)
        plan["expressions"]["e1"]["transform"] = {"type": "identity"}
        with self.assertRaises(ValueError):
            check_template(spec, plan)

    def test_csv_and_sql_use_the_same_explicit_mapping(self) -> None:
        spec = definition()
        site: dict[str, Any] = {"input": {"adapter": "csv", "case_source": "cases", "record_key": "id",
                          "sources": {"cases": {"path": "cases.csv", "cardinality": "1:1"},
                                      "med": {"path": "med.csv", "cardinality": "1:n", "occurrences": {"medication": "med_id"}},
                                      "dose": {"path": "dose.csv", "cardinality": "1:n", "occurrences": {"medication": "med_id", "medication.dose": "dose_id"}}},
                          "fields": {"case.number": {"source": "cases", "column": "id"},
                                     "medication.a": {"source": "med", "column": "drug", "aliases": {"local": "A"}},
                                     "medication.dose.amount": {"source": "dose", "column": "value"}}},
                "values": {'sender': {'root': '1.2.3'}}}
        check_site_shape(site, spec, input_index(spec)["fields"])
        for adapter in ("sqlite", "odbc"):
            sql = deepcopy(site)
            sql["input"]["adapter"] = adapter
            for source in sql["input"]["sources"].values():
                source["path"] = source["path"].replace(".csv", ".sql")
            sql["input"]["extraction"] = {"written_at_column": "written"}
            check_site_shape(sql, spec, input_index(spec)["fields"])
            self.assertEqual(sql["input"]["fields"], site["input"]["fields"])
        del site["input"]["sources"]["dose"]["occurrences"]["medication"]
        with self.assertRaises(ValueError):
            check_site_shape(site, spec, input_index(spec)["fields"])

    def test_sparse_record_and_nested_occurrence_identity(self) -> None:
        spec = definition()
        record: dict[str, Any] = {"key": "case-1", "problems": [], "data": {"medication": [
            {"key": "m1", "data": {"a": {"canonical": "Unknown", "raw": "unknown"},
                                   "dose": [{"key": "d1", "data": {"amount": {"value": 2, "unit": "mg"}}}]}},
            {"key": "m2", "data": {}},
        ]}}
        check_record_shape(record, spec)
        record["data"]["medication"].append(deepcopy(record["data"]["medication"][0]))
        with self.assertRaises(ValueError):
            check_record_shape(record, spec)

    def test_no_legacy_or_duplicate_representation(self) -> None:
        spec, plan = definition(), template()
        invalid = deepcopy(spec)
        invalid["fields"] = {}
        with self.assertRaises(ValueError):
            check_input_definition(invalid)
        invalid = deepcopy(plan)
        invalid["nodes"] = {}
        with self.assertRaises(ValueError):
            check_template(spec, invalid)
        invalid = deepcopy(plan)
        invalid["slots"]["sender"]["datatype"] = "II"
        with self.assertRaises(ValueError):
            check_template(spec, invalid)
        invalid = deepcopy(plan)
        invalid["site_assignments"] = {"sender": {"slot": "sender", "mode": "assign"}}
        with self.assertRaises(ValueError):
            check_template(spec, invalid)
        invalid = deepcopy(plan)
        invalid["document"]["children"][0]["id"] = "0.3"
        with self.assertRaises(ValueError):
            check_template(spec, invalid)
        invalid = deepcopy(plan)
        invalid["document"]["children"][0]["slots"].append("sender")
        with self.assertRaises(ValueError):
            check_template(spec, invalid)
        invalid = deepcopy(plan)
        invalid["assignments"][0]["expression"] = "unknown"
        with self.assertRaises(ValueError):
            check_template(spec, invalid)

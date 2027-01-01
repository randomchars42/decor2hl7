from __future__ import annotations

import unittest
from pathlib import Path
import tempfile
from typing import Any
from decor2hl7.runtime.normalize import normalize_input_value
from tests.input_helpers import csv_site
from decor2hl7.runtime.csv import read_csv_table
from decor2hl7.runtime import input as data


class RuntimeInputBoundaryTests(unittest.TestCase):
    def test_input_transform_objects_cannot_extend_a_closed_source_domain(self) -> None:
        field = {"type": "code", "accepted_values": {"Alpha": {"code": "A", "code_system": "1.2.3"}}}
        for code, system in (("Z", "9.9.9"), ("A", "9.9.9")):
            with self.subTest(code=code, system=system), self.assertRaisesRegex(ValueError, "not admitted"):
                normalize_input_value("local", field, {}, {}, {"parse_as": "text", "transform": {"type": "enum", "map": {"local": {"code": code, "codeSystem": system}}}})
        value = normalize_input_value("local", field, {}, {}, {"parse_as": "text", "transform": {"type": "enum", "map": {"local": {"code": "A", "codeSystem": "1.2.3", "displayName": "untrusted"}}}})
        self.assertEqual(value["canonical"], "Alpha")
        self.assertEqual(value["displayName"], "Alpha")

    def test_invalid_scalar_quarantines_only_its_own_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "cases.csv").write_text("case_id,n\nbad,NaN\ngood,4\n")
            records = data.ingest(root, {"fields": {"n": {"type": "integer"}}}, {"input": {"adapter": "csv", "fields": {"n": {"source": "cases", "column": "n"}}, "case_source": "cases", "record_key": "case_id", "sources": {"cases": {"path": "cases.csv", "cardinality": "1:1"}}}})
            self.assertTrue(records[0]["problems"])
            self.assertEqual(records[1]["data"]["n"], 4)
            self.assertFalse(records[1]["problems"])

    def test_csv_duplicate_headers_and_row_width_are_rejected(self) -> None:
        for content in ("id,n,n\na,120,80\n", "id,\na,80\n", "id,n\na,80,90\n", "id,n\na\n"):
            with self.subTest(content=content), tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "cases.csv"
                path.write_text(content)
                with self.assertRaises(ValueError):
                    read_csv_table(path, delimiter=",")

    def test_singleton_from_multiple_source_rows_requires_one_primary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "cases.csv").write_text("case_id\na\n")
            (root / "facts.csv").write_text("case_id,n,main\na,120,0\na,80,1\n")
            model = {"fields": {"n": {"type": "integer"}}}
            mapping = {"fields": {"n": {"source": "facts", "column": "n"}}}
            site: dict[str, Any] = {"input": {"case_source": "cases", "record_key": "case_id", "sources": {"cases": {"path": "cases.csv", "cardinality": "1:1"}, "facts": {"path": "facts.csv", "cardinality": "1:n"}}}}
            record = data.ingest(root, model, csv_site(site, mapping["fields"], "case_id"))[0]
            self.assertTrue(record["problems"])
            self.assertIsNone(record["data"].get("n"))
            site["input"]["sources"]["facts"]["primary"] = {"column": "main", "true_values": ["1"]}
            record = data.ingest(root, model, csv_site(site, mapping["fields"], "case_id"))[0]
            self.assertFalse(record["problems"])
            self.assertEqual(record["data"]["n"], 80)

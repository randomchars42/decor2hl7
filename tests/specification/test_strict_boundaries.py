from __future__ import annotations

import unittest
from pathlib import Path
import tempfile
from typing import Any
import xml.etree.ElementTree as ET
from decor2hl7.specification import assertions
from decor2hl7.specification import validation as validate
from decor2hl7.lib.io import sha256_file
from decor2hl7.specification.retrieval.artifacts import artifact_integrity_problems


class SpecificationBoundaryTests(unittest.TestCase):
    def test_unsupported_assertion_syntax_stays_unsupported_on_all_trees(self) -> None:
        for xml in ('<root xmlns:hl7="urn:hl7-org:v3"><hl7:entry/></root>', '<root/>'):
            root = ET.fromstring(xml)
            for expression in ("not(hl7:entry[position()=1])", "not(hl7:entry[unknown()])", "hl7:entry or not(hl7:entry[position()=1])", "not(bad:entry)"):
                with self.subTest(xml=xml, expression=expression):
                    self.assertIsNone(assertions.evaluate(expression, root, root))
        root = ET.fromstring('<root><entry code="two  spaces"/></root>')
        self.assertIs(assertions.evaluate("entry[@code='two  spaces']", root, root), True)
        self.assertIs(assertions.evaluate("entry[@code='two spaces']", root, root), False)
        self.assertTrue(validate.verify_compiled_cda({"validation_rules": [{"role": "error", "test": "not(hl7:entry[position()=1])"}]}))

    def test_repeat_cardinality_is_checked_per_parent_occurrence(self) -> None:
        model = {"fields": {}, "groups": {"parent": {"repeating": True, "min": 1, "max": 2}, "parent.child": {"parent": "parent", "repeating": True, "min": 1, "max": 2}}}
        self.assertTrue(validate.validate_record({'data': {}}, model))
        record: dict[str, Any] = {'data': {'parent': [{'key': 'fixture-1', 'data': {'child': [{'key': 'fixture-1', 'data': {}}]}}, {'key': 'fixture-2', 'data': {'child': [{'key': 'fixture-1', 'data': {}}, {'key': 'fixture-2', 'data': {}}, {'key': 'fixture-3', 'data': {}}]}}]}}
        problems = validate.validate_record(record, model)
        self.assertEqual(len(problems), 1)
        self.assertEqual(problems[0]["path"], "parent.child[1]")
        self.assertIn("maximum 2", problems[0]["message"])
        self.assertTrue(validate.validate_record({'data': {}}, {"fields": {}, "groups": {"cycle": {"repeating": True, "parent": "cycle"}}}))
        optional = {"fields": {}, "groups": {"optional": {"min": 0}, "optional.children": {"parent": "optional", "repeating": True, "min": 1}}}
        self.assertEqual(validate.validate_record({'data': {}}, optional), [])
        self.assertTrue(validate.validate_record({'data': {'optional': {'note': 'active'}}}, optional))

    def test_successful_cached_forms_require_their_exact_recorded_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "template.xml"
            path.write_bytes(b"<template/>")
            record: dict[str, Any] = {"status": "ok", "requested": {}, "resolved": {}, "forms": {"analysis": {"path": path, "sha256": sha256_file(path)}}}
            self.assertEqual(artifact_integrity_problems(record), [])
            path.write_bytes(b"<modified/>")
            self.assertTrue(any("checksum mismatch" in problem for problem in artifact_integrity_problems(record)))
            record["forms"]["analysis"]["sha256"] = ""
            self.assertTrue(any("missing checksum" in problem for problem in artifact_integrity_problems(record)))

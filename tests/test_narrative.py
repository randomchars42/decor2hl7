from __future__ import annotations

import copy
import unittest
from typing import Any
from unittest.mock import patch

from tests.render_helpers import build_section_narratives
from decor2hl7.specification.narrative import (
    compile_narratives,
    narrative_blocks,
    narrative_source_rules,
    validate_narratives,
)
from decor2hl7.runtime.narrative import complete_linked_narratives, execute_narratives


def _valid_fixture() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    model = {
        "fields": {
            "note": {"name": "Reviewed note", "repeat_chain": []},
        }
    }
    cda = {
        "targets": {
            "section.text": {
                "writable": True,
                "prohibited": False,
                "locations": ["0.1"],
                "content_role": "section_narrative",
                "value_representation": {"kind": "element_text"},
                "logical_types": ["text"],
                "repeat_ancestors": [],
            },
        }
    }
    mapping = {
        "fields": {"note": None},
        "field_reviews": {},
        "narratives": {
            "section.text": {
                "blocks": [{
                    "type": "fact",
                    "source": "note",
                    "label": "Note",
                    "reason": "Reviewed narrative-only presentation",
                }]
            }
        },
    }
    return model, cda, mapping


class NarrativeTests(unittest.TestCase):
    def test_narrative_blocks_normalize_only_well_formed_mapping_entries(self) -> None:
        mapping = {
            "narratives": {
                "section.one": {
                    "blocks": [
                        {"type": "fact", "source": "a"},
                        "ignored",
                    ]
                },
                "section.two": {"blocks": "not-a-list"},
                "section.three": "not-an-object",
            }
        }
        self.assertEqual(narrative_blocks(mapping), [{
            "section_target": "section.one", "type": "fact", "source": "a"
        }])
        self.assertEqual(
            narrative_source_rules(mapping),
            {"a": [{
                "section_target": "section.one", "type": "fact", "source": "a"
            }]},
        )
        self.assertEqual(narrative_blocks({"narratives": []}), [])

    def test_validate_narratives_accepts_the_minimal_reviewed_contract(self) -> None:
        model, cda, mapping = _valid_fixture()
        self.assertEqual(validate_narratives(model, cda, mapping), [])
        self.assertEqual(
            validate_narratives(model, cda, {"narratives": []}),
            ["cda-mapping: narratives must be an object"],
        )

    def test_validate_narratives_reports_target_and_block_contract_violations(self) -> None:
        model, cda, mapping = _valid_fixture()
        broken_cda = copy.deepcopy(cda)
        target = broken_cda["targets"]["section.text"]
        target.update({
            "writable": False,
            "content_role": "ordinary_text",
            "value_representation": {"kind": "attribute"},
            "repeat_ancestors": ["sections"],
        })
        broken_mapping = copy.deepcopy(mapping)
        broken_mapping["narratives"]["section.text"]["extra"] = True
        block = broken_mapping["narratives"]["section.text"]["blocks"][0]
        block.update({
            "type": "for_each",
            "source_repeat": "wrong-repeat",
            "label": "",
            "reason": "",
            "decision": "",
            "reviewed_at": "",
            "extra": True,
        })
        model["fields"]["note"]["repeat_chain"] = ["notes"]
        broken_mapping["fields"]["note"] = "structured.target"
        broken_mapping["field_reviews"]["note"] = {"reason": "conflict"}

        errors = validate_narratives(model, broken_cda, broken_mapping)
        for expected in (
            "unknown keys",
            "one writable, unambiguous",
            "not a compiled section narrative",
            "not a writable text value",
            "cannot target a repeated section",
            "must remain null in fields",
            "conflicts with field_reviews",
            ".label must be non-empty text",
            ".reason must be non-empty text",
            ".decision must be non-empty text",
            ".reviewed_at must be non-empty text",
            "must have repeat_chain ['wrong-repeat']",
        ):
            with self.subTest(expected=expected):
                self.assertTrue(any(expected in error for error in errors), errors)

    def test_validate_narratives_rejects_duplicates_and_invalid_block_shapes(self) -> None:
        model, cda, mapping = _valid_fixture()
        mapping["narratives"]["section.text"]["blocks"].extend([
            {"type": "fact", "source": "note", "label": "Again", "reason": "Duplicate"},
            "not-an-object",
        ])
        errors = validate_narratives(model, cda, mapping)
        self.assertTrue(any("duplicates the narrative rule" in error for error in errors))
        self.assertTrue(any("must be an object" in error for error in errors))

    def test_build_section_narratives_activates_a_reviewed_narrative_only_fact(self) -> None:
        model, cda, mapping = _valid_fixture()
        cda["targets"]["section.title"] = {
            "content_role": "section_title",
            "fixed_text": "Example section",
            "repeat_ancestors": [],
        }
        cda["document"] = [{
            "kind": "element",
            "name": "hl7:section",
            "targets": [],
            "attributes": [],
            "children": [
                {
                    "kind": "element", "name": "hl7:title",
                    "targets": ["section.title"], "attributes": [], "children": [],
                },
                {
                    "kind": "element", "name": "hl7:text",
                    "targets": ["section.text"], "attributes": [], "children": [],
                },
            ],
        }]

        titles, narratives = build_section_narratives(
            {"values": {"note": True}}, model, cda, mapping,
            assignments={}, explicit_names=set(),
            site={"cda": {"values": {"document.languageCode": "de-DE"}}},
        )
        self.assertEqual(titles, {"section.title": "Example section"})
        narrative = narratives["section.text"]
        self.assertTrue(narrative["__section_narrative__"])
        self.assertEqual(narrative["facts"], [{
            "source": "note", "label": "Note", "value": "Ja"
        }])
        plan = compile_narratives(model, cda, mapping)
        _, other = execute_narratives({"values": {"note": False}}, plan, {}, set(), "de-DE")
        self.assertEqual(other["section.text"]["facts"], [{
            "source": "note", "label": "Note", "value": "Nein",
        }])
        self.assertEqual(execute_narratives({}, plan, {}, set(), "en"), ({}, {}))


    def test_prepared_narratives_preserve_section_and_sparse_local_occurrences(self) -> None:
        model = {"fields": {
            "visits.note": {"name": "Note", "repeat_chain": ["visits"]},
            "items.a": {"name": "A", "repeat_chain": ["visits", "items"]},
            "items.b": {"name": "B", "repeat_chain": ["visits", "items"]},
        }}
        cda: dict[str, Any] = {
            "targets": {
                "section": {"locations": ["0.0"], "template_name": "Visit"},
                "title": {"content_role": "section_title", "fixed_text": "Visit title"},
                "text": {"content_role": "section_narrative", "repeat_ancestors": ["0.0"]},
                "entry": {"locations": ["0.0.2"]},
                "value": {"repeat_ancestors": ["0.0", "0.0.2"]},
            },
            "document": [{"kind": "element", "name": "hl7:ClinicalDocument", "children": [
                {"kind": "element", "name": "hl7:section", "targets": ["section"], "children": [
                    {"kind": "element", "name": "hl7:title", "targets": ["title"]},
                    {"kind": "element", "name": "hl7:text", "targets": ["text"]},
                    {"kind": "element", "name": "hl7:entry", "targets": ["entry"], "children": [
                        {"kind": "element", "name": "hl7:value", "targets": ["value"]},
                    ]},
                ]},
            ]}],
        }
        mapping = {"fields": {
            "visits.note": "text",
            "items.a": {"target": "value", "structure": "choose"},
            "items.b": {"target": "value", "structure": "choose"},
        }, "structures": {
            "visits": {"type": "for_each", "source_group": "visits", "target_repeat": "section"},
            "items": {"type": "for_each", "source_group": "items", "target_repeat": "entry"},
            "choose": {"type": "coalesce", "target": "value", "policy": "earliest", "sources": ["items.a", "items.b"]},
        }}
        original = copy.deepcopy((model, cda, mapping))
        plan = compile_narratives(model, cda, mapping)
        record = {"instances": {"visits": [
            {"values": {"visits.note": "First visit"}, "instances": {"items": [
                {"values": {"items.a": "B", "items.b": "A"}},
                {"values": {}},
                {"values": {"items.a": "C"}},
            ]}},
            {"values": {"visits.note": "Second visit"}, "instances": {"items": [
                {"values": {"items.b": "D"}},
            ]}},
        ]}}
        assignments = {"text": ["First visit", "Second visit"], "value": [["A", None, "C"], ["D"]]}
        with (
            patch("decor2hl7.specification.narrative._section_index", side_effect=AssertionError),
            patch("decor2hl7.specification.narrative.physical_target_name", side_effect=AssertionError),
            patch("decor2hl7.specification.narrative.for_each_target_positions", side_effect=AssertionError),
            patch("decor2hl7.specification.narrative.structure_rules", side_effect=AssertionError),
            patch("decor2hl7.specification.narrative.narrative_blocks", side_effect=AssertionError),
        ):
            titles, narratives = execute_narratives(record, plan, assignments, set(assignments), "en")
            self.assertEqual(titles, {"title": ["Visit title", "Visit title"]})
            first, second = narratives["text"]
            self.assertEqual(first["paragraphs"], [{"source": "visits.note", "text": "First visit"}])
            self.assertEqual(first["repeated_facts"], [
                {"source": "items.a", "occurrence": [2], "repeat_chain": ["items"], "label": "A", "value": "C"},
                {"source": "items.b", "occurrence": [0], "repeat_chain": ["items"], "label": "B", "value": "A"},
            ])
            self.assertEqual(second["repeated_facts"], [
                {"source": "items.b", "occurrence": [0], "repeat_chain": ["items"], "label": "B", "value": "D"},
            ])
            self.assertEqual(execute_narratives({}, plan, {}, set(), "en"), ({}, {}))
            self.assertEqual(execute_narratives(record, plan, assignments, set(assignments), "en"), (titles, narratives))
        self.assertEqual((model, cda, mapping), original)

    def test_prepared_entry_links_use_exact_owner_and_fresh_record_identity(self) -> None:
        cda = {"targets": {
            "entry.text": {"locations": ["0.1.2.0"], "narrative_link": {
                "reference_target": "entry.reference", "section_narrative_target": "section.text",
                "owner_location": "0.1.2", "occurrence_depth": 1,
                "section_occurrence_depth": 0,
            }},
            "entry.code": {"locations": ["0.1.2.1"]},
            "entry.attribute": {"locations": ["0.1.2.100000"]},
            "entry.reference": {"locations": ["0.1.2.0.0"], "system_value": "generated_narrative_reference"},
            "sibling.code": {"locations": ["0.1.20.1"]},
        }}
        plan = compile_narratives({}, cda, {})
        first: dict[str, Any] = {"entry.text": ["First", None, None], "entry.code": ["A", None, "C"]}
        complete_linked_narratives(plan, first, set(first), "case-1", 1)
        references = first["entry.reference"]
        self.assertIsNone(references[1])
        self.assertEqual([link["text"] for link in first["section.text"]["entry_links"]], ["First", "C"])
        self.assertEqual([link["occurrence"] for link in first["section.text"]["entry_links"]], [[0], [2]])
        sibling = {"sibling.code": "unrelated", "entry.reference": "system"}
        complete_linked_narratives(plan, sibling, set(sibling), "case-2", 1)
        self.assertNotIn("section.text", sibling)
        second: dict[str, Any] = {"entry.attribute": ["Other"]}
        complete_linked_narratives(plan, second, set(second), "case-2", 2)
        self.assertEqual([link["text"] for link in second["section.text"]["entry_links"]], ["Other"])
        self.assertNotEqual(second["entry.reference"][0], references[0])


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import unittest
from decor2hl7.runtime.normalize import normalize_value
from decor2hl7.lib.handoff import shape


class ValueBoundaryTests(unittest.TestCase):
    def test_numeric_parsing_is_exact_for_integers_and_rejects_nonfinite_values(self) -> None:
        self.assertEqual(normalize_value("9007199254740993", {"type": "integer"}, {}, {}), 9007199254740993)
        for kind, value in (("integer", "4.9"), ("integer", "NaN"), ("decimal", "NaN"), ("decimal", "Infinity")):
            with self.subTest(kind=kind, value=value), self.assertRaises(ValueError):
                normalize_value(value, {"type": kind}, {}, {})
        self.assertEqual(normalize_value("1e309", {"type": "integer"}, {}, {}), 10 ** 309)
        self.assertEqual(normalize_value("1e309", {"type": "quantity"}, {}, {})["value"], 10 ** 309)
        self.assertEqual(normalize_value(9007199254740993, {"type": "quantity"}, {}, {})["value"], 9007199254740993)
        with self.assertRaises(ValueError):
            normalize_value("1e-10000", {"type": "decimal"}, {}, {})

    def test_non_null_mapping_entries_are_never_silently_discarded(self) -> None:
        for malformed in ("cases:n", {"source": "cases"}, {"source": "cases", "column": "n", "unknown": 1}):
            with self.assertRaises(ValueError):
                shape(malformed, "locator", "source column")

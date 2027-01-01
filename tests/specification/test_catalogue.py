"""The catalogue is a localized view, not another input contract."""
from copy import deepcopy
import unittest

from decor2hl7.specification.catalogue import render_input_catalogue
from tests.lib.test_handoff_contracts import definition


class CatalogueTests(unittest.TestCase):
    def test_localized_view_preserves_identifiers_and_owner_values(self) -> None:
        spec = definition()
        spec["dataset"]["case"]["label"] = "Fall | case"
        medication = spec["dataset"]["medication"]
        medication["children"]["b"]["domain"] = "d"
        amount = medication["children"]["dose"]["children"]["amount"]
        amount.update(label="Dosis (Menge)", required_value=True, precision=2,
                      min_value=0, unit="mg", units=["mg", "g"])
        spec["domains"]["d"] = {
            "accepted": {"Ärztlich": {"code": "A", "code_system": "1.2.3",
                                     "synonyms": ["Arzt"], "ordinal": 1}},
            "logical_only": ["Unbekannt"],
            "formal": {"status": "unresolved", "complete": False,
                       "value_sets": [{"id": "1.2.4", "effective_date": "2026-01-01"}]},
        }
        spec["domains"]["binding"] = {"resolved": True, "members": [["N", "1.2.5"]]}
        spec["site_values"]["sender"].update(
            required_binding_constraints=["binding"], fixed={"root": "1.2.6"},
        )
        spec["identifier_roots"] = ["patient"]
        original = deepcopy(spec)
        reports = {lang: render_input_catalogue(spec, output_language=lang) for lang in ("en", "de")}
        self.assertIn("# Input definition", reports["en"])
        self.assertIn("# Eingabedefinition", reports["de"])
        self.assertIn("Quantity", reports["en"])
        self.assertIn("Menge", reports["de"])
        self.assertIn("Formal membership is unresolved or incomplete.", reports["en"])
        for report in reports.values():
            self.assertIn(r"Fall \| case", report)
            self.assertIn("Dosis (Menge)", report)
            self.assertIn("`medication.dose.amount`", report)
            self.assertIn("`mg`, `g`", report)
            self.assertIn("0..*", report)
            self.assertEqual(report.count("### `d`"), 1)
            self.assertIn("| `Ärztlich` | `A` | `1.2.3` | `Arzt` | `1` |", report)
            self.assertIn("| `Unbekannt` | — | — | — | — |", report)
            self.assertIn("`1.2.4@2026-01-01`", report)
            self.assertIn("| — | `N` | `1.2.5` | — | — |", report)
            self.assertIn("`root` = `1.2.6`", report)
            self.assertIn("- `patient`", report)
        self.assertEqual(spec, original)

    def test_empty_sections_are_described(self) -> None:
        spec = definition()
        spec.update(dataset={}, domains={}, site_values={}, identifier_roots=[])
        report = render_input_catalogue(spec)
        self.assertEqual(report.count("None declared."), 3)

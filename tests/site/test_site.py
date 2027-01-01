"""Site validation never needs to read source data."""
from typing import Any
import unittest
from decor2hl7.lib.site_config import check_site_shape
from decor2hl7.lib.handoff import input_index
from tests.lib.test_handoff_contracts import definition

class SiteTests(unittest.TestCase):
    def test_locators_require_explicitly_configured_source(self) -> None:
        spec = definition()
        spec["site_values"] = {}
        site: dict[str, Any] = {"input": {"adapter": "csv", "record_key": "id", "case_source": "cases", "sources": {"cases": {"path": "not-present.csv", "cardinality": "1:1"}}, "fields": {"case.number": {"source": "cases", "column": "value"}}}}
        fields = input_index(spec)["fields"]
        check_site_shape(site, spec, fields)
        site["input"]["fields"]["case.number"]["source"] = "unknown"
        with self.assertRaisesRegex(ValueError, "unknown reference"):
            check_site_shape(site, spec, fields)

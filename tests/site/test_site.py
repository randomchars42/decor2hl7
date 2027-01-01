"""Site validation does not read actual source data."""
import unittest
from decor2hl7.site.validation import check_site_configuration

class SiteTests(unittest.TestCase):
    def test_locators_require_explicitly_configured_source(self) -> None:
        model = {"fields": {"a": {"type": "text"}}}
        site = {"input": {"case_source": "cases", "sources": {"cases": {"file": "not-present.csv"}}}}
        self.assertEqual(check_site_configuration(model, {"identifier_roots": [], "site_values": {}}, {"fields": {"a": "cases:value"}},
                                                  {}, site), [])
        errors = check_site_configuration(model, {"identifier_roots": [], "site_values": {}}, {"fields": {"a": "unknown:value"}}, {}, site)
        self.assertTrue(any("unknown source" in error for error in errors))

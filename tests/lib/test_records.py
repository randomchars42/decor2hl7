from __future__ import annotations

import unittest
from decor2hl7.lib.records import normalized_record


class RecordTests(unittest.TestCase):
    def test_normalized_occurrences_preserve_identity_and_reject_bad_shapes(self) -> None:
        raw = {'key': 'case', 'problems': [], 'data': {'group': [{'key': 'g1', 'data': {'code': {'code': 'A', 'codeSystem': '1.2.3'}}}]}}
        record = normalized_record(raw)
        self.assertIs(record, raw)
        self.assertEqual(record['data']['group'][0]['key'], 'g1')
        with self.assertRaises(ValueError):
            normalized_record({'key': 'case', 'problems': [], 'instances': {'group': [None]}})

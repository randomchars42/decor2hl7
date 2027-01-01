from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest



class CleanupInvariantTests(unittest.TestCase):
    def test_mapping_products_are_independent_of_process_hash_seed(self) -> None:
        project = Path(__file__).resolve().parents[2]
        fixture = project / "tests/fixtures/mapping-order.py"
        outputs = []
        for seed in ("1", "42", "123"):
            result = subprocess.run(
                [sys.executable, str(fixture)],
                env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(project / "src")},
                capture_output=True, text=True, check=True,
            )
            outputs.append(result.stdout)
        self.assertTrue(outputs[0])
        self.assertEqual(outputs[0], outputs[1])
        self.assertEqual(outputs[0], outputs[2])

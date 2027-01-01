from __future__ import annotations

import ast
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import unittest


class ImportTests(unittest.TestCase):
    @staticmethod
    def _run_isolated(source_text: str) -> subprocess.CompletedProcess[str]:
        environment = os.environ.copy()
        source = Path(__file__).resolve().parents[2] / "src"
        environment["PYTHONPATH"] = os.pathsep.join(filter(None, (
            str(source), environment.get("PYTHONPATH", ""),
        )))
        return subprocess.run(
            [sys.executable, "-c", source_text],
            check=False,
            capture_output=True,
            text=True,
            env=environment,
        )

    def test_data_import_does_not_initialize_template_or_renderer(self) -> None:
        result = self._run_isolated(
            "import sys; "
            "from decor2hl7.runtime import input as data; "
            "assert data.__name__ == 'decor2hl7.runtime.input'; "
            "assert not ({'decor2hl7.runtime.plans', 'decor2hl7.runtime.render', 'decor2hl7.runtime.template'} & sys.modules.keys())"
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_specification_validation_does_not_import_art_decor_xml_parser(self) -> None:
        result = self._run_isolated(
            "import sys; "
            "from decor2hl7.specification import validation as validate; "
            "assert validate.__name__ == 'decor2hl7.specification.validation'; "
            "assert 'decor2hl7.specification.retrieval.xml' not in sys.modules"
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_render_and_deployment_compiler_do_not_import_formal_validation(self) -> None:
        result = self._run_isolated(
            "import sys; "
            "from decor2hl7.runtime import render; "
            "from decor2hl7.site import deployment; "
            "assert not any(name.startswith('decor2hl7.specification') "
            "for name in sys.modules)"
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_workflow_imports_do_not_cross_stage_boundaries(self) -> None:
        source = Path(__file__).resolve().parents[2] / "src"
        stages = {"specification", "site", "runtime"}
        composed = {"decor2hl7.cli", "decor2hl7.__main__"}
        for path in (source / "decor2hl7").rglob("*.py"):
            module = ".".join(path.relative_to(source).with_suffix("").parts)
            if module in composed or module.startswith("decor2hl7.integration."):
                continue
            owner = module.split(".")[1]
            package = module.rsplit(".", 1)[0]
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                imports = []
                if isinstance(node, ast.Import):
                    imports = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    prefix = importlib.util.resolve_name(
                        "." * node.level + (node.module or ""), package,
                    ) if node.level else node.module
                    imports = [f"{prefix}.{alias.name}" for alias in node.names]
                for imported in imports:
                    target = imported.split(".")
                    if len(target) >= 2 and target[0] == "decor2hl7" and target[1] in stages:
                        self.assertEqual(target[1], owner, f"{module} imports {imported}")
                    if target[:2] == ["decor2hl7", "integration"]:
                        self.fail(f"{module} imports integration setup: {imported}")
                    if target[:2] == ["decor2hl7", "cda"]:
                        self.fail(f"{module} imports obsolete CDA package: {imported}")

    def test_stage_entry_points_do_not_import_other_workflow_packages(self) -> None:
        stages = ("specification", "site", "runtime")
        for stage in stages:
            with self.subTest(stage=stage):
                forbidden = {f"decor2hl7.{other}" for other in stages if other != stage}
                if stage == "site":
                    forbidden.update({"decor2hl7.runtime.plans", "decor2hl7.lib.execution_template", "decor2hl7.lib.records"})
                if stage != "runtime":
                    forbidden.update({"decor2hl7.runtime.input", "decor2hl7.runtime.csv"})
                result = self._run_isolated(
                    "import sys; "
                    f"import decor2hl7.{stage}.cli; "
                    f"assert not ({forbidden!r} & sys.modules.keys())"
                )
                self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()

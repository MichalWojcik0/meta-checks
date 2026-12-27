"""
tests/test_walk_dependencies.py

Unit tests for generic/walk_dependencies.py:
- JS/TS relative import resolution and fan-in/fan-out metrics
- Python AST import resolution and cycle detection
- Graphviz DOT generation
"""

from __future__ import annotations

import importlib.util
import shutil
import tempfile
import unittest
from pathlib import Path

WALKER_PATH = Path(__file__).resolve().parents[1] / "generic" / "walk_dependencies.py"
_SPEC = importlib.util.spec_from_file_location("walk_dependencies", WALKER_PATH)
assert _SPEC is not None and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)
analyze_dependencies = _MOD.analyze_dependencies
generate_dot = _MOD.generate_dot


class TestWalkDependencies(unittest.TestCase):
    """Validates generic dependency walking and DOT generation."""

    def setUp(self) -> None:
        self.test_dir = Path(tempfile.mkdtemp(prefix="walk_deps_test_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def _write(self, rel_path: str, content: str) -> None:
        fpath = self.test_dir / rel_path
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(content, encoding="utf-8")

    def test_js_imports_and_reuse_metrics(self) -> None:
        self._write("shared/util.js", "export const x = 1;\n")
        self._write("app/a.js", "import { x } from '../shared/util';\nconsole.log(x);\n")
        self._write("app/b.js", "const u = require('../shared/util');\n")

        analysis = analyze_dependencies(self.test_dir)
        self.assertEqual(analysis["stats"]["totalFiles"], 3)
        self.assertEqual(analysis["stats"]["totalEdges"], 2)
        self.assertEqual(analysis["stats"]["cycleCount"], 0)

        by_id = {n["id"]: n for n in analysis["nodes"]}
        self.assertEqual(by_id["shared/util.js"]["fanIn"], 2)
        self.assertEqual(by_id["app/a.js"]["fanOut"], 1)

        dot = generate_dot(analysis, title="Test JS")
        self.assertIn("digraph", dot)
        self.assertIn('"app/a.js" -> "shared/util.js";', dot)

    def test_python_cycle_detection(self) -> None:
        self._write("pkg/__init__.py", "")
        self._write("pkg/a.py", "from pkg import b\n")
        self._write("pkg/b.py", "from pkg import a\n")

        analysis = analyze_dependencies(self.test_dir)
        self.assertEqual(analysis["stats"]["cycleCount"], 1)
        self.assertEqual(analysis["cycles"], [["pkg/a.py", "pkg/b.py"]])

        dot = generate_dot(analysis)
        self.assertIn('style="dashed"', dot)
        self.assertIn("#DC2626", dot)


if __name__ == "__main__":
    unittest.main()

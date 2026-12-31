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
load_depcruise_json = _MOD.load_depcruise_json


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

    def test_code_sharing_layers_and_imported_lines(self) -> None:
        tools_root = self.test_dir / "Tools"
        self._write("Tools/common/shared/http/res.js", "line1\nline2\nline3\nline4\n")
        self._write("Tools/common/vault.js", "const r = require('./shared/http/res');\nline2\n")
        self._write("Tools/my-tool/app.js", "const v = require('../common/vault');\nconst r = require('../common/shared/http/res');\n")

        analysis = analyze_dependencies(tools_root)
        by_id = {n["id"]: n for n in analysis["nodes"]}
        self.assertEqual(by_id["common/shared/http/res.js"]["layer"], "repo-common")
        self.assertEqual(by_id["common/vault.js"]["layer"], "tool-common")
        self.assertEqual(by_id["my-tool/app.js"]["layer"], "tool")
        self.assertEqual(by_id["my-tool/app.js"]["lines"], 2)
        self.assertEqual(by_id["my-tool/app.js"]["importedLines"], 6)

        sharing_nodes = {n["id"]: n for n in analysis["sharing"]["nodes"]}
        self.assertIn("my-tool", sharing_nodes)
        self.assertIn("tool-common", sharing_nodes)
        self.assertIn("repo-common/http", sharing_nodes)
        self.assertGreater(analysis["sharing"]["summary"]["sharedCommonLines"], 0)

    def test_load_depcruise_json_normalizes_graph(self) -> None:
        self._write("src/a.js", "import './b';\nline2\n")
        self._write("src/b.js", "export const b = 1;\nline2\nline3\n")
        depcruise_path = self.test_dir / "depcruise.json"
        depcruise_path.write_text(
            '{"modules":[{"source":"src/a.js","dependencies":[{"resolved":"src/b.js"}]},{"source":"src/b.js","dependencies":[]}],"summary":{"violations":[]}}',
            encoding="utf-8",
        )
        analysis = load_depcruise_json(depcruise_path, self.test_dir)
        self.assertIsNotNone(analysis)
        assert analysis is not None
        self.assertEqual(analysis["engine"], "depcruise")
        by_id = {n["id"]: n for n in analysis["nodes"]}
        self.assertEqual(by_id["src/a.js"]["lines"], 2)
        self.assertEqual(by_id["src/a.js"]["importedLines"], 3)

    def test_abstraction_depth_span_and_io_mixing(self) -> None:
        self._write("leaf.js", "export const x = 1;\n")
        self._write("mid.js", "import { x } from './leaf';\nexport const y = x + 1;\n")
        self._write(
            "top.js",
            "import fs from 'fs';\nimport { x } from './leaf';\nimport { y } from './mid';\nconsole.log(fs, x, y);\n",
        )

        analysis = analyze_dependencies(self.test_dir)
        by_id = {n["id"]: n for n in analysis["nodes"]}
        self.assertEqual(by_id["leaf.js"]["depth"], 0)
        self.assertEqual(by_id["mid.js"]["depth"], 1)
        self.assertEqual(by_id["top.js"]["depth"], 2)
        self.assertEqual(by_id["top.js"]["abstractionSpan"], 1)
        self.assertEqual(by_id["top.js"]["ioImports"], ["fs"])
        self.assertTrue(by_id["top.js"]["mixesIoAndOrchestration"])
        mixed_ids = [m["id"] for m in analysis["mixedAbstraction"]]
        self.assertIn("top.js", mixed_ids)


if __name__ == "__main__":
    unittest.main()

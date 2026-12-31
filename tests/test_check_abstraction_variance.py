"""Unit tests for python/check_abstraction_variance.py."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from python.check_abstraction_variance import inspect_file


class TestCheckAbstractionVariance(unittest.TestCase):
    """Validates intra-file abstraction variance detection on Python files."""

    def setUp(self) -> None:
        self.test_dir = Path(tempfile.mkdtemp(prefix="abs_var_test_"))

    def tearDown(self) -> None:
        shutil.rmtree(self.test_dir, ignore_errors=True)

    def test_flags_mixed_orchestrator_and_leaf_mechanics(self) -> None:
        fpath = self.test_dir / "mixed.py"
        fpath.write_text(
            "\n".join([
                "def orchestrate(items):",
                "    validated = validate_items(items)",
                "    enriched = enrich_items(validated)",
                "    persist_results(enriched)",
                "    return format_summary(enriched)",
                "",
                "def publish(items):",
                "    payload = build_payload(items)",
                "    sign_payload(payload)",
                "    send_payload(payload)",
                "    return audit_publish(payload)",
                "",
                "def parse_raw_bytes(buf):",
                "    out = []",
                "    for i in range(len(buf)):",
                "        item = buf[i]",
                "        if isinstance(item, bytes):",
                "            out.append(item.strip())",
                "    return out",
                "",
            ]),
            encoding="utf-8",
        )
        res = inspect_file(fpath)
        self.assertIsNotNone(res)
        assert res is not None
        self.assertTrue(res["isMixed"])
        self.assertGreaterEqual(res["spread"], 0.55)
        self.assertEqual(res["minFunc"], "parse_raw_bytes")

    def test_uniform_helpers_not_flagged(self) -> None:
        fpath = self.test_dir / "uniform.py"
        fpath.write_text(
            "\n".join([
                "def step_one(data):",
                "    a = clean_data(data)",
                "    b = normalize_data(a)",
                "    c = validate_data(b)",
                "    return c",
                "",
                "def step_two(data):",
                "    a = transform_data(data)",
                "    b = enrich_data(a)",
                "    c = tag_data(b)",
                "    return c",
                "",
                "def step_three(data):",
                "    a = serialize_data(data)",
                "    b = compress_data(a)",
                "    c = checksum_data(b)",
                "    return c",
                "",
            ]),
            encoding="utf-8",
        )
        res = inspect_file(fpath)
        self.assertIsNotNone(res)
        assert res is not None
        self.assertFalse(res["isMixed"])


if __name__ == "__main__":
    unittest.main()

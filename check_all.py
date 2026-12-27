"""
check_all.py

Consolidated meta checker executing repository quality gates:
1. Strict Emoji Ban compliance
2. File hygiene & length thresholds (< 500 lines) and inline CSS/JS rules
3. Type annotation completeness check across non-test Python sources
4. AST code hygiene (UTF-8 BOM, unused imports, bare excepts, mutable defaults, parameter line layout)
5. Python dependency graph build check
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Callable

REPO_ROOT = Path(__file__).resolve().parent
if str(REPO_ROOT.parent) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT.parent))
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from generic.check_emojis import check_files as check_emojis
from generic.file_hygiene import run_meta_checks
from python.check_ast import run_checks as check_ast
from python.check_type_annotations import check_type_annotations
from python.visualize_dependencies import build_dependency_graph


def check_hygiene(root_dir: Path) -> int:
    """Verifies file length limits (< 500 lines) and flags unmuted inline CSS/JS."""
    res = run_meta_checks(str(root_dir))
    if not res["is_passed"]:
        print("[FAIL] File hygiene checks failed:")
        for lv in res["length_violations"]:
            print(f"  - [RED FLAG] {lv['message']}")
        for iv in res["inline_violations"]:
            print(f"  - [INLINE] {iv['message']}")
        return 1
    print("[PASS] File hygiene verified (scanned files compliant with line thresholds and asset policies).")
    return 0


def check_dependency_graph(root_dir: Path) -> int:
    """Verifies internal Python dependency graph can be constructed cleanly."""
    try:
        graph = build_dependency_graph(root_dir)
    except (OSError, SyntaxError, UnicodeDecodeError) as ex:
        print(f"[FAIL] Could not build dependency graph: {ex}")
        return 1
    print(f"[PASS] Dependency graph built ({len(graph)} Python modules).")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Run repository meta-checks quality gates.")
    parser.add_argument("--root", default=".", help="Target repository root (defaults to current directory)")
    args = parser.parse_args()
    target_root = Path(args.root).resolve()

    print("====================================================================")
    print(f"Meta Checks Quality Verification Suite ({target_root.name})")
    print("====================================================================")

    static_gates: list[tuple[str, Callable[[], int]]] = [
        ("Gate 1: Strict Emoji Ban Compliance", lambda: check_emojis(target_root)),
        ("Gate 2: File Hygiene & Asset Policies", lambda: check_hygiene(target_root)),
        ("Gate 3: Type Annotation Completeness", lambda: check_type_annotations(target_root)),
        ("Gate 4: AST Integrity and Code Hygiene", lambda: check_ast(str(target_root))),
        ("Gate 5: Dependency Graph Integrity", lambda: check_dependency_graph(target_root)),
    ]
    for header, gate in static_gates:
        print(f"\n--- {header} ---")
        if gate() != 0:
            return 1

    print("\n====================================================================")
    print("[SUCCESS] All repository quality gates passed.")
    print("====================================================================")
    return 0


if __name__ == "__main__":
    sys.exit(main())

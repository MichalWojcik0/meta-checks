"""
meta_checks.python.check_abstraction_variance

AST-based intra-file abstraction variance checker for Python code.
Flags files that mix high-level orchestrators (high delegation ratio) with
low-level mechanic functions (loops, subscripting, regex/I/O primitives).
"""

from __future__ import annotations

import ast
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

_PRIMITIVE_CALL_NAMES: Set[str] = {
    "abs",
    "all",
    "any",
    "append",
    "bool",
    "dict",
    "enumerate",
    "extend",
    "float",
    "get",
    "int",
    "isinstance",
    "items",
    "join",
    "keys",
    "len",
    "list",
    "lower",
    "max",
    "min",
    "open",
    "pop",
    "print",
    "range",
    "replace",
    "round",
    "set",
    "sorted",
    "split",
    "str",
    "strip",
    "tuple",
    "upper",
    "values",
    "zip",
}

_PRIMITIVE_MODULE_PREFIXES: Set[str] = {
    "json",
    "os",
    "pathlib",
    "re",
    "shutil",
    "sqlite3",
    "subprocess",
    "sys",
}

_MIN_FUNC_LINES = 5
_MIN_FUNCS_PER_FILE = 3
_SPREAD_THRESHOLD = 0.55
_STDEV_THRESHOLD = 0.20


def _call_name(node: ast.Call) -> Tuple[str, str]:
    """Returns (root_object_or_empty, callable_name) for an ast.Call node."""
    if isinstance(node.func, ast.Name):
        return "", node.func.id
    if isinstance(node.func, ast.Attribute):
        root = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
        return root, node.func.attr
    return "", ""


def _measure_function(node: ast.FunctionDef | ast.AsyncFunctionDef) -> Dict[str, Any]:
    """Measures delegation calls vs low-level primitive operations in a function."""
    start_line = node.lineno
    end_line = node.end_lineno or start_line
    line_count = (end_line - start_line) + 1

    delegation_calls = 0
    primitive_ops = 0

    for sub in ast.walk(node):
        if isinstance(sub, (ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith)):
            primitive_ops += 1
        elif isinstance(sub, (ast.Subscript, ast.Slice)):
            primitive_ops += 1
        elif isinstance(sub, ast.Call):
            root_obj, fn_name = _call_name(sub)
            is_primitive_module = root_obj in _PRIMITIVE_MODULE_PREFIXES
            is_primitive_builtin = fn_name in _PRIMITIVE_CALL_NAMES
            if is_primitive_module or is_primitive_builtin:
                primitive_ops += 1
            elif fn_name:
                delegation_calls += 1

    total = delegation_calls + primitive_ops
    ratio = round(delegation_calls / total, 2) if total > 0 else 0.0
    return {
        "name": node.name,
        "lines": line_count,
        "delegationCalls": delegation_calls,
        "primitiveOps": primitive_ops,
        "delegationRatio": ratio,
    }


def inspect_file(file_path: Path) -> Optional[Dict[str, Any]]:
    """Inspects a Python file and returns variance metrics if >= 3 non-trivial functions exist."""
    try:
        content = file_path.read_text(encoding="utf-8-sig")
        tree = ast.parse(content, filename=str(file_path))
    except (OSError, SyntaxError, UnicodeDecodeError):
        return None

    measured: List[Dict[str, Any]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            info = _measure_function(node)
            if info["lines"] >= _MIN_FUNC_LINES:
                measured.append(info)

    if len(measured) < _MIN_FUNCS_PER_FILE:
        return None

    ratios = [m["delegationRatio"] for m in measured]
    min_fn = min(measured, key=lambda m: (m["delegationRatio"], m["name"]))
    max_fn = max(measured, key=lambda m: (m["delegationRatio"], m["name"]))
    spread = round(max_fn["delegationRatio"] - min_fn["delegationRatio"], 2)
    stdev = round(statistics.pstdev(ratios), 2)
    is_mixed = spread >= _SPREAD_THRESHOLD and stdev >= _STDEV_THRESHOLD

    return {
        "path": str(file_path),
        "funcCount": len(measured),
        "spread": spread,
        "stdev": stdev,
        "minFunc": min_fn["name"],
        "minRatio": min_fn["delegationRatio"],
        "maxFunc": max_fn["name"],
        "maxRatio": max_fn["delegationRatio"],
        "isMixed": is_mixed,
    }


def run_checks(root_dir: str = "src") -> int:
    """Scans Python files under root_dir and prints intra-file abstraction variance findings."""
    target_path = Path(root_dir)
    py_files = sorted(target_path.rglob("*.py"))
    flagged: List[Dict[str, Any]] = []

    for py_file in py_files:
        if "tests" in py_file.parts or "__pycache__" in py_file.parts:
            continue
        res = inspect_file(py_file)
        if res is not None and res["isMixed"]:
            flagged.append(res)

    if not flagged:
        sys.stdout.write(f"[PASS] Intra-file abstraction variance clean across {len(py_files)} Python files.\n")
        return 0

    flagged.sort(key=lambda r: (-r["spread"], -r["stdev"], r["path"]))
    sys.stdout.write(f"[WARN] Found {len(flagged)} file(s) with high intra-file abstraction variance:\n")
    for item in flagged:
        sys.stdout.write(
            f"  - {item['path']} (spread={item['spread']}, stdev={item['stdev']}, "
            f"funcs={item['funcCount']}, {item['minFunc']}={item['minRatio']}..{item['maxFunc']}={item['maxRatio']})\n"
        )
    return 1


if __name__ == "__main__":
    target = sys.argv[1] if len(sys.argv) > 1 else "src"
    sys.exit(run_checks(target))

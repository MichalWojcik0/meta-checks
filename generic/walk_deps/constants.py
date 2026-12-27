"""Shared constants and extension sets for generic dependency walking."""

from __future__ import annotations

from typing import List, Set, Tuple

IGNORED_DIRS: Set[str] = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "__pycache__",
    "node_modules",
    "dist",
    "build",
    "out",
    "coverage",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dependency-analysis",
    "complexity-analysis",
    "vendor",
}

PY_EXTENSIONS: Tuple[str, ...] = (".py",)
JS_EXTENSIONS: Tuple[str, ...] = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx")
GO_EXTENSIONS: Tuple[str, ...] = (".go",)
ALL_EXTENSIONS: Tuple[str, ...] = PY_EXTENSIONS + JS_EXTENSIONS + GO_EXTENSIONS

CLUSTER_PALETTE: List[Tuple[str, str]] = [
    ("#E0F2FE", "#0284C7"),
    ("#DCFCE7", "#16A34A"),
    ("#FEF3C7", "#D97706"),
    ("#F3E8FF", "#9333EA"),
    ("#FFE4E6", "#E11D48"),
    ("#F1F5F9", "#475569"),
    ("#E0E7FF", "#4F46E5"),
    ("#CCFBF1", "#0D9488"),
]

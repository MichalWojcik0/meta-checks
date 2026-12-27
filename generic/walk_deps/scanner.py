"""Filesystem traversal and line counting utilities for dependency walking."""

from __future__ import annotations

import os
from pathlib import Path
from typing import List, Set, Tuple

from walk_deps.constants import ALL_EXTENSIONS, IGNORED_DIRS


def is_ignored_path(rel_parts: Tuple[str, ...]) -> bool:
    """Returns True if any directory segment is in IGNORED_DIRS."""
    for part in rel_parts[:-1]:
        if part in IGNORED_DIRS:
            return True
    return False


def collect_source_files(root_dir: Path) -> List[Path]:
    """Collects all supported Python, JS/TS, and Go source files under root_dir, following junctions safely."""
    files: List[Path] = []
    visited_real_dirs: Set[Path] = set()
    abs_root = Path(os.path.abspath(str(root_dir)))
    for dirpath, dirnames, filenames in os.walk(abs_root, followlinks=True):
        real_dir = Path(dirpath).resolve()
        if real_dir in visited_real_dirs:
            dirnames[:] = []
            continue
        visited_real_dirs.add(real_dir)
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        for fname in sorted(filenames):
            if fname.endswith(ALL_EXTENSIONS):
                fpath = Path(dirpath) / fname
                rel_parts = fpath.relative_to(abs_root).parts
                if not is_ignored_path(rel_parts):
                    files.append(fpath)
    return files


def count_lines(file_path: Path) -> int:
    """Counts lines in a source file safely."""
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0

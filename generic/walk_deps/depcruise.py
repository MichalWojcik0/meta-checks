"""Loader and normalizer for dependency-cruiser JSON reports."""

from __future__ import annotations

import json
import os
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Optional, Set

from walk_deps.graph_metrics import finalize_analysis
from walk_deps.scanner import count_lines


def _is_safe_rel_source(src: str, resolved_root: Path, abs_root: Path) -> bool:
    """Rejects absolute paths, parent-directory traversal, and paths escaping abs_root."""
    if not src or src.startswith("node_modules/"):
        return False
    posix = PurePosixPath(src)
    if posix.is_absolute() or ".." in posix.parts:
        return False
    try:
        candidate = (abs_root / src).resolve()
        candidate.relative_to(resolved_root)
    except (OSError, ValueError):
        return False
    return True


def load_depcruise_json(depcruise_path: Path, root_dir: Path) -> Optional[Dict[str, Any]]:
    """Loads dependency-cruiser JSON output and normalizes it into the unified analysis schema."""
    if not depcruise_path.is_file():
        return None
    try:
        raw = json.loads(depcruise_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, json.JSONDecodeError):
        return None

    modules = raw.get("modules")
    if not isinstance(modules, list):
        return None

    abs_root = Path(os.path.abspath(str(root_dir)))
    resolved_root = abs_root.resolve()
    known_rel_paths: Set[str] = set()
    edges_map: Dict[str, Set[str]] = {}
    external_map: Dict[str, Set[str]] = {}
    lines_map: Dict[str, int] = {}

    for mod in modules:
        src = str(mod.get("source", "")).replace("\\", "/")
        if not _is_safe_rel_source(src, resolved_root, abs_root):
            continue
        known_rel_paths.add(src)
        lines_map[src] = count_lines(abs_root / src)
        edges_map[src] = set()
        external_map[src] = set()

    for mod in modules:
        src = str(mod.get("source", "")).replace("\\", "/")
        if src not in known_rel_paths:
            continue
        for dep in mod.get("dependencies", []):
            resolved = str(dep.get("resolved", "")).replace("\\", "/")
            if resolved in known_rel_paths and resolved != src:
                edges_map[src].add(resolved)
            elif dep.get("module"):
                external_map[src].add(str(dep["module"]))

    summary = raw.get("summary", {})
    violations = summary.get("violations", []) if isinstance(summary, dict) else []
    return finalize_analysis(
        root_label=str(abs_root),
        root_name=abs_root.name,
        known_rel_paths=known_rel_paths,
        edges_map=edges_map,
        external_map=external_map,
        lines_map=lines_map,
        engine="depcruise",
        violations=violations,
    )

"""Subdivided dependency walker package."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, Set

from walk_deps.constants import (
    ALL_EXTENSIONS,
    CLUSTER_PALETTE,
    GO_EXTENSIONS,
    IGNORED_DIRS,
    JS_EXTENSIONS,
    PY_EXTENSIONS,
)
from walk_deps.depcruise import load_depcruise_json
from walk_deps.extractors import (
    build_go_package_index,
    build_python_module_map,
    discover_go_modules,
    extract_go_imports,
    extract_js_imports,
    extract_python_imports,
)
from walk_deps.graph_metrics import finalize_analysis
from walk_deps.render import generate_dot, render_svg_from_dot
from walk_deps.scanner import collect_source_files, count_lines


def analyze_dependencies(root_dir: Path) -> Dict[str, Any]:
    """Walks root_dir and builds a language-agnostic dependency graph with quality metrics."""
    abs_root = Path(os.path.abspath(str(root_dir)))
    files = collect_source_files(abs_root)
    known_rel_paths = {f.relative_to(abs_root).as_posix() for f in files}
    py_mod_map = build_python_module_map(files, abs_root)
    go_modules = discover_go_modules(abs_root)
    go_pkg_index = build_go_package_index(files, abs_root)

    edges_map: Dict[str, Set[str]] = {}
    external_map: Dict[str, Set[str]] = {}
    lines_map: Dict[str, int] = {}

    for fpath in files:
        rel_path = fpath.relative_to(abs_root).as_posix()
        lines_map[rel_path] = count_lines(fpath)
        if fpath.name.endswith(PY_EXTENSIONS):
            internal, external = extract_python_imports(fpath, abs_root, py_mod_map)
        elif fpath.name.endswith(GO_EXTENSIONS):
            internal, external = extract_go_imports(fpath, go_modules, go_pkg_index)
        else:
            internal, external = extract_js_imports(fpath, abs_root, known_rel_paths)

        internal.discard(rel_path)
        edges_map[rel_path] = internal
        external_map[rel_path] = external

    return finalize_analysis(
        root_label=str(abs_root),
        root_name=abs_root.name,
        known_rel_paths=known_rel_paths,
        edges_map=edges_map,
        external_map=external_map,
        lines_map=lines_map,
        engine="walker",
    )


__all__ = [
    "ALL_EXTENSIONS",
    "CLUSTER_PALETTE",
    "GO_EXTENSIONS",
    "IGNORED_DIRS",
    "JS_EXTENSIONS",
    "PY_EXTENSIONS",
    "analyze_dependencies",
    "collect_source_files",
    "generate_dot",
    "load_depcruise_json",
    "render_svg_from_dot",
]

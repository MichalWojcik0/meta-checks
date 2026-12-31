"""Dependency-layer depth, I/O-primitive detection, and abstraction-span metrics."""

from __future__ import annotations

from typing import Any, Dict, List, Set

IO_PRIMITIVE_MODULES: Set[str] = {
    "aiohttp",
    "axios",
    "child_process",
    "database/sql",
    "dgram",
    "fs",
    "fs/promises",
    "http",
    "http.client",
    "https",
    "httpx",
    "io",
    "net",
    "net/http",
    "os",
    "os/exec",
    "path",
    "pathlib",
    "requests",
    "shutil",
    "socket",
    "sqlite3",
    "subprocess",
    "urllib",
}


def extract_io_imports(external_imports: Set[str]) -> List[str]:
    """Returns sorted external imports that match low-level I/O or OS primitives."""
    matched: Set[str] = set()
    for raw in external_imports:
        cleaned = raw.strip()
        if cleaned.startswith("node:"):
            cleaned = cleaned[5:]
        root_pkg = cleaned.split(".")[0]
        if cleaned in IO_PRIMITIVE_MODULES or root_pkg in IO_PRIMITIVE_MODULES:
            matched.add(cleaned)
    return sorted(matched)


def compute_node_depths(
    known_rel_paths: Set[str],
    edges_map: Dict[str, Set[str]],
) -> Dict[str, int]:
    """Computes topological depth per file (0 = leaf, higher = orchestrator)."""
    depths: Dict[str, int] = {}
    visiting: Set[str] = set()

    def dfs(node_id: str) -> int:
        if node_id in depths:
            return depths[node_id]
        if node_id in visiting:
            return 0
        visiting.add(node_id)
        max_child = -1
        for dep in edges_map.get(node_id, set()):
            if dep in known_rel_paths and dep != node_id and dep not in visiting:
                child_depth = dfs(dep)
                if child_depth > max_child:
                    max_child = child_depth
        visiting.remove(node_id)
        depth = max_child + 1 if max_child >= 0 else 0
        depths[node_id] = depth
        return depth

    for rel_path in sorted(known_rel_paths):
        dfs(rel_path)
    return depths


def compute_abstraction_metrics(
    known_rel_paths: Set[str],
    edges_map: Dict[str, Set[str]],
    external_map: Dict[str, Set[str]],
) -> Dict[str, Dict[str, Any]]:
    """Computes per-file depth, abstractionSpan, ioImports, and mixesIoAndOrchestration."""
    depths = compute_node_depths(known_rel_paths, edges_map)
    metrics: Dict[str, Dict[str, Any]] = {}

    for rel_path in sorted(known_rel_paths):
        deps = edges_map.get(rel_path, set())
        callee_depths = [depths[d] for d in deps if d in depths and d != rel_path]
        abstraction_span = (max(callee_depths) - min(callee_depths)) if len(callee_depths) >= 2 else 0
        io_imports = extract_io_imports(external_map.get(rel_path, set()))
        depth = depths.get(rel_path, 0)
        mixes_io_and_orchestration = len(io_imports) > 0 and depth >= 2

        metrics[rel_path] = {
            "depth": depth,
            "abstractionSpan": abstraction_span,
            "ioImports": io_imports,
            "mixesIoAndOrchestration": mixes_io_and_orchestration,
        }
    return metrics

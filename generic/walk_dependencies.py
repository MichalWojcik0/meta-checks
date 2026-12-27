"""
generic/walk_dependencies.py

Zero-dependency static dependency walker and Graphviz DOT/SVG generator.
Supports Python (AST) and JS/TS/MJS/CJS (import/require) across any repository
without requiring project-specific configuration.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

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

JS_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]"""
    r"""|require\(\s*['"]([^'"]+)['"]\s*\)"""
    r"""|import\(\s*['"]([^'"]+)['"]\s*\)"""
)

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


def _is_ignored_path(rel_parts: Tuple[str, ...]) -> bool:
    """Returns True if any directory segment is in IGNORED_DIRS."""
    for part in rel_parts[:-1]:
        if part in IGNORED_DIRS:
            return True
    return False


def collect_source_files(root_dir: Path) -> List[Path]:
    """Collects all supported Python and JS/TS source files under root_dir, following junctions safely."""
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
                if not _is_ignored_path(rel_parts):
                    files.append(fpath)
    return files


def _count_lines(file_path: Path) -> int:
    """Counts lines in a source file safely."""
    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            return sum(1 for _ in f)
    except OSError:
        return 0


def _resolve_js_import(
    specifier: str,
    source_file: Path,
    root_dir: Path,
    known_rel_paths: Set[str],
) -> Optional[str]:
    """Resolves a relative JS/TS import specifier to a known relative path (preserving junctions)."""
    if not specifier.startswith("."):
        return None
    abs_root = os.path.abspath(str(root_dir))
    candidate_str = os.path.normpath(os.path.join(str(source_file.parent), specifier))
    rel_base = os.path.relpath(candidate_str, abs_root).replace("\\", "/")
    if rel_base.startswith(".."):
        return None

    if rel_base in known_rel_paths:
        return rel_base
    for ext in JS_EXTENSIONS:
        with_ext = f"{rel_base}{ext}"
        if with_ext in known_rel_paths:
            return with_ext
    for ext in JS_EXTENSIONS:
        index_candidate = f"{rel_base}/index{ext}"
        if index_candidate in known_rel_paths:
            return index_candidate
    return None


def _extract_js_imports(
    file_path: Path,
    root_dir: Path,
    known_rel_paths: Set[str],
) -> Tuple[Set[str], Set[str]]:
    """Extracts internal and external imports from a JS/TS file."""
    internal: Set[str] = set()
    external: Set[str] = set()
    try:
        content = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return internal, external

    for match in JS_IMPORT_RE.finditer(content):
        specifier = match.group(1) or match.group(2) or match.group(3)
        if not specifier:
            continue
        if specifier.startswith("."):
            resolved = _resolve_js_import(specifier, file_path, root_dir, known_rel_paths)
            if resolved:
                internal.add(resolved)
        else:
            pkg_name = specifier.split("/")[0] if not specifier.startswith("@") else "/".join(specifier.split("/")[:2])
            external.add(pkg_name)
    return internal, external


def _build_python_module_map(files: List[Path], root_dir: Path) -> Dict[str, str]:
    """Maps dotted Python module names to relative file paths."""
    mod_map: Dict[str, str] = {}
    for fpath in files:
        if not fpath.name.endswith(PY_EXTENSIONS):
            continue
        rel_posix = fpath.relative_to(root_dir).as_posix()
        parts = list(fpath.relative_to(root_dir).parts)
        parts[-1] = parts[-1][:-3]
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            mod_map[".".join(parts)] = rel_posix
    return mod_map


def _resolve_python_module(
    mod_name: str,
    py_mod_map: Dict[str, str],
) -> Optional[str]:
    """Resolves a dotted Python module name to a known relative file path."""
    if mod_name in py_mod_map:
        return py_mod_map[mod_name]
    parts = mod_name.split(".")
    while len(parts) > 1:
        parts.pop()
        prefix = ".".join(parts)
        if prefix in py_mod_map:
            return py_mod_map[prefix]
    return None


def _extract_python_imports(
    file_path: Path,
    root_dir: Path,
    py_mod_map: Dict[str, str],
) -> Tuple[Set[str], Set[str]]:
    """Extracts internal and external imports from a Python file using AST."""
    internal: Set[str] = set()
    external: Set[str] = set()
    try:
        source = file_path.read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(source, filename=str(file_path))
    except (OSError, SyntaxError):
        return internal, external

    pkg_parts = list(file_path.relative_to(root_dir).parts)[:-1]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                resolved = _resolve_python_module(alias.name, py_mod_map)
                if resolved:
                    internal.add(resolved)
                else:
                    external.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            base_mod: Optional[str] = None
            if node.level and node.level > 0:
                steps = node.level - 1
                if steps <= len(pkg_parts):
                    base_parts = pkg_parts[: len(pkg_parts) - steps]
                    base_mod = ".".join(base_parts + ([mod] if mod else []))
            elif mod:
                base_mod = mod

            if base_mod:
                matched_alias = False
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    candidate = f"{base_mod}.{alias.name}"
                    resolved_alias = _resolve_python_module(candidate, py_mod_map)
                    if resolved_alias:
                        internal.add(resolved_alias)
                        matched_alias = True
                if not matched_alias:
                    resolved = _resolve_python_module(base_mod, py_mod_map)
                    if resolved:
                        internal.add(resolved)
                    elif not (node.level and node.level > 0):
                        external.add(base_mod.split(".")[0])
    return internal, external


GO_SINGLE_IMPORT_RE = re.compile(r'^\s*import\s+(?:[A-Za-z0-9_.]+\s+)?"([^"]+)"', re.MULTILINE)
GO_BLOCK_IMPORT_RE = re.compile(r'import\s*\((.*?)\)', re.DOTALL)
GO_IMPORT_PATH_RE = re.compile(r'"([^"]+)"')


def _discover_go_modules(root_dir: Path) -> Dict[str, str]:
    """Maps Go module paths declared in go.mod files under root_dir to relative directory paths."""
    mod_dirs: Dict[str, str] = {}
    abs_root = Path(os.path.abspath(str(root_dir)))
    for dirpath, dirnames, filenames in os.walk(abs_root, followlinks=True):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        if "go.mod" not in filenames:
            continue
        mod_file = Path(dirpath) / "go.mod"
        try:
            content = mod_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel_dir = Path(dirpath).relative_to(abs_root).as_posix()
        rel_dir = "" if rel_dir == "." else rel_dir
        for line in content.splitlines():
            stripped = line.split("//", 1)[0].strip()
            if stripped.startswith("module "):
                mod_name = stripped[len("module "):].strip().strip('"')
                if mod_name:
                    mod_dirs[mod_name] = rel_dir
            elif stripped.startswith("replace ") and "=>" in stripped:
                left, right = stripped[len("replace "):].split("=>", 1)
                mod_name = left.strip().split()[0].strip('"')
                target = right.strip().split()[0].strip('"')
                if mod_name and (target.startswith(".") or target.startswith("/")):
                    resolved_target = Path(os.path.normpath(os.path.join(dirpath, target)))
                    try:
                        target_rel = resolved_target.relative_to(abs_root).as_posix()
                        mod_dirs[mod_name] = "" if target_rel == "." else target_rel
                    except ValueError:
                        # Outside root_dir: keep analysis isolated
                        pass
    return mod_dirs


def _build_go_package_index(files: List[Path], root_dir: Path) -> Dict[str, str]:
    """Maps relative package directory paths to a representative Go file within that package."""
    pkg_files: Dict[str, List[str]] = defaultdict(list)
    for fpath in files:
        if not fpath.name.endswith(GO_EXTENSIONS):
            continue
        rel_posix = fpath.relative_to(root_dir).as_posix()
        pkg_dir = Path(rel_posix).parent.as_posix()
        pkg_dir = "" if pkg_dir == "." else pkg_dir
        pkg_files[pkg_dir].append(rel_posix)

    pkg_rep: Dict[str, str] = {}
    for pkg_dir, flist in pkg_files.items():
        non_test = [f for f in sorted(flist) if not f.endswith("_test.go")]
        pkg_rep[pkg_dir] = non_test[0] if non_test else sorted(flist)[0]
    return pkg_rep


def _extract_go_imports(
    file_path: Path,
    go_modules: Dict[str, str],
    go_pkg_index: Dict[str, str],
) -> Tuple[Set[str], Set[str]]:
    """Extracts internal and external imports from a Go source file."""
    internal: Set[str] = set()
    external: Set[str] = set()
    try:
        content = file_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return internal, external

    specifiers: List[str] = []
    for match in GO_SINGLE_IMPORT_RE.finditer(content):
        specifiers.append(match.group(1))
    for block_match in GO_BLOCK_IMPORT_RE.finditer(content):
        block = block_match.group(1)
        for raw_line in block.splitlines():
            cleaned = raw_line.split("//", 1)[0]
            path_match = GO_IMPORT_PATH_RE.search(cleaned)
            if path_match:
                specifiers.append(path_match.group(1))

    sorted_mods = sorted(go_modules.keys(), key=len, reverse=True)
    for spec in specifiers:
        matched_internal = False
        for mod_name in sorted_mods:
            if spec == mod_name or spec.startswith(f"{mod_name}/"):
                suffix = spec[len(mod_name):].lstrip("/")
                base_dir = go_modules[mod_name]
                pkg_rel = f"{base_dir}/{suffix}".strip("/") if base_dir else suffix
                target_file = go_pkg_index.get(pkg_rel)
                if target_file:
                    internal.add(target_file)
                    matched_internal = True
                break
        if not matched_internal:
            external.add(spec.split("/")[0])
    return internal, external


def _find_cycles(edges_map: Dict[str, Set[str]]) -> List[List[str]]:
    """Finds strongly connected components with >1 node (or self-loops) via Tarjan's algorithm."""
    index_counter = [0]
    indices: Dict[str, int] = {}
    lowlink: Dict[str, int] = {}
    stack: List[str] = []
    on_stack: Set[str] = set()
    cycles: List[List[str]] = []

    def strongconnect(node: str) -> None:
        indices[node] = index_counter[0]
        lowlink[node] = index_counter[0]
        index_counter[0] += 1
        stack.append(node)
        on_stack.add(node)

        for dep in sorted(edges_map.get(node, set())):
            if dep not in indices:
                strongconnect(dep)
                lowlink[node] = min(lowlink[node], lowlink[dep])
            elif dep in on_stack:
                lowlink[node] = min(lowlink[node], indices[dep])

        if lowlink[node] == indices[node]:
            scc: List[str] = []
            while True:
                w = stack.pop()
                on_stack.remove(w)
                scc.append(w)
                if w == node:
                    break
            if len(scc) > 1:
                cycles.append(sorted(scc))

    for n in sorted(edges_map.keys()):
        if n not in indices:
            strongconnect(n)
    return cycles


def _classify_layer(rel_path: str, root_name: str) -> Tuple[str, str]:
    """Classifies a relative file path into (layer, package) for code-sharing analysis."""
    parts = rel_path.split("/")
    lower_parts = [p.lower() for p in parts]

    # Case 1: Vault root (notes) -> Tools/common/shared/...
    if len(parts) >= 4 and lower_parts[0] == "tools" and lower_parts[1] == "common" and lower_parts[2] == "shared":
        sub = parts[3] if len(parts) > 4 else "root"
        return "repo-common", f"repo-common/{sub}"
    if len(parts) >= 3 and lower_parts[0] == "tools" and lower_parts[1] == "common":
        return "tool-common", "tool-common"
    if len(parts) >= 2 and lower_parts[0] == "tools":
        return "tool", parts[1]
    if len(parts) >= 2 and lower_parts[0] == "projects":
        return "project", f"Projects/{parts[1]}"

    # Case 2: Tools root -> common/shared/...
    if root_name.lower() == "tools":
        if len(parts) >= 3 and lower_parts[0] == "common" and lower_parts[1] == "shared":
            sub = parts[2] if len(parts) > 3 else "root"
            return "repo-common", f"repo-common/{sub}"
        if len(parts) >= 2 and lower_parts[0] == "common":
            return "tool-common", "tool-common"
        if len(parts) >= 2:
            return "tool", parts[0]

    # Case 3: c:/repos/common root
    if root_name.lower() == "common":
        sub = parts[0] if len(parts) > 1 else "root"
        return "repo-common", f"repo-common/{sub}"

    cluster = parts[0] if len(parts) > 1 else "(root)"
    return "other", cluster


def _compute_transitive_imports(start_id: str, edges_map: Dict[str, Set[str]]) -> Set[str]:
    """Returns all transitively reachable internal dependencies for start_id."""
    visited: Set[str] = set()
    stack: List[str] = list(edges_map.get(start_id, set()))
    while stack:
        curr = stack.pop()
        if curr == start_id or curr in visited:
            continue
        visited.add(curr)
        for nxt in edges_map.get(curr, set()):
            if nxt != start_id and nxt not in visited:
                stack.append(nxt)
    return visited


def _build_sharing_graph(
    nodes: List[Dict[str, Any]],
    edges: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Aggregates file-level dependencies into a package/layer code-sharing graph."""
    node_by_id = {n["id"]: n for n in nodes}
    pkg_map: Dict[str, Dict[str, Any]] = {}

    for node in nodes:
        pkg = node["package"]
        if pkg not in pkg_map:
            pkg_map[pkg] = {
                "id": pkg,
                "name": pkg,
                "layer": node["layer"],
                "fileCount": 0,
                "lines": 0,
                "importedTargets": {},
                "fanInTargets": set(),
            }
        entry = pkg_map[pkg]
        entry["fileCount"] += 1
        entry["lines"] += node["lines"]

    edge_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for edge in edges:
        src_node = node_by_id.get(edge["source"])
        tgt_node = node_by_id.get(edge["target"])
        if not src_node or not tgt_node:
            continue
        src_pkg = src_node["package"]
        tgt_pkg = tgt_node["package"]
        if src_pkg == tgt_pkg:
            continue

        pkg_map[src_pkg]["importedTargets"][tgt_node["id"]] = {
            "id": tgt_node["id"],
            "lines": tgt_node["lines"],
            "layer": tgt_node["layer"],
            "package": tgt_pkg,
        }
        pkg_map[tgt_pkg]["fanInTargets"].add(src_pkg)

        key = (src_pkg, tgt_pkg)
        if key not in edge_map:
            edge_map[key] = {
                "source": src_pkg,
                "target": tgt_pkg,
                "importCount": 0,
                "targetFiles": {},
                "isCrossLayer": src_node["layer"] != tgt_node["layer"],
            }
        edge_entry = edge_map[key]
        edge_entry["importCount"] += 1
        edge_entry["targetFiles"][tgt_node["id"]] = tgt_node["lines"]

    pkg_nodes: List[Dict[str, Any]] = []
    total_lines = 0
    tool_common_lines = 0
    repo_common_lines = 0
    shared_imported_ids: Set[str] = set()

    for pkg_id in sorted(pkg_map.keys()):
        entry = pkg_map[pkg_id]
        imported_list = sorted(entry["importedTargets"].values(), key=lambda x: (-x["lines"], x["id"]))
        imported_lines = sum(item["lines"] for item in imported_list)
        total_lines += entry["lines"]
        if entry["layer"] == "tool-common":
            tool_common_lines += entry["lines"]
        elif entry["layer"] == "repo-common":
            repo_common_lines += entry["lines"]
        for item in imported_list:
            if item["layer"] in ("tool-common", "repo-common"):
                shared_imported_ids.add(item["id"])

        pkg_nodes.append({
            "id": pkg_id,
            "name": entry["name"],
            "layer": entry["layer"],
            "fileCount": entry["fileCount"],
            "lines": entry["lines"],
            "importedLines": imported_lines,
            "fanIn": len(entry["fanInTargets"]),
            "fanOut": len(imported_list),
            "importedModules": imported_list,
        })

    pkg_edges: List[Dict[str, Any]] = []
    for key in sorted(edge_map.keys()):
        edge_entry = edge_map[key]
        shared_lines = sum(edge_entry["targetFiles"].values())
        pkg_edges.append({
            "source": edge_entry["source"],
            "target": edge_entry["target"],
            "importCount": edge_entry["importCount"],
            "sharedLines": shared_lines,
            "isCrossLayer": edge_entry["isCrossLayer"],
        })

    shared_common_lines = sum(
        node_by_id[fid]["lines"] for fid in shared_imported_ids if fid in node_by_id
    )
    sharing_ratio = round((shared_common_lines / total_lines) * 100, 1) if total_lines > 0 else 0.0

    return {
        "nodes": pkg_nodes,
        "edges": pkg_edges,
        "summary": {
            "totalLines": total_lines,
            "toolCommonLines": tool_common_lines,
            "repoCommonLines": repo_common_lines,
            "sharedCommonLines": shared_common_lines,
            "sharingRatio": sharing_ratio,
        },
    }


def _finalize_analysis(
    root_label: str,
    root_name: str,
    known_rel_paths: Set[str],
    edges_map: Dict[str, Set[str]],
    external_map: Dict[str, Set[str]],
    lines_map: Dict[str, int],
    engine: str,
    violations: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Builds the unified analysis payload from collected edges and line counts."""
    fan_in: Dict[str, int] = defaultdict(int)
    for rel_path, deps in edges_map.items():
        for dep in deps:
            fan_in[dep] += 1

    cycles = _find_cycles(edges_map)
    cycle_nodes: Set[str] = set()
    for scc in cycles:
        cycle_nodes.update(scc)

    layer_by_id: Dict[str, str] = {}
    pkg_by_id: Dict[str, str] = {}
    for rel_path in known_rel_paths:
        layer, pkg = _classify_layer(rel_path, root_name)
        layer_by_id[rel_path] = layer
        pkg_by_id[rel_path] = pkg

    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    for rel_path in sorted(known_rel_paths):
        parts = rel_path.split("/")
        cluster = parts[0] if len(parts) > 1 else "(root)"
        deps = sorted(edges_map.get(rel_path, set()))
        transitive_deps = _compute_transitive_imports(rel_path, edges_map)
        imported_modules = [
            {
                "id": dep,
                "lines": lines_map.get(dep, 0),
                "layer": layer_by_id.get(dep, "other"),
                "package": pkg_by_id.get(dep, "(root)"),
            }
            for dep in deps
        ]
        imported_lines = sum(m["lines"] for m in imported_modules)
        transitive_imported_lines = sum(lines_map.get(dep, 0) for dep in transitive_deps)

        nodes.append({
            "id": rel_path,
            "label": parts[-1],
            "cluster": cluster,
            "layer": layer_by_id[rel_path],
            "package": pkg_by_id[rel_path],
            "lines": lines_map.get(rel_path, 0),
            "importedLines": imported_lines,
            "transitiveImportedLines": transitive_imported_lines,
            "importedModules": imported_modules,
            "fanIn": fan_in.get(rel_path, 0),
            "fanOut": len(deps),
            "externalCount": len(external_map.get(rel_path, set())),
            "inCycle": rel_path in cycle_nodes,
        })
        for dep in deps:
            is_cycle_edge = rel_path in cycle_nodes and dep in cycle_nodes
            edges.append({
                "source": rel_path,
                "target": dep,
                "targetLines": lines_map.get(dep, 0),
                "isCycle": is_cycle_edge,
            })

    total_nodes = len(nodes)
    total_edges = len(edges)
    avg_fan_out = round(total_edges / total_nodes, 2) if total_nodes > 0 else 0.0
    most_reused = sorted(nodes, key=lambda n: (-n["fanIn"], n["id"]))[:5]
    highest_coupling = sorted(nodes, key=lambda n: (-n["fanOut"], -n["lines"], n["id"]))[:5]
    sharing = _build_sharing_graph(nodes, edges)

    result: Dict[str, Any] = {
        "root": root_label,
        "engine": engine,
        "stats": {
            "totalFiles": total_nodes,
            "totalEdges": total_edges,
            "cycleCount": len(cycles),
            "avgFanOut": avg_fan_out,
        },
        "mostReused": [n for n in most_reused if n["fanIn"] > 0],
        "highestCoupling": [n for n in highest_coupling if n["fanOut"] > 0],
        "cycles": cycles,
        "nodes": nodes,
        "edges": edges,
        "sharing": sharing,
    }
    if violations is not None:
        result["violations"] = violations
    return result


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
    known_rel_paths: Set[str] = set()
    edges_map: Dict[str, Set[str]] = {}
    external_map: Dict[str, Set[str]] = {}
    lines_map: Dict[str, int] = {}

    for mod in modules:
        src = str(mod.get("source", "")).replace("\\", "/")
        if not src or src.startswith("node_modules/"):
            continue
        known_rel_paths.add(src)
        lines_map[src] = _count_lines(abs_root / src)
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
    return _finalize_analysis(
        root_label=str(abs_root),
        root_name=abs_root.name,
        known_rel_paths=known_rel_paths,
        edges_map=edges_map,
        external_map=external_map,
        lines_map=lines_map,
        engine="depcruise",
        violations=violations,
    )


def analyze_dependencies(root_dir: Path) -> Dict[str, Any]:
    """Walks root_dir and builds a language-agnostic dependency graph with quality metrics."""
    abs_root = Path(os.path.abspath(str(root_dir)))
    files = collect_source_files(abs_root)
    known_rel_paths = {f.relative_to(abs_root).as_posix() for f in files}
    py_mod_map = _build_python_module_map(files, abs_root)
    go_modules = _discover_go_modules(abs_root)
    go_pkg_index = _build_go_package_index(files, abs_root)

    edges_map: Dict[str, Set[str]] = {}
    external_map: Dict[str, Set[str]] = {}
    lines_map: Dict[str, int] = {}

    for fpath in files:
        rel_path = fpath.relative_to(abs_root).as_posix()
        lines_map[rel_path] = _count_lines(fpath)
        if fpath.name.endswith(PY_EXTENSIONS):
            internal, external = _extract_python_imports(fpath, abs_root, py_mod_map)
        elif fpath.name.endswith(GO_EXTENSIONS):
            internal, external = _extract_go_imports(fpath, go_modules, go_pkg_index)
        else:
            internal, external = _extract_js_imports(fpath, abs_root, known_rel_paths)

        internal.discard(rel_path)
        edges_map[rel_path] = internal
        external_map[rel_path] = external

    return _finalize_analysis(
        root_label=str(abs_root),
        root_name=abs_root.name,
        known_rel_paths=known_rel_paths,
        edges_map=edges_map,
        external_map=external_map,
        lines_map=lines_map,
        engine="walker",
    )


def _escape_dot(text: str) -> str:
    """Escapes quotes and backslashes for Graphviz DOT labels."""
    return text.replace("\\", "\\\\").replace('"', '\\"')


def generate_dot(analysis: Dict[str, Any], title: Optional[str] = None) -> str:
    """Generates a Graphviz DOT string from dependency analysis results."""
    root_name = Path(analysis["root"]).name or "project"
    graph_title = _escape_dot(title or f"{root_name} Dependencies")
    lines: List[str] = [
        f'digraph "{_escape_dot(root_name)}" {{',
        '    rankdir="LR";',
        '    splines=true;',
        '    nodesep=0.35;',
        '    ranksep=0.6;',
        '    node [shape=box, style="rounded,filled", fontname="Segoe UI, Helvetica, Arial", fontsize=10];',
        '    edge [fontname="Segoe UI, Helvetica, Arial", fontsize=8, color="#64748B"];',
        f'    label="{graph_title}";',
        '    labelloc="t";',
        '    fontsize=14;',
        "",
    ]

    clusters: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for node in analysis["nodes"]:
        clusters[node["cluster"]].append(node)

    for idx, cluster_name in enumerate(sorted(clusters.keys())):
        fill_color, border_color = CLUSTER_PALETTE[idx % len(CLUSTER_PALETTE)]
        cluster_id = re.sub(r"[^a-zA-Z0-9_]", "_", cluster_name)
        lines.append(f'    subgraph "cluster_{cluster_id}" {{')
        lines.append(f'        label="{_escape_dot(cluster_name)}";')
        lines.append('        style="filled,rounded";')
        lines.append(f'        fillcolor="{fill_color}";')
        lines.append(f'        color="{border_color}";')

        for node in clusters[cluster_name]:
            node_fill = "#FEE2E2" if node["inCycle"] else ("#FEF3C7" if node["lines"] > 250 else "#FFFFFF")
            node_border = "#DC2626" if node["inCycle"] else ("#D97706" if node["fanIn"] >= 3 else "#94A3B8")
            penwidth = "2" if node["fanIn"] >= 3 or node["inCycle"] else "1"
            label = f"{node['label']}\\n{node['lines']}L | in:{node['fanIn']} out:{node['fanOut']}"
            lines.append(
                f'        "{_escape_dot(node["id"])}" '
                f'[label="{_escape_dot(label)}", fillcolor="{node_fill}", color="{node_border}", penwidth={penwidth}];'
            )
        lines.append("    }")
        lines.append("")

    for edge in analysis["edges"]:
        src = _escape_dot(edge["source"])
        tgt = _escape_dot(edge["target"])
        if edge["isCycle"]:
            lines.append(f'    "{src}" -> "{tgt}" [color="#DC2626", penwidth=2.0, style="dashed"];')
        else:
            lines.append(f'    "{src}" -> "{tgt}";')

    lines.append("}")
    return "\n".join(lines)


def render_svg_from_dot(dot_content: str) -> str:
    """Pipes DOT content through Graphviz `dot -Tsvg` and returns SVG markup."""
    dot_exe = shutil.which("dot")
    if not dot_exe:
        raise RuntimeError('Graphviz "dot" executable not found on PATH.')
    proc = subprocess.run(
        [dot_exe, "-Tsvg"],
        input=dot_content,
        text=True,
        capture_output=True,
        timeout=15,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Graphviz dot failed: {proc.stderr.strip()}")
    return proc.stdout


def main() -> int:
    parser = argparse.ArgumentParser(description="Generic dependency walker and Graphviz DOT/SVG generator.")
    parser.add_argument("--root", default=".", help="Target repository or directory root")
    parser.add_argument("--format", choices=["json", "dot", "svg", "bundle"], default="dot", help="Output format")
    parser.add_argument("--out", default=None, help="Optional output file path (defaults to stdout)")
    parser.add_argument("--title", default=None, help="Optional graph title")
    parser.add_argument("--depcruise", default=None, help="Optional path to dependency-cruiser JSON report")
    parser.add_argument("--prefer-depcruise", action="store_true", help="Use dependency-analysis/depcruise.json if present")
    args = parser.parse_args()

    target_root = Path(os.path.abspath(args.root))
    if not target_root.is_dir():
        print(f"Error: target root is not a directory: {target_root}", file=sys.stderr)
        return 1

    analysis: Optional[Dict[str, Any]] = None
    if args.depcruise:
        analysis = load_depcruise_json(Path(args.depcruise), target_root)
    elif args.prefer_depcruise:
        default_depcruise = target_root / "dependency-analysis" / "depcruise.json"
        analysis = load_depcruise_json(default_depcruise, target_root)

    if analysis is None:
        analysis = analyze_dependencies(target_root)
    dot_content = generate_dot(analysis, title=args.title)

    if args.format == "dot":
        output_text = dot_content
    elif args.format == "json":
        output_text = json.dumps(analysis, indent=2)
    elif args.format == "svg":
        output_text = render_svg_from_dot(dot_content)
    else:
        svg_text: Optional[str] = None
        svg_error: Optional[str] = None
        try:
            svg_text = render_svg_from_dot(dot_content)
        except RuntimeError as ex:
            svg_error = str(ex)
        bundle = {
            "root": analysis["root"],
            "engine": analysis.get("engine", "walker"),
            "stats": analysis["stats"],
            "mostReused": analysis["mostReused"],
            "highestCoupling": analysis["highestCoupling"],
            "cycles": analysis["cycles"],
            "nodes": analysis["nodes"],
            "edges": analysis["edges"],
            "sharing": analysis.get("sharing", {}),
            "violations": analysis.get("violations", []),
            "dot": dot_content,
            "svg": svg_text,
            "svgError": svg_error,
        }
        output_text = json.dumps(bundle, indent=2)

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output_text, encoding="utf-8")
    else:
        sys.stdout.write(output_text)
    return 0


if __name__ == "__main__":
    sys.exit(main())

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
}

PY_EXTENSIONS: Tuple[str, ...] = (".py",)
JS_EXTENSIONS: Tuple[str, ...] = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx")
ALL_EXTENSIONS: Tuple[str, ...] = PY_EXTENSIONS + JS_EXTENSIONS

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
    """Collects all supported Python and JS/TS source files under root_dir."""
    files: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
        for fname in sorted(filenames):
            if fname.endswith(ALL_EXTENSIONS):
                fpath = Path(dirpath) / fname
                rel_parts = fpath.relative_to(root_dir).parts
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
    """Resolves a relative JS/TS import specifier to a known relative path."""
    if not specifier.startswith("."):
        return None
    base_dir = source_file.parent
    candidate = (base_dir / specifier).resolve()
    try:
        rel_base = candidate.relative_to(root_dir.resolve()).as_posix()
    except ValueError:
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


def analyze_dependencies(root_dir: Path) -> Dict[str, Any]:
    """Walks root_dir and builds a language-agnostic dependency graph with quality metrics."""
    resolved_root = root_dir.resolve()
    files = collect_source_files(resolved_root)
    known_rel_paths = {f.relative_to(resolved_root).as_posix() for f in files}
    py_mod_map = _build_python_module_map(files, resolved_root)

    edges_map: Dict[str, Set[str]] = {}
    external_map: Dict[str, Set[str]] = {}
    lines_map: Dict[str, int] = {}
    fan_in: Dict[str, int] = defaultdict(int)

    for fpath in files:
        rel_path = fpath.relative_to(resolved_root).as_posix()
        lines_map[rel_path] = _count_lines(fpath)
        if fpath.name.endswith(PY_EXTENSIONS):
            internal, external = _extract_python_imports(fpath, resolved_root, py_mod_map)
        else:
            internal, external = _extract_js_imports(fpath, resolved_root, known_rel_paths)

        internal.discard(rel_path)
        edges_map[rel_path] = internal
        external_map[rel_path] = external
        for dep in internal:
            fan_in[dep] += 1

    cycles = _find_cycles(edges_map)
    cycle_nodes: Set[str] = set()
    for scc in cycles:
        cycle_nodes.update(scc)

    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    for rel_path in sorted(known_rel_paths):
        parts = rel_path.split("/")
        cluster = parts[0] if len(parts) > 1 else "(root)"
        deps = sorted(edges_map.get(rel_path, set()))
        nodes.append({
            "id": rel_path,
            "label": parts[-1],
            "cluster": cluster,
            "lines": lines_map.get(rel_path, 0),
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
                "isCycle": is_cycle_edge,
            })

    total_nodes = len(nodes)
    total_edges = len(edges)
    avg_fan_out = round(total_edges / total_nodes, 2) if total_nodes > 0 else 0.0
    most_reused = sorted(nodes, key=lambda n: (-n["fanIn"], n["id"]))[:5]
    highest_coupling = sorted(nodes, key=lambda n: (-n["fanOut"], -n["lines"], n["id"]))[:5]

    return {
        "root": str(resolved_root),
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
    }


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
    args = parser.parse_args()

    target_root = Path(args.root).resolve()
    if not target_root.is_dir():
        print(f"Error: target root is not a directory: {target_root}", file=sys.stderr)
        return 1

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
            "stats": analysis["stats"],
            "mostReused": analysis["mostReused"],
            "highestCoupling": analysis["highestCoupling"],
            "cycles": analysis["cycles"],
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

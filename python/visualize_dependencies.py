"""
meta_checks.python.visualize_dependencies

Generic Graphviz DOT dependency visualizer and configurable architectural silo validator.
Extracts AST-level internal Python dependencies across a repository, optionally validates
forbidden cross-module silo rules, and exports Graphviz DOT graphs.
"""

from __future__ import annotations

import argparse
import ast
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

IGNORED_DIRS: Set[str] = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    "tests",
    "node_modules",
    "dist",
    "build",
}


def _collect_python_modules(repo_root: Path) -> Dict[str, Path]:
    """Maps dotted module IDs to Python file paths under repo_root."""
    modules: Dict[str, Path] = {}
    for py_file in repo_root.rglob("*.py"):
        if any(part in IGNORED_DIRS for part in py_file.parts):
            continue
        parts = list(py_file.relative_to(repo_root).parts)
        if parts[-1].endswith(".py"):
            parts[-1] = parts[-1][:-3]
        if parts[-1] == "__init__":
            parts = parts[:-1]
        if parts:
            modules[".".join(parts)] = py_file
    return modules


def extract_internal_imports(
    file_path: Path,
    repo_root: Path,
    known_modules: Optional[Set[str]] = None,
) -> Set[str]:
    """Parses a Python file and returns imported internal module paths."""
    with open(file_path, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read(), filename=str(file_path))

    imported: Set[str] = set()
    pkg_parts = list(file_path.relative_to(repo_root).parts)[:-1]

    def _add_if_known(candidate: str) -> None:
        if known_modules is None:
            imported.add(candidate)
            return
        if candidate in known_modules:
            imported.add(candidate)
            return
        parts = candidate.split(".")
        while len(parts) > 1:
            parts.pop()
            prefix = ".".join(parts)
            if prefix in known_modules:
                imported.add(prefix)
                return

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _add_if_known(alias.name)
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
                matched = False
                for alias in node.names:
                    if alias.name != "*":
                        candidate = f"{base_mod}.{alias.name}"
                        if known_modules is None or candidate in known_modules:
                            _add_if_known(candidate)
                            matched = True
                if not matched:
                    _add_if_known(base_mod)
    return imported


def build_dependency_graph(repo_root: Path) -> Dict[str, Set[str]]:
    """Constructs a directed module dependency mapping for all Python files in repo_root."""
    resolved_root = repo_root.resolve()
    modules = _collect_python_modules(resolved_root)
    known = set(modules.keys())
    graph: Dict[str, Set[str]] = {}
    for mod_id, py_file in sorted(modules.items()):
        deps = extract_internal_imports(py_file, resolved_root, known_modules=known)
        deps.discard(mod_id)
        graph[mod_id] = deps
    return graph


def verify_silo_rules(
    graph: Dict[str, Set[str]],
    silo_rules: Optional[Dict[str, Iterable[str]]] = None,
) -> List[str]:
    """Verifies configurable architectural silo rules: {source_prefix: [forbidden_prefixes]}."""
    if not silo_rules:
        return []
    violations: List[str] = []
    for mod_id, dependencies in sorted(graph.items()):
        for source_prefix, forbidden_prefixes in silo_rules.items():
            if mod_id != source_prefix and not mod_id.startswith(source_prefix + "."):
                continue
            for dep in sorted(dependencies):
                for forbidden in forbidden_prefixes:
                    if dep == forbidden or dep.startswith(forbidden + "."):
                        violations.append(
                            f"Silo Violation: '{mod_id}' imports forbidden module '{dep}' (rule: {source_prefix} !-> {forbidden})"
                        )
    return violations


def generate_dot_graph(
    graph: Dict[str, Set[str]],
    title: str = "Python Module Dependency Graph",
    silo_rules: Optional[Dict[str, Iterable[str]]] = None,
) -> str:
    """Generates a Graphviz DOT representation of the dependency graph grouped by top-level package."""
    lines: List[str] = [
        'digraph "module_dependencies" {',
        '    rankdir="TB";',
        '    splines=ortho;',
        '    node [shape=box, style="rounded,filled", fontname="Segoe UI, Helvetica, Arial", fontsize=10];',
        '    edge [fontname="Segoe UI, Helvetica, Arial", fontsize=8, color="#64748B"];',
        f'    label="{title}";',
        '    labelloc="t";',
        '    fontsize=14;\n',
    ]

    clusters: Dict[str, List[str]] = defaultdict(list)
    for mod in sorted(graph.keys()):
        top = mod.split(".")[0] if "." in mod else "(root)"
        clusters[top].append(mod)

    palette = ["#E0F2FE", "#FEF3C7", "#DCFCE7", "#F3E8FF", "#FFE4E6", "#F1F5F9"]
    for idx, (cluster_name, mods) in enumerate(sorted(clusters.items())):
        fill_color = palette[idx % len(palette)]
        cluster_id = cluster_name.replace("-", "_").replace("(", "").replace(")", "")
        lines.append(
            f'    subgraph "cluster_{cluster_id}" {{\n'
            f'        label="{cluster_name}";\n'
            f'        style="filled,rounded";\n'
            f'        fillcolor="{fill_color}";\n'
            f'        color="#94A3B8";\n'
        )
        for m in mods:
            lines.append(f'        "{m}" [label="{m}", fillcolor="#FFFFFF", color="#CBD5E1"];')
        lines.append("    }\n")

    violation_edges: Set[tuple[str, str]] = set()
    if silo_rules:
        for mod_id, deps in graph.items():
            for source_prefix, forbidden_prefixes in silo_rules.items():
                if mod_id != source_prefix and not mod_id.startswith(source_prefix + "."):
                    continue
                for dep in deps:
                    if any(dep == f or dep.startswith(f + ".") for f in forbidden_prefixes):
                        violation_edges.add((mod_id, dep))

    lines.append("    # Dependency Edges")
    for src_mod, deps in sorted(graph.items()):
        for dep in sorted(deps):
            target = dep if dep in graph else next((c for c in graph if dep.startswith(c)), None)
            if target and target != src_mod:
                if (src_mod, target) in violation_edges:
                    lines.append(f'    "{src_mod}" -> "{target}" [color="#DC2626", penwidth=2.5, style="dashed", label="VIOLATION"];')
                else:
                    lines.append(f'    "{src_mod}" -> "{target}";')
    lines.append("}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate Python module dependency graph.")
    parser.add_argument("--repo-root", default=".", help="Path to repository root")
    parser.add_argument("--dot-out", default=None, help="Target path to write .dot output file")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    graph = build_dependency_graph(repo_root)
    dot_content = generate_dot_graph(graph, title=f"{repo_root.name} Dependencies")

    output_path = args.dot_out or str(repo_root / "test_output" / "dependency_graph.dot")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(dot_content)

    print(f"Generated dependency DOT graph at: {output_path} ({len(graph)} modules)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

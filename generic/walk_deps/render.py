"""Graphviz DOT and SVG rendering for dependency analysis results."""

from __future__ import annotations

import re
import shutil
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from walk_deps.constants import CLUSTER_PALETTE


def escape_dot(text: str) -> str:
    """Escapes quotes, backslashes, and newlines for Graphviz DOT labels."""
    return (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
    )


def generate_dot(analysis: Dict[str, Any], title: Optional[str] = None) -> str:
    """Generates a Graphviz DOT string from dependency analysis results."""
    root_name = Path(analysis["root"]).name or "project"
    graph_title = escape_dot(title or f"{root_name} Dependencies")
    lines: List[str] = [
        f'digraph "{escape_dot(root_name)}" {{',
        '    rankdir="LR";',
        "    splines=true;",
        "    nodesep=0.35;",
        "    ranksep=0.6;",
        '    node [shape=box, style="rounded,filled", fontname="Segoe UI, Helvetica, Arial", fontsize=10];',
        '    edge [fontname="Segoe UI, Helvetica, Arial", fontsize=8, color="#64748B"];',
        f'    label="{graph_title}";',
        '    labelloc="t";',
        "    fontsize=14;",
        "",
    ]

    clusters: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for node in analysis["nodes"]:
        clusters[node["cluster"]].append(node)

    for idx, cluster_name in enumerate(sorted(clusters.keys())):
        fill_color, border_color = CLUSTER_PALETTE[idx % len(CLUSTER_PALETTE)]
        cluster_id = re.sub(r"[^a-zA-Z0-9_]", "_", cluster_name)
        lines.append(f'    subgraph "cluster_{cluster_id}" {{')
        lines.append(f'        label="{escape_dot(cluster_name)}";')
        lines.append('        style="filled,rounded";')
        lines.append(f'        fillcolor="{fill_color}";')
        lines.append(f'        color="{border_color}";')

        for node in clusters[cluster_name]:
            node_fill = "#FEE2E2" if node["inCycle"] else ("#FEF3C7" if node["lines"] > 250 else "#FFFFFF")
            node_border = "#DC2626" if node["inCycle"] else ("#D97706" if node["fanIn"] >= 3 else "#94A3B8")
            penwidth = "2" if node["fanIn"] >= 3 or node["inCycle"] else "1"
            label = f"{node['label']}\\n{node['lines']}L | in:{node['fanIn']} out:{node['fanOut']}"
            lines.append(
                f'        "{escape_dot(node["id"])}" '
                f'[label="{escape_dot(label)}", fillcolor="{node_fill}", color="{node_border}", penwidth={penwidth}];'
            )
        lines.append("    }")
        lines.append("")

    for edge in analysis["edges"]:
        src = escape_dot(edge["source"])
        tgt = escape_dot(edge["target"])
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

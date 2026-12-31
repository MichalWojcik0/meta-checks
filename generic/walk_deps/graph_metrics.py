"""Graph cycle detection, layer classification, and code-sharing metrics."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from walk_deps.abstraction_metrics import compute_abstraction_metrics


def find_cycles(edges_map: Dict[str, Set[str]]) -> List[List[str]]:
    """Finds strongly connected components with >1 node via Tarjan's algorithm."""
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


def classify_layer(rel_path: str, root_name: str) -> Tuple[str, str]:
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

    if len(parts) > 2 and lower_parts[0] in ("src", "lib", "pkg", "app", "internal"):
        return "other", f"{parts[0]}/{parts[1]}"

    cluster = parts[0] if len(parts) > 1 else "(root)"
    return "other", cluster


def compute_transitive_imports(start_id: str, edges_map: Dict[str, Set[str]]) -> Set[str]:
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


def build_sharing_graph(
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


def finalize_analysis(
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
    for deps in edges_map.values():
        for dep in deps:
            fan_in[dep] += 1

    cycles = find_cycles(edges_map)
    cycle_nodes: Set[str] = set()
    for scc in cycles:
        cycle_nodes.update(scc)

    layer_by_id: Dict[str, str] = {}
    pkg_by_id: Dict[str, str] = {}
    for rel_path in known_rel_paths:
        layer, pkg = classify_layer(rel_path, root_name)
        layer_by_id[rel_path] = layer
        pkg_by_id[rel_path] = pkg

    abstraction_by_id = compute_abstraction_metrics(known_rel_paths, edges_map, external_map)

    nodes: List[Dict[str, Any]] = []
    edges: List[Dict[str, Any]] = []
    for rel_path in sorted(known_rel_paths):
        parts = rel_path.split("/")
        cluster = parts[0] if len(parts) > 1 else "(root)"
        deps = sorted(edges_map.get(rel_path, set()))
        transitive_deps = compute_transitive_imports(rel_path, edges_map)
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

        abs_info = abstraction_by_id.get(rel_path, {})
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
            "depth": abs_info.get("depth", 0),
            "abstractionSpan": abs_info.get("abstractionSpan", 0),
            "ioImports": abs_info.get("ioImports", []),
            "mixesIoAndOrchestration": abs_info.get("mixesIoAndOrchestration", False),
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
    mixed_candidates = [
        n for n in nodes if n["mixesIoAndOrchestration"] or n["abstractionSpan"] >= 2
    ]
    mixed_abstraction = sorted(
        mixed_candidates,
        key=lambda n: (-int(n["mixesIoAndOrchestration"]), -n["abstractionSpan"], -n["depth"], n["id"]),
    )[:5]
    sharing = build_sharing_graph(nodes, edges)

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
        "mixedAbstraction": mixed_abstraction,
        "cycles": cycles,
        "nodes": nodes,
        "edges": edges,
        "sharing": sharing,
    }
    if violations is not None:
        result["violations"] = violations
    return result

"""
generic/walk_dependencies.py

Zero-dependency static dependency walker and Graphviz DOT/SVG generator.
Supports Python (AST), JS/TS/MJS/CJS (import/require), and Go across any repository
without requiring project-specific configuration.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Dict, Optional

_GENERIC_DIR = str(Path(__file__).resolve().parent)
if _GENERIC_DIR not in sys.path:
    sys.path.insert(0, _GENERIC_DIR)

from walk_deps import (  # noqa: E402
    ALL_EXTENSIONS,
    CLUSTER_PALETTE,
    GO_EXTENSIONS,
    IGNORED_DIRS,
    JS_EXTENSIONS,
    PY_EXTENSIONS,
    analyze_dependencies,
    collect_source_files,
    generate_dot,
    load_depcruise_json,
    render_svg_from_dot,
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
    "main",
    "render_svg_from_dot",
]


def main() -> int:
    """CLI entrypoint for dependency walking and DOT/SVG/JSON generation."""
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

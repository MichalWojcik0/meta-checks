"""
src/meta_checks/js/check_dependencies.py

Python wrapper for running the dependency-cruiser JS/TS dependency check.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

SCRIPT_PATH = Path(__file__).resolve().with_name("check_dependencies.js")


def check_js_dependencies(
    target_root: Path,
    config_file: str = ".dependency-cruiser.cjs",
    output_dir: str = "dependency-analysis",
) -> int:
    """Runs dependency-cruiser analysis against `target_root` and returns the process exit code."""
    cmd = [
        "node",
        str(SCRIPT_PATH),
        "--root",
        str(target_root),
        "--config",
        config_file,
        "--out",
        output_dir,
    ]
    result = subprocess.run(cmd, cwd=target_root)
    return result.returncode

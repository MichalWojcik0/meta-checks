"""
meta_checks.architecture

Generic architectural dependency graph and subsystem silo checks.
"""

from ..python.visualize_dependencies import (
    build_dependency_graph,
    extract_internal_imports,
    generate_dot_graph,
    verify_silo_rules,
)

__all__ = [
    "build_dependency_graph",
    "extract_internal_imports",
    "generate_dot_graph",
    "verify_silo_rules",
]

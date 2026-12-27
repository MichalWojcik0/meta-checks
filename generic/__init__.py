"""
meta_checks.generic

Language-agnostic repository quality checks (emoji ban, file length, inline assets, dependency walker).
"""

from .check_emojis import check_files as check_emojis
from .file_hygiene import (
    DEFAULT_MAX_LINES,
    DEFAULT_MUTED_CASES,
    DEFAULT_WARN_LINES,
    MIN_JUSTIFICATION_LENGTH,
    FileInfo,
    FileLengthViolation,
    FileLengthWarning,
    InlineViolation,
    MutedCase,
    check_file_length_warnings,
    check_file_lengths,
    check_inline_css_and_js,
    run_meta_checks,
    scan_file_lengths,
    scan_inline_css_and_js,
    surface_longest_files,
)
from .walk_dependencies import analyze_dependencies, generate_dot, render_svg_from_dot

__all__ = [
    "check_emojis",
    "DEFAULT_WARN_LINES",
    "DEFAULT_MAX_LINES",
    "MIN_JUSTIFICATION_LENGTH",
    "DEFAULT_MUTED_CASES",
    "FileInfo",
    "FileLengthWarning",
    "FileLengthViolation",
    "InlineViolation",
    "MutedCase",
    "scan_file_lengths",
    "surface_longest_files",
    "check_file_lengths",
    "check_file_length_warnings",
    "scan_inline_css_and_js",
    "check_inline_css_and_js",
    "run_meta_checks",
]

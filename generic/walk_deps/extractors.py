"""Language-specific import extractors (Python AST, JS/TS regex, Go)."""

from __future__ import annotations

import ast
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from walk_deps.constants import GO_EXTENSIONS, IGNORED_DIRS, JS_EXTENSIONS, PY_EXTENSIONS

JS_IMPORT_RE = re.compile(
    r"""(?:import|export)\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]"""
    r"""|require\(\s*['"]([^'"]+)['"]\s*\)"""
    r"""|import\(\s*['"]([^'"]+)['"]\s*\)"""
)

GO_SINGLE_IMPORT_RE = re.compile(r'^\s*import\s+(?:[A-Za-z0-9_.]+\s+)?"([^"]+)"', re.MULTILINE)
GO_BLOCK_IMPORT_RE = re.compile(r"import\s*\((.*?)\)", re.DOTALL)
GO_IMPORT_PATH_RE = re.compile(r'"([^"]+)"')


def resolve_js_import(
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


def extract_js_imports(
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
            resolved = resolve_js_import(specifier, file_path, root_dir, known_rel_paths)
            if resolved:
                internal.add(resolved)
        else:
            pkg_name = specifier.split("/")[0] if not specifier.startswith("@") else "/".join(specifier.split("/")[:2])
            external.add(pkg_name)
    return internal, external


def build_python_module_map(files: List[Path], root_dir: Path) -> Dict[str, str]:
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


def resolve_python_module(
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


def extract_python_imports(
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
                resolved = resolve_python_module(alias.name, py_mod_map)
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
                    resolved_alias = resolve_python_module(candidate, py_mod_map)
                    if resolved_alias:
                        internal.add(resolved_alias)
                        matched_alias = True
                if not matched_alias:
                    resolved = resolve_python_module(base_mod, py_mod_map)
                    if resolved:
                        internal.add(resolved)
                    elif not (node.level and node.level > 0):
                        external.add(base_mod.split(".")[0])
    return internal, external


def discover_go_modules(root_dir: Path) -> Dict[str, str]:
    """Maps Go module paths declared in go.mod files under root_dir to relative directory paths."""
    mod_dirs: Dict[str, str] = {}
    visited_real_dirs: Set[Path] = set()
    abs_root = Path(os.path.abspath(str(root_dir)))
    for dirpath, dirnames, filenames in os.walk(abs_root, followlinks=True):
        real_dir = Path(dirpath).resolve()
        if real_dir in visited_real_dirs:
            dirnames[:] = []
            continue
        visited_real_dirs.add(real_dir)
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


def build_go_package_index(files: List[Path], root_dir: Path) -> Dict[str, str]:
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


def extract_go_imports(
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

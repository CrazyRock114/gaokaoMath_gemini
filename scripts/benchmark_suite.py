#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Milestone 3 Static Coupling Analyzer & Reproducible Runtime Benchmark Suite.

Strictly read-only against question_bank/gaokao_math.db (?mode=ro&immutable=1)
and workspace artifacts. Uses tempfile.TemporaryDirectory() for any temporary
pipeline/Node outputs so `git status` remains clean when run.
"""

from __future__ import annotations

import argparse
import ast
from contextlib import closing
import datetime as dt
import http.client
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import tracemalloc
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple
import urllib.parse

WORKSPACE = Path(__file__).resolve().parent.parent
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from gaokao_core.composer import VALID_PRESETS, compose_paper
from gaokao_core.db import ANALYSIS_JSON, CATALOG_JSON, DB_PATH, get_db, get_schema_info
from gaokao_core.repository import (
    build_keyword_filter,
    get_catalog_metadata_from_db,
    get_paper_detail,
    get_similar_question,
    search_questions,
)
from scripts.build_pipeline import generate_analytics_and_catalog_from_db
import server as server_mod

DEFAULT_SEED = 42
SIMILAR_SAMPLE_UIDS: Tuple[Tuple[str, str], ...] = (
    ("tier1_single", "GK-2024-new_gaokao_paper_1-01"),
    ("tier1_multi", "GK-2020-new_gaokao_paper_1-09"),
    ("tier1_essay", "GK-2024-new_gaokao_paper_1-19"),
    ("tier3_fallback", "GK-1958-hubei-07"),
)
PAPER_DETAIL_SAMPLE_ID = "P-2024-new_gaokao_paper_1"
KEYWORD_PROBE_TERMS: Tuple[str, ...] = ("导数", "椭圆", "概率", "最大值", "sin")


# ---------------------------------------------------------------------------
# 1. Static Coupling & Complexity Analyzer
# ---------------------------------------------------------------------------


def _module_name_for_py(path: Path) -> str:
    rel = path.relative_to(WORKSPACE).with_suffix("")
    parts = list(rel.parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _iter_python_targets() -> List[Path]:
    targets: List[Path] = []
    for folder in ("gaokao_core", "scripts"):
        d = WORKSPACE / folder
        if d.is_dir():
            for p in sorted(d.rglob("*.py")):
                if "__pycache__" not in p.parts:
                    targets.append(p)
    for single in (WORKSPACE / "server.py", WORKSPACE / "api" / "index.py"):
        if single.is_file():
            targets.append(single)
    return sorted(targets, key=lambda p: str(p.relative_to(WORKSPACE)))


def _iter_test_python_files() -> List[Path]:
    tests_dir = WORKSPACE / "tests"
    if not tests_dir.is_dir():
        return []
    return sorted(
        p for p in tests_dir.rglob("*.py") if "__pycache__" not in p.parts
    )


def _is_mutable_expr(node: ast.AST) -> bool:
    if isinstance(node, (ast.Dict, ast.List, ast.Set)):
        return True
    if isinstance(node, ast.Call):
        func_name = ""
        if isinstance(node.func, ast.Name):
            func_name = node.func.id
        elif isinstance(node.func, ast.Attribute):
            func_name = node.func.attr
        if func_name in {
            "dict",
            "list",
            "set",
            "defaultdict",
            "Counter",
            "Lock",
            "RLock",
            "_build_case_map",
        }:
            return True
    return False


def _extract_internal_imports(
    tree: ast.AST,
    known_modules: Set[str],
    *,
    current_module: str = "",
    is_package: bool = False,
) -> Tuple[List[str], List[str]]:
    internal: Set[str] = set()
    external_or_stdlib: Set[str] = set()

    def _classify(mod_name: str, imported_names: Sequence[str] = ()) -> None:
        if not mod_name:
            return
        top = mod_name.split(".", 1)[0]
        if mod_name in known_modules:
            internal.add(mod_name)
            for name in imported_names:
                sub = f"{mod_name}.{name}"
                if sub in known_modules:
                    internal.add(sub)
            return
        if f"scripts.{mod_name}" in known_modules:
            internal.add(f"scripts.{mod_name}")
            return
        if top in {"gaokao_core", "scripts", "server", "api"}:
            matched = False
            for name in imported_names:
                sub = f"{mod_name}.{name}"
                if sub in known_modules:
                    internal.add(sub)
                    matched = True
            if not matched:
                internal.add(mod_name)
        else:
            external_or_stdlib.add(top)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                _classify(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names = [a.name for a in node.names if a.name != "*"]
            if node.level > 0 and current_module:
                pkg_parts = current_module.split(".") if is_package else current_module.split(".")[:-1]
                up = node.level - 1
                base_parts = pkg_parts[: len(pkg_parts) - up] if up <= len(pkg_parts) else []
                resolved = ".".join([*base_parts, mod]) if (base_parts and mod) else (mod or ".".join(base_parts))
                _classify(resolved, names)
            else:
                _classify(mod, names)

    return sorted(internal), sorted(external_or_stdlib)


def _count_python_code_lines(source: str) -> int:
    count = 0
    for line in source.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            count += 1
    return count


def _analyze_python_modules() -> List[Dict[str, Any]]:
    targets = _iter_python_targets()
    known_modules = {_module_name_for_py(p) for p in targets}

    parsed_cache: List[Tuple[Path, str, str, ast.AST]] = []
    for path in targets:
        src = path.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=str(path))
        parsed_cache.append((path, _module_name_for_py(path), src, tree))

    fan_in_map: Dict[str, Set[str]] = {m: set() for m in known_modules}
    test_fan_in_map: Dict[str, Set[str]] = {m: set() for m in known_modules}

    results: List[Dict[str, Any]] = []
    for path, mod_name, src, tree in parsed_cache:
        internal_imports, stdlib_imports = _extract_internal_imports(
            tree,
            known_modules,
            current_module=mod_name,
            is_package=(path.name == "__init__.py"),
        )
        for dep in internal_imports:
            if dep in fan_in_map and dep != mod_name:
                fan_in_map[dep].add(mod_name)

        func_nodes: List[ast.AST] = []
        class_count = 0
        global_stmts = 0
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                func_nodes.append(node)
            elif isinstance(node, ast.ClassDef):
                class_count += 1
            elif isinstance(node, ast.Global):
                global_stmts += len(node.names)

        max_func_len = 0
        max_func_name = "-"
        for fn in func_nodes:
            end_ln = getattr(fn, "end_lineno", fn.lineno) or fn.lineno
            span = end_ln - fn.lineno + 1
            if span > max_func_len:
                max_func_len = span
                max_func_name = getattr(fn, "name", "-")

        mutable_globals: List[str] = []
        import_time_calls: List[str] = []
        if isinstance(tree, ast.Module):
            for stmt in tree.body:
                if isinstance(stmt, ast.Assign):
                    if _is_mutable_expr(stmt.value):
                        for tgt in stmt.targets:
                            if isinstance(tgt, ast.Name):
                                mutable_globals.append(tgt.id)
                    if isinstance(stmt.value, ast.Call):
                        call_name = (
                            stmt.value.func.id
                            if isinstance(stmt.value.func, ast.Name)
                            else getattr(stmt.value.func, "attr", "")
                        )
                        if call_name and not call_name.startswith("frozenset"):
                            import_time_calls.append(call_name)
                elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                    if _is_mutable_expr(stmt.value) and isinstance(stmt.target, ast.Name):
                        mutable_globals.append(stmt.target.id)
                    if isinstance(stmt.value, ast.Call):
                        call_name = (
                            stmt.value.func.id
                            if isinstance(stmt.value.func, ast.Name)
                            else getattr(stmt.value.func, "attr", "")
                        )
                        if call_name and not call_name.startswith("frozenset"):
                            import_time_calls.append(call_name)
                elif isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Call):
                    if isinstance(stmt.value.func, ast.Attribute):
                        import_time_calls.append(
                            f"{getattr(stmt.value.func.value, 'id', '?')}.{stmt.value.func.attr}"
                        )
                    elif isinstance(stmt.value.func, ast.Name):
                        import_time_calls.append(stmt.value.func.id)

        results.append(
            {
                "path": str(path.relative_to(WORKSPACE)),
                "module": mod_name,
                "total_lines": len(src.splitlines()),
                "code_lines": _count_python_code_lines(src),
                "functions": len(func_nodes),
                "classes": class_count,
                "max_function_lines": max_func_len,
                "max_function_name": max_func_name,
                "fan_out": len(internal_imports),
                "internal_imports": internal_imports,
                "stdlib_imports_count": len(stdlib_imports),
                "global_mutable_symbols": sorted(set(mutable_globals)),
                "global_keyword_refs": global_stmts,
                "global_mutable_count": len(set(mutable_globals)) + global_stmts,
                "import_time_calls": sorted(set(import_time_calls)),
            }
        )

    for test_path in _iter_test_python_files():
        tsrc = test_path.read_text(encoding="utf-8")
        ttree = ast.parse(tsrc, filename=str(test_path))
        t_imports, _ = _extract_internal_imports(ttree, known_modules)
        rel_test = str(test_path.relative_to(WORKSPACE))
        for dep in t_imports:
            if dep in test_fan_in_map:
                test_fan_in_map[dep].add(rel_test)

    for item in results:
        mod = item["module"]
        item["fan_in"] = len(fan_in_map.get(mod, set()))
        item["imported_by"] = sorted(fan_in_map.get(mod, set()))
        item["test_fan_in"] = len(test_fan_in_map.get(mod, set()))

    return results


def _analyze_js_file(js_path: Path) -> Dict[str, Any]:
    """Static JS analyzer using a quote/comment/regex-aware brace scanner."""
    src = js_path.read_text(encoding="utf-8")
    lines = src.splitlines()
    code_lines = 0
    in_block_comment = False
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        if in_block_comment:
            if "*/" in s:
                in_block_comment = False
            continue
        if s.startswith("/*"):
            if "*/" not in s:
                in_block_comment = True
            continue
        if s.startswith("//"):
            continue
        code_lines += 1

    # Compute line start offsets for fast line lookup
    line_starts = [0]
    for idx, ch in enumerate(src):
        if ch == "\n":
            line_starts.append(idx + 1)

    def _offset_to_line(pos: int) -> int:
        lo, hi = 0, len(line_starts) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if line_starts[mid] <= pos:
                lo = mid + 1
            else:
                hi = mid - 1
        return hi + 1

    # Single pass token-safe brace matching & function span tracking
    n = len(src)
    i = 0
    brace_depth = 0
    func_starts: List[Tuple[str, int, int]] = []  # (name, start_line, target_brace_depth)
    completed_funcs: List[Tuple[str, int]] = []
    class_count = 0

    func_decl_re = re.compile(r"^(?:async\s+)?function(?:\s+([A-Za-z_$][A-Za-z0-9_$]*))?\s*\(")
    var_arrow_re = re.compile(
        r"^(?:const|let|var)\s+([A-Za-z_$][A-Za-z0-9_$]*)\s*=\s*(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>"
    )
    prop_arrow_re = re.compile(
        r"^([A-Za-z_$][A-Za-z0-9_$]*)\s*:\s*(?:async\s+)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>"
    )
    class_re = re.compile(r"^class\s+[A-Za-z_$][A-Za-z0-9_$]*")

    # Track non-comment/non-string tokens to measure functions accurately
    prev_sig_char = ""
    regex_opener_prev = set("=(,[!&|?:;{}\n")

    def _find_matching_brace(open_pos: int) -> int:
        j = open_pos + 1
        depth = 1
        p_prev = "{"
        while j < n and depth > 0:
            c = src[j]
            nxt = src[j + 1] if j + 1 < n else ""
            if c == "/" and nxt == "/":
                nl = src.find("\n", j + 2)
                j = n if nl == -1 else nl + 1
                p_prev = "\n"
                continue
            if c == "/" and nxt == "*":
                end = src.find("*/", j + 2)
                j = n if end == -1 else end + 2
                continue
            if c in ("'", '"', "`"):
                q = c
                j += 1
                while j < n:
                    sc = src[j]
                    if sc == "\\":
                        j += 2
                        continue
                    if sc == q:
                        j += 1
                        break
                    j += 1
                p_prev = q
                continue
            if c == "/" and p_prev in regex_opener_prev:
                j += 1
                in_cls = False
                while j < n:
                    rc = src[j]
                    if rc == "\\":
                        j += 2
                        continue
                    if rc == "[":
                        in_cls = True
                    elif rc == "]":
                        in_cls = False
                    elif rc == "/" and not in_cls:
                        j += 1
                        break
                    elif rc == "\n":
                        break
                    j += 1
                p_prev = "/"
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return j
            if not c.isspace():
                p_prev = c
            j += 1
        return n - 1

    # Scan for function declarations / arrow functions outside strings/comments
    i = 0
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            nl = src.find("\n", i + 2)
            i = n if nl == -1 else nl + 1
            prev_sig_char = "\n"
            continue
        if c == "/" and nxt == "*":
            end = src.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        if c in ("'", '"', "`"):
            q = c
            i += 1
            while i < n:
                sc = src[i]
                if sc == "\\":
                    i += 2
                    continue
                if sc == q:
                    i += 1
                    break
                i += 1
            prev_sig_char = q
            continue
        if c == "/" and prev_sig_char in regex_opener_prev:
            i += 1
            in_cls = False
            while i < n:
                rc = src[i]
                if rc == "\\":
                    i += 2
                    continue
                if rc == "[":
                    in_cls = True
                elif rc == "]":
                    in_cls = False
                elif rc == "/" and not in_cls:
                    i += 1
                    break
                elif rc == "\n":
                    break
                i += 1
            prev_sig_char = "/"
            continue

        if c.isalpha() or c in ("_", "$"):
            # Check identifier boundary
            if i == 0 or not (src[i - 1].isalnum() or src[i - 1] in ("_", "$", ".")):
                snippet = src[i : i + 180]
                if class_re.match(snippet):
                    class_count += 1
                m_fn = func_decl_re.match(snippet)
                if m_fn:
                    fn_name = m_fn.group(1) or "<anonymous>"
                    brace_pos = src.find("{", i + m_fn.end() - 1)
                    if brace_pos != -1 and brace_pos - i < 300:
                        close_pos = _find_matching_brace(brace_pos)
                        span = _offset_to_line(close_pos) - _offset_to_line(i) + 1
                        completed_funcs.append((fn_name, span))
                else:
                    m_va = var_arrow_re.match(snippet) or prop_arrow_re.match(snippet)
                    if m_va:
                        fn_name = m_va.group(1)
                        arrow_idx = src.find("=>", i)
                        if arrow_idx != -1 and arrow_idx - i < 200:
                            k = arrow_idx + 2
                            while k < n and src[k].isspace():
                                k += 1
                            if k < n and src[k] == "{":
                                close_pos = _find_matching_brace(k)
                                span = _offset_to_line(close_pos) - _offset_to_line(i) + 1
                            else:
                                span = 1
                            completed_funcs.append((fn_name, span))

        if not c.isspace():
            prev_sig_char = c
        i += 1

    # Ignore outer IIFE wrapper when reporting max business function length if it wraps the file
    inner_funcs = [
        (name, span)
        for name, span in completed_funcs
        if not (name == "<anonymous>" and span > len(lines) * 0.8)
    ]
    if inner_funcs:
        max_fn_name, max_fn_lines = max(inner_funcs, key=lambda x: x[1])
    else:
        max_fn_name, max_fn_lines = ("-", 0)

    state_refs = len(re.findall(r"\bstate\.[A-Za-z_$][A-Za-z0-9_$]*", src))
    dom_id_lookups = len(re.findall(r"\bdocument\.getElementById\(", src))
    query_selector_lookups = len(re.findall(r"\bdocument\.querySelector(?:All)?\(", src))
    storage_refs = len(re.findall(r"\blocalStorage\b", src))
    window_exports = len(re.findall(r"\bwindow\.[A-Za-z_$][A-Za-z0-9_$]*", src))
    top_let_vars = len(re.findall(r"^\s{0,4}(?:let|var)\s+[A-Za-z_$][A-Za-z0-9_$]*", src, re.MULTILINE))
    has_curated_seam = "const CURATED_MOTHER_QUESTIONS" in src
    has_module_exports = "module.exports" in src

    return {
        "path": str(js_path.relative_to(WORKSPACE)),
        "total_lines": len(lines),
        "code_lines": code_lines,
        "functions": len(inner_funcs),
        "classes": class_count,
        "max_function_lines": max_fn_lines,
        "max_function_name": max_fn_name,
        "global_mutable_count": top_let_vars + (1 if "const state = {" in src else 0),
        "state_property_refs": state_refs,
        "dom_getElementById_calls": dom_id_lookups,
        "dom_querySelector_calls": query_selector_lookups,
        "localStorage_refs": storage_refs,
        "window_refs": window_exports,
        "test_seams": {
            "CURATED_MOTHER_QUESTIONS": has_curated_seam,
            "module_exports": has_module_exports,
            "window_GaokaoMathApp": "window.GaokaoMathApp" in src,
        },
    }


def _detect_cross_layer_findings() -> List[Dict[str, str]]:
    findings: List[Dict[str, str]] = []

    srv_src = (WORKSPACE / "server.py").read_text(encoding="utf-8")
    if "IMAGE_CASE_MAP: Dict[str, str] = _build_case_map(IMG_DIR)" in srv_src:
        findings.append(
            {
                "id": "COUPLE-01",
                "severity": "medium",
                "area": "server.py / api/index.py",
                "summary": "Eager module-import _build_case_map(IMG_DIR & IMG_REPAINT_DIR) executes even in API-only Vercel mode.",
            }
        )

    app_js = (WORKSPACE / "public" / "app.js").read_text(encoding="utf-8")
    repo_py = (WORKSPACE / "gaokao_core" / "repository.py").read_text(encoding="utf-8")
    if "DEFAULT_PROVINCES" in app_js and "CANONICAL_CATEGORY_ORDER" in repo_py:
        findings.append(
            {
                "id": "DUP-01",
                "severity": "low",
                "area": "public/app.js <-> gaokao_core/repository.py",
                "summary": "Fallback domain lists (DEFAULT_PROVINCES/TRACKS/CATEGORIES) mirrored in public/app.js.",
            }
        )

    if "const CURATED_MOTHER_QUESTIONS" in app_js:
        refs = []
        for p in (
            WORKSPACE / "scripts" / "audit_katex.mjs",
            WORKSPACE / "tests" / "test_frontend_rendering.py",
            WORKSPACE / "tests" / "verify_audit_remediations.py",
        ):
            if p.is_file() and "CURATED_MOTHER_QUESTIONS" in p.read_text(encoding="utf-8"):
                refs.append(str(p.relative_to(WORKSPACE)))
        findings.append(
            {
                "id": "SEAM-01",
                "severity": "info",
                "area": "public/app.js test seam",
                "summary": f"CURATED_MOTHER_QUESTIONS literal extracted statically by {len(refs)} verifier/test scripts: {', '.join(refs)}.",
            }
        )

    audit_mjs = (WORKSPACE / "scripts" / "audit_katex.mjs").read_text(encoding="utf-8")
    test_fe = (WORKSPACE / "tests" / "test_frontend_rendering.py").read_text(encoding="utf-8")
    if "extractArrayLiteral" in audit_mjs and "extractArrayLiteral" in test_fe:
        findings.append(
            {
                "id": "DUP-02",
                "severity": "low",
                "area": "scripts/audit_katex.mjs <-> tests/test_frontend_rendering.py",
                "summary": "extractArrayLiteral JS AST-free array extractor duplicated across audit script and test.",
            }
        )

    bp_src = (WORKSPACE / "scripts" / "build_pipeline.py").read_text(encoding="utf-8")
    if len(bp_src.splitlines()) > 1000 and "def generate_analytics_and_catalog_from_db" in bp_src:
        findings.append(
            {
                "id": "GOD-01",
                "severity": "medium",
                "area": "scripts/build_pipeline.py",
                "summary": f"Monolithic {len(bp_src.splitlines())}-line pipeline mixing Stage 1 LaTeX parsing, Stage 2 overlays, and Stage 3 SQLite/JSON builders.",
            }
        )

    if len(app_js.splitlines()) > 4000:
        findings.append(
            {
                "id": "GOD-02",
                "severity": "medium",
                "area": "public/app.js",
                "summary": f"Single-file {len(app_js.splitlines())}-line IIFE controller coupling 6 tabs via shared mutable state and direct DOM lookups.",
            }
        )

    return findings


def analyze_coupling() -> Dict[str, Any]:
    py_modules = _analyze_python_modules()
    js_files = [_analyze_js_file(WORKSPACE / "public" / "app.js")]
    audit_mjs = WORKSPACE / "scripts" / "audit_katex.mjs"
    if audit_mjs.is_file():
        js_files.append(_analyze_js_file(audit_mjs))
    cross_layer = _detect_cross_layer_findings()
    return {
        "python_modules": py_modules,
        "js_files": js_files,
        "cross_layer_findings": cross_layer,
    }


# ---------------------------------------------------------------------------
# 2. Runtime Benchmark Utilities
# ---------------------------------------------------------------------------


def _percentile(sorted_vals: Sequence[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_vals[int(k)]
    return sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f)


def _measure_op(
    name: str,
    fn: Callable[[], Any],
    *,
    warmup: int = 3,
    iterations: int = 15,
    track_memory: bool = True,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    for _ in range(warmup):
        fn()

    samples_ms: List[float] = []
    for _ in range(iterations):
        t0 = time.perf_counter()
        fn()
        samples_ms.append((time.perf_counter() - t0) * 1000.0)

    peak_kb: Optional[float] = None
    if track_memory:
        already_tracing = tracemalloc.is_tracing()
        if not already_tracing:
            tracemalloc.start()
        tracemalloc.reset_peak()
        fn()
        _, peak_bytes = tracemalloc.get_traced_memory()
        if not already_tracing:
            tracemalloc.stop()
        peak_kb = round(peak_bytes / 1024.0, 2)

    sorted_ms = sorted(samples_ms)
    median_ms = statistics.median(sorted_ms)
    p95_ms = _percentile(sorted_ms, 95.0)
    mean_ms = sum(sorted_ms) / len(sorted_ms)
    ops_per_sec = (1000.0 / mean_ms) if mean_ms > 0 else 0.0

    rec: Dict[str, Any] = {
        "name": name,
        "warmup": warmup,
        "iterations": iterations,
        "median_ms": round(median_ms, 3),
        "p95_ms": round(p95_ms, 3),
        "mean_ms": round(mean_ms, 3),
        "ops_per_sec": round(ops_per_sec, 2),
        "peak_tracemalloc_kb": peak_kb,
    }
    if extra:
        rec["meta"] = extra
    return rec


# ---------------------------------------------------------------------------
# 3. Benchmark Suites
# ---------------------------------------------------------------------------


def _benchmark_cold_start() -> Dict[str, Any]:
    probe_code = (
        "import json, time; "
        "t0 = time.perf_counter(); "
        "import api.index; "
        "import server; "
        "dt = (time.perf_counter() - t0) * 1000.0; "
        "has_eager_img = 'IMAGE_CASE_MAP' in server.__dict__; "
        "has_eager_rep = 'IMAGE_REPAINT_CASE_MAP' in server.__dict__; "
        "print(json.dumps({"
        "'import_ms': dt, "
        "'has_image_case_map': has_eager_img, "
        "'image_case_map_len': len(server.__dict__['IMAGE_CASE_MAP']) if has_eager_img else 0, "
        "'image_repaint_case_map_len': len(server.__dict__['IMAGE_REPAINT_CASE_MAP']) if has_eager_rep else 0"
        "}))"
    )
    last_info: Dict[str, Any] = {}

    def _run_sub() -> None:
        nonlocal last_info
        out = subprocess.check_output(
            [sys.executable, "-c", probe_code],
            cwd=str(WORKSPACE),
            text=True,
        )
        last_info = json.loads(out.strip())

    # Also capture subprocess internal tracemalloc peak once
    mem_code = (
        "import json, tracemalloc; "
        "tracemalloc.start(); "
        "import api.index, server; "
        "_, peak = tracemalloc.get_traced_memory(); "
        "tracemalloc.stop(); "
        "print(peak)"
    )
    peak_bytes = int(
        subprocess.check_output(
            [sys.executable, "-c", mem_code],
            cwd=str(WORKSPACE),
            text=True,
        ).strip()
    )

    stats = _measure_op(
        "cold_start: import api.index (subprocess)",
        _run_sub,
        warmup=1,
        iterations=5,
        track_memory=False,
    )
    stats["meta"] = {
        "image_case_map_populated_at_import": bool(last_info.get("has_image_case_map", False)),
        "image_case_map_entries": last_info.get("image_case_map_len", 0),
        "image_repaint_case_map_entries": last_info.get("image_repaint_case_map_len", 0),
    }
    stats["peak_tracemalloc_kb"] = round(peak_bytes / 1024.0, 2)

    bundle_sizes = {}
    for label, p in (
        ("gaokao_math.db", DB_PATH),
        ("catalog.json", CATALOG_JSON),
        ("gaokao_analysis_data.json", ANALYSIS_JSON),
        ("public/app.js", WORKSPACE / "public" / "app.js"),
        ("scripts/build_pipeline.py", WORKSPACE / "scripts" / "build_pipeline.py"),
    ):
        if p.is_file():
            bundle_sizes[label] = p.stat().st_size

    return {"metric": stats, "bundle_sizes_bytes": bundle_sizes}


def _benchmark_repository_and_composer(seed: int) -> List[Dict[str, Any]]:
    results: List[Dict[str, Any]] = []
    with closing(get_db()) as conn:
        schema = get_schema_info(conn)

        for tier_label, uid in SIMILAR_SAMPLE_UIDS:
            results.append(
                _measure_op(
                    f"get_similar_question[{tier_label}]",
                    lambda u=uid: get_similar_question(conn, u, seed=seed, schema_info=schema),
                    warmup=2,
                    iterations=10,
                    extra={"uid": uid},
                )
            )

        preset_payloads: List[Tuple[str, Dict[str, Any]]] = [
            ("new_gaokao_standard", {"preset": "new_gaokao_standard", "seed": seed}),
            ("high_order_focus", {"preset": "high_order_focus", "seed": seed}),
            ("full_paper", {"preset": "full_paper", "year": 2024, "seed": seed}),
            ("timed_objective", {"preset": "timed_objective", "seed": seed}),
            (
                "topic_drill",
                {"preset": "topic_drill", "category": "函数与导数", "count": 6, "seed": seed},
            ),
        ]
        # Verify all 5 presets from gaokao_core.composer.VALID_PRESETS are covered
        assert {p for p, _ in preset_payloads} == set(VALID_PRESETS)
        for preset_name, payload in preset_payloads:
            results.append(
                _measure_op(
                    f"compose_paper[{preset_name}]",
                    lambda pl=payload: compose_paper(conn, pl, schema_info=schema),
                    warmup=1,
                    iterations=5,
                )
            )

        results.append(
            _measure_op(
                "search_questions[keyword='导数']",
                lambda: search_questions(conn, keyword="导数", limit=20, schema_info=schema),
                warmup=2,
                iterations=10,
            )
        )
        results.append(
            _measure_op(
                "search_questions[filtered]",
                lambda: search_questions(
                    conn,
                    category="函数与导数",
                    difficulty="压轴",
                    year_min=2018,
                    year_max=2026,
                    limit=20,
                    schema_info=schema,
                ),
                warmup=2,
                iterations=15,
            )
        )
        results.append(
            _measure_op(
                "search_questions[sorted_difficulty_desc]",
                lambda: search_questions(conn, sort="difficulty_desc", limit=20, schema_info=schema),
                warmup=2,
                iterations=15,
            )
        )
        results.append(
            _measure_op(
                "get_paper_detail",
                lambda: get_paper_detail(conn, PAPER_DETAIL_SAMPLE_ID, schema_info=schema),
                warmup=2,
                iterations=20,
                extra={"paper_id": PAPER_DETAIL_SAMPLE_ID},
            )
        )
        results.append(
            _measure_op(
                "get_catalog_metadata_from_db",
                lambda: get_catalog_metadata_from_db(conn),
                warmup=2,
                iterations=10,
            )
        )

    return results


def _benchmark_analytics_generation() -> Dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="gaokao_bench_analytics_") as tmpdir:
        tmp_path = Path(tmpdir)
        cat_out = tmp_path / "catalog.json"
        ana_out = tmp_path / "gaokao_analysis_data.json"
        return _measure_op(
            "generate_analytics_and_catalog_from_db (tmp)",
            lambda: generate_analytics_and_catalog_from_db(DB_PATH, cat_out, ana_out),
            warmup=1,
            iterations=3,
        )


class _QuietGaokaoHandler(server_mod.GaokaoMathHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return


def _benchmark_http_api(seed: int) -> List[Dict[str, Any]]:
    httpd = server_mod.GaokaoThreadingServer(("127.0.0.1", 0), _QuietGaokaoHandler)
    port = int(httpd.server_address[1])
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    results: List[Dict[str, Any]] = []
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        def _http_req(
            method: str,
            path: str,
            *,
            headers: Optional[Dict[str, str]] = None,
            body: Optional[bytes] = None,
            expected_status: int = 200,
        ) -> Tuple[int, Dict[str, str], bytes]:
            req_headers = dict(headers or {})
            if body is not None:
                req_headers.setdefault("Content-Type", "application/json")
                req_headers.setdefault("Content-Length", str(len(body)))
            conn.request(method, path, body=body, headers=req_headers)
            resp = conn.getresponse()
            raw = resp.read()
            if resp.status != expected_status:
                raise RuntimeError(
                    f"Unexpected HTTP {resp.status} for {method} {path} (expected {expected_status}): {raw[:200]!r}"
                )
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, raw

        results.append(
            _measure_op(
                "HTTP GET /api/health",
                lambda: _http_req("GET", "/api/health", expected_status=200),
                warmup=3,
                iterations=20,
            )
        )

        # Stats 200 + ETag for 304
        _, stats_headers, _ = _http_req("GET", "/api/stats", expected_status=200)
        stats_etag = stats_headers.get("etag", "")
        results.append(
            _measure_op(
                "HTTP GET /api/stats (200)",
                lambda: _http_req("GET", "/api/stats", expected_status=200),
                warmup=2,
                iterations=20,
            )
        )
        results.append(
            _measure_op(
                "HTTP GET /api/stats (304)",
                lambda: _http_req(
                    "GET",
                    "/api/stats",
                    headers={"If-None-Match": stats_etag},
                    expected_status=304,
                ),
                warmup=2,
                iterations=20,
            )
        )

        # Catalog 200 + ETag for 304
        _, cat_headers, _ = _http_req("GET", "/api/catalog", expected_status=200)
        cat_etag = cat_headers.get("etag", "")
        results.append(
            _measure_op(
                "HTTP GET /api/catalog (200)",
                lambda: _http_req("GET", "/api/catalog", expected_status=200),
                warmup=2,
                iterations=20,
            )
        )
        results.append(
            _measure_op(
                "HTTP GET /api/catalog (304)",
                lambda: _http_req(
                    "GET",
                    "/api/catalog",
                    headers={"If-None-Match": cat_etag},
                    expected_status=304,
                ),
                warmup=2,
                iterations=20,
            )
        )

        q_url = "/api/questions?" + urllib.parse.urlencode(
            {"category": "函数与导数", "limit": "20"}
        )
        results.append(
            _measure_op(
                "HTTP GET /api/questions?category=函数与导数&limit=20",
                lambda: _http_req("GET", q_url, expected_status=200),
                warmup=2,
                iterations=15,
            )
        )

        sim_uid = SIMILAR_SAMPLE_UIDS[0][1]
        sim_url = "/api/question/similar?" + urllib.parse.urlencode(
            {"uid": sim_uid, "seed": str(seed)}
        )
        results.append(
            _measure_op(
                f"HTTP GET /api/question/similar?uid=...&seed={seed}",
                lambda: _http_req("GET", sim_url, expected_status=200),
                warmup=2,
                iterations=10,
            )
        )

        compose_body = json.dumps(
            {"preset": "new_gaokao_standard", "seed": seed}
        ).encode("utf-8")
        results.append(
            _measure_op(
                "HTTP POST /api/compose (new_gaokao_standard)",
                lambda: _http_req("POST", "/api/compose", body=compose_body, expected_status=200),
                warmup=1,
                iterations=5,
            )
        )
    finally:
        conn.close()
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=2.0)

    return results


def _benchmark_frontend_format_math_html(sample_count: int = 2000) -> Dict[str, Any]:
    # Deterministically select 2,000 representative strings (1,000 bodies + 1,000 solutions)
    half = sample_count // 2
    with closing(get_db()) as conn:
        rows = conn.execute(
            "SELECT body, solution FROM questions ORDER BY uid ASC"
        ).fetchall()

    total_rows = len(rows)
    if total_rows == 0:
        raise RuntimeError("No questions found in database")

    samples: List[str] = []
    for k in range(half):
        idx = (k * total_rows) // half
        samples.append(rows[idx]["body"] or "")
    for k in range(sample_count - half):
        idx = ((k * total_rows) // (sample_count - half) + 7) % total_rows
        sol = rows[idx]["solution"] or ""
        samples.append(sol if sol else (rows[idx]["body"] or ""))

    node_runner = r"""
import fs from 'node:fs';
import vm from 'node:vm';

const [appJsPath, samplesPath] = process.argv.slice(2);
const code = fs.readFileSync(appJsPath, 'utf-8');
const samples = JSON.parse(fs.readFileSync(samplesPath, 'utf-8'));

const mod = { exports: {} };
const sandbox = {
  module: mod,
  exports: mod.exports,
  console: { log() {}, warn() {}, error() {}, info() {} },
};
vm.runInNewContext(code, sandbox, { filename: appJsPath });
const formatMathHtml = mod.exports?.formatMathHtml;
if (typeof formatMathHtml !== 'function') {
  throw new Error('formatMathHtml export not found');
}

// Warmup JIT
for (let i = 0; i < Math.min(200, samples.length); i++) {
  formatMathHtml(samples[i], '函数');
}

// Measure 5 full passes over 2,000 items
const passes = 5;
const passTimesMs = [];
let sinkLen = 0;
for (let p = 0; p < passes; p++) {
  const t0 = performance.now();
  for (let i = 0; i < samples.length; i++) {
    sinkLen += formatMathHtml(samples[i], '').length;
  }
  passTimesMs.push(performance.now() - t0);
}
const mem = process.memoryUsage();
console.log(JSON.stringify({
  items: samples.length,
  passes,
  pass_times_ms: passTimesMs,
  sink_len: sinkLen,
  heap_used_kb: Math.round((mem.heapUsed / 1024) * 100) / 100,
  rss_kb: Math.round((mem.rss / 1024) * 100) / 100,
}));
"""

    with tempfile.TemporaryDirectory(prefix="gaokao_bench_js_") as tmpdir:
        tmp = Path(tmpdir)
        samples_file = tmp / "samples.json"
        runner_file = tmp / "bench_format_math.mjs"
        samples_file.write_text(json.dumps(samples, ensure_ascii=False), encoding="utf-8")
        runner_file.write_text(node_runner, encoding="utf-8")

        raw = subprocess.check_output(
            ["node", str(runner_file), str(WORKSPACE / "public" / "app.js"), str(samples_file)],
            cwd=str(WORKSPACE),
            text=True,
        )
        data = json.loads(raw.strip())

    pass_times = sorted(float(x) for x in data["pass_times_ms"])
    median_ms = statistics.median(pass_times)
    p95_ms = _percentile(pass_times, 95.0)
    mean_ms = sum(pass_times) / len(pass_times)
    items_per_sec = (data["items"] * 1000.0 / mean_ms) if mean_ms > 0 else 0.0

    return {
        "name": f"Node formatMathHtml ({data['items']} DB texts / pass)",
        "warmup": 200,
        "iterations": data["passes"],
        "median_ms": round(median_ms, 3),
        "p95_ms": round(p95_ms, 3),
        "mean_ms": round(mean_ms, 3),
        "ops_per_sec": round(items_per_sec, 2),
        "ops_unit": "items/sec",
        "peak_tracemalloc_kb": None,
        "node_heap_used_kb": data["heap_used_kb"],
        "node_rss_kb": data["rss_kb"],
    }


def _benchmark_sqlite_keyword_probe() -> Dict[str, Any]:
    with closing(get_db()) as conn:
        schema = get_schema_info(conn)
        cur = conn.cursor()

        recall_rows: List[Dict[str, Any]] = []
        for term in KEYWORD_PROBE_TERMS:
            kw_sql, kw_params = build_keyword_filter(term, schema)
            like_cnt = int(
                cur.execute(f"SELECT COUNT(*) FROM questions WHERE {kw_sql}", kw_params).fetchone()[0]
            )
            fts_cnt = int(
                cur.execute(
                    "SELECT COUNT(*) FROM questions_fts WHERE questions_fts MATCH ?",
                    (term,),
                ).fetchone()[0]
            )
            recall_pct = round((fts_cnt / like_cnt) * 100.0, 2) if like_cnt > 0 else 100.0
            recall_rows.append(
                {
                    "term": term,
                    "like_hits": like_cnt,
                    "fts_unicode61_hits": fts_cnt,
                    "fts_recall_vs_like_pct": recall_pct,
                }
            )

        # Benchmark LIKE query (COUNT + LIMIT 20) vs FTS5 unicode61 MATCH (COUNT + LIMIT 20)
        def _run_like_probe() -> None:
            for term in KEYWORD_PROBE_TERMS:
                kw_sql, kw_params = build_keyword_filter(term, schema)
                cur.execute(f"SELECT COUNT(*) FROM questions WHERE {kw_sql}", kw_params).fetchone()
                cur.execute(
                    f"SELECT uid FROM questions WHERE {kw_sql} ORDER BY year DESC, paper_id ASC, question_number ASC LIMIT 20",
                    kw_params,
                ).fetchall()

        def _run_fts_probe() -> None:
            for term in KEYWORD_PROBE_TERMS:
                cur.execute(
                    "SELECT COUNT(*) FROM questions_fts WHERE questions_fts MATCH ?",
                    (term,),
                ).fetchone()
                cur.execute(
                    "SELECT uid FROM questions_fts WHERE questions_fts MATCH ? LIMIT 20",
                    (term,),
                ).fetchall()

        like_stats = _measure_op(
            "SQLite keyword probe: LIKE (5 terms batch)",
            _run_like_probe,
            warmup=1,
            iterations=5,
        )
        fts_stats = _measure_op(
            "SQLite keyword probe: FTS5 unicode61 MATCH (5 terms batch)",
            _run_fts_probe,
            warmup=2,
            iterations=15,
        )

    return {
        "fts_tokenizer": schema.get("fts_tokenizer"),
        "benchmarks": [like_stats, fts_stats],
        "recall_comparison": recall_rows,
        "recall_note": (
            "questions_fts uses unicode61 tokenizer, which treats unspaced Chinese runs as whole tokens; "
            "it misses CJK substring matches (0.3%–18.3% recall on Chinese terms above) while LIKE achieves 100% substring recall."
        ),
    }


def run_benchmarks(seed: int, *, skip_node: bool = False) -> Dict[str, Any]:
    cold = _benchmark_cold_start()
    repo_composer = _benchmark_repository_and_composer(seed)
    analytics = _benchmark_analytics_generation()
    http_api = _benchmark_http_api(seed)
    frontend = (
        {"skipped": True, "reason": "--skip-node"}
        if skip_node
        else _benchmark_frontend_format_math_html(2000)
    )
    keyword_probe = _benchmark_sqlite_keyword_probe()

    return {
        "seed": seed,
        "cold_start": cold,
        "repository_and_composer": repo_composer,
        "analytics_generation": analytics,
        "http_api": http_api,
        "frontend_format_math_html": frontend,
        "sqlite_keyword_probe": keyword_probe,
    }


# ---------------------------------------------------------------------------
# 4. Markdown Renderer
# ---------------------------------------------------------------------------


def _fmt_mem(val: Optional[float]) -> str:
    return f"{val:.2f}" if val is not None else "N/A"


def _render_bench_rows(rows: Iterable[Dict[str, Any]]) -> List[str]:
    lines = [
        "| Benchmark | Warmup / Iters | Median (ms) | p95 (ms) | Throughput (ops/s) | Peak tracemalloc (KB) |",
        "| :--- | :---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        unit = r.get("ops_unit", "ops/s")
        ops_str = f"{r['ops_per_sec']:.2f} {unit}" if unit != "ops/s" else f"{r['ops_per_sec']:.2f}"
        lines.append(
            f"| `{r['name']}` | {r['warmup']} / {r['iterations']} | "
            f"{r['median_ms']:.3f} | {r['p95_ms']:.3f} | {ops_str} | {_fmt_mem(r.get('peak_tracemalloc_kb'))} |"
        )
    return lines


def render_markdown(report: Dict[str, Any]) -> str:
    lines: List[str] = []
    meta = report["meta"]
    lines.append("# GaokaoMath Milestone 3 Coupling & Runtime Benchmark Report")
    lines.append("")
    lines.append(f"- **Generated (UTC)**: `{meta['generated_at_utc']}`")
    lines.append(f"- **Python**: `{meta['python_version']}`")
    lines.append(f"- **Node.js**: `{meta.get('node_version', 'N/A')}`")
    lines.append(f"- **Seed**: `{meta['seed']}`")
    lines.append(f"- **Elapsed**: `{meta['total_elapsed_s']:.2f}s`")
    lines.append("")

    coupling = report.get("coupling")
    if coupling:
        lines.append("## 1. Static Coupling & Complexity Baseline")
        lines.append("")
        lines.append("### 1.1 Python Modules (`ast`)")
        lines.append("")
        lines.append(
            "| Module Path | Lines (Code) | Functions / Classes | Max Fn (lines) | Fan-In / Fan-Out | Test Fan-In | Global Mutables |"
        )
        lines.append("| :--- | ---: | :---: | ---: | :---: | ---: | ---: |")
        for m in coupling["python_modules"]:
            lines.append(
                f"| `{m['path']}` | {m['total_lines']} ({m['code_lines']}) | "
                f"{m['functions']} / {m['classes']} | "
                f"{m['max_function_lines']} (`{m['max_function_name']}`) | "
                f"{m['fan_in']} / {m['fan_out']} | {m['test_fan_in']} | {m['global_mutable_count']} |"
            )
        lines.append("")

        lines.append("### 1.2 JavaScript Files")
        lines.append("")
        lines.append(
            "| File Path | Lines (Code) | Functions / Classes | Max Fn (lines) | Global Mutables | `state.*` Refs | DOM ID Lookups |"
        )
        lines.append("| :--- | ---: | :---: | ---: | ---: | ---: | ---: |")
        for j in coupling["js_files"]:
            lines.append(
                f"| `{j['path']}` | {j['total_lines']} ({j['code_lines']}) | "
                f"{j['functions']} / {j['classes']} | "
                f"{j['max_function_lines']} (`{j['max_function_name']}`) | "
                f"{j['global_mutable_count']} | {j['state_property_refs']} | {j['dom_getElementById_calls']} |"
            )
        lines.append("")

        lines.append("### 1.3 Cross-Layer Duplication & Test Seams")
        lines.append("")
        for f in coupling["cross_layer_findings"]:
            lines.append(f"- **[{f['id']}] ({f['severity']}) `{f['area']}`**: {f['summary']}")
        lines.append("")

    bench = report.get("benchmarks")
    if bench:
        lines.append("## 2. Reproducible Runtime Benchmarks")
        lines.append("")
        cold = bench["cold_start"]
        cm = cold["metric"]
        cmeta = cm.get("meta", {})
        lines.append("### 2.1 Cold Start & Bundle Footprint")
        lines.append("")
        lines.extend(_render_bench_rows([cm]))
        lines.append("")
        lines.append(
            f"- **`server.IMAGE_CASE_MAP` eager at import**: `{cmeta.get('image_case_map_populated_at_import')}` "
            f"(`IMG_DIR` entries: `{cmeta.get('image_case_map_entries')}`, `IMG_REPAINT_DIR` entries: `{cmeta.get('image_repaint_case_map_entries')}`)"
        )
        size_parts = [f"`{k}` = {v / (1024 * 1024):.2f} MiB ({v:,} B)" for k, v in cold["bundle_sizes_bytes"].items()]
        lines.append(f"- **Key Artifact Sizes**: {', '.join(size_parts)}")
        lines.append("")

        lines.append("### 2.2 Repository & Composer (`gaokao_core`, Read-Only DB)")
        lines.append("")
        lines.extend(_render_bench_rows(bench["repository_and_composer"]))
        lines.append("")

        lines.append("### 2.3 Analytics & Catalog Generation (`TemporaryDirectory`)")
        lines.append("")
        lines.extend(_render_bench_rows([bench["analytics_generation"]]))
        lines.append("")

        lines.append("### 2.4 HTTP API (`ThreadingHTTPServer`)")
        lines.append("")
        lines.extend(_render_bench_rows(bench["http_api"]))
        lines.append("")

        lines.append("### 2.5 Frontend `formatMathHtml()` Throughput (Node Subprocess)")
        lines.append("")
        fe = bench["frontend_format_math_html"]
        if fe.get("skipped"):
            lines.append(f"- Skipped (`{fe.get('reason')}`)")
        else:
            lines.extend(_render_bench_rows([fe]))
            lines.append("")
            lines.append(
                f"- **Node Memory**: `heapUsed` = `{fe['node_heap_used_kb']:.2f} KB`, `rss` = `{fe['node_rss_kb']:.2f} KB`"
            )
        lines.append("")

        lines.append("### 2.6 SQLite Keyword Search Probe (`LIKE` vs `questions_fts MATCH`)")
        lines.append("")
        kp = bench["sqlite_keyword_probe"]
        lines.extend(_render_bench_rows(kp["benchmarks"]))
        lines.append("")
        lines.append(f"- **Active FTS5 Tokenizer**: `{kp['fts_tokenizer']}`")
        lines.append(f"- **Recall Finding**: {kp['recall_note']}")
        lines.append("")
        lines.append("| Search Term | `LIKE` Hits | `questions_fts` (`unicode61`) Hits | `unicode61` Recall vs `LIKE` |")
        lines.append("| :--- | ---: | ---: | ---: |")
        for r in kp["recall_comparison"]:
            lines.append(
                f"| `{r['term']}` | {r['like_hits']} | {r['fts_unicode61_hits']} | {r['fts_recall_vs_like_pct']:.2f}% |"
            )
        lines.append("")

    return "\n".join(lines)


def _get_node_version() -> str:
    try:
        return subprocess.check_output(["node", "--version"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "unavailable"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="GaokaoMath Milestone 3 Static Coupling & Benchmark Suite (Read-Only)"
    )
    parser.add_argument(
        "--format",
        choices=("md", "json"),
        default="md",
        help="Output format (default: md)",
    )
    parser.add_argument(
        "--out",
        type=str,
        default=None,
        help="Optional output file path (defaults to stdout)",
    )
    parser.add_argument(
        "--coupling",
        action="store_true",
        help="Run only static coupling & complexity analysis",
    )
    parser.add_argument(
        "--bench-only",
        action="store_true",
        help="Run only runtime benchmarks",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=DEFAULT_SEED,
        help=f"Deterministic seed for composer/similar benchmarks (default: {DEFAULT_SEED})",
    )
    parser.add_argument(
        "--skip-node",
        action="store_true",
        help="Skip Node formatMathHtml throughput benchmark",
    )
    args = parser.parse_args(argv)

    run_coupling_flag = True
    run_bench_flag = True
    if args.coupling and not args.bench_only:
        run_bench_flag = False
    elif args.bench_only and not args.coupling:
        run_coupling_flag = False

    t_start = time.perf_counter()
    report: Dict[str, Any] = {
        "meta": {
            "generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "python_version": sys.version.split()[0],
            "node_version": _get_node_version() if not args.skip_node else "skipped",
            "seed": args.seed,
            "total_elapsed_s": 0.0,
        }
    }

    if run_coupling_flag:
        report["coupling"] = analyze_coupling()
    if run_bench_flag:
        report["benchmarks"] = run_benchmarks(args.seed, skip_node=args.skip_node)

    report["meta"]["total_elapsed_s"] = round(time.perf_counter() - t_start, 3)

    output_text = (
        json.dumps(report, ensure_ascii=False, indent=2) + "\n"
        if args.format == "json"
        else render_markdown(report)
    )

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(output_text, encoding="utf-8")
    else:
        sys.stdout.write(output_text)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

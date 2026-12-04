#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/systematic_verifier.py
Strictly Read-Only Systematic Verifier Engine for GaokaoMath.

Covers L0 ~ L8 verification without mutating ANY repository file by default:
- Phase 0: Complete DB <-> analysis/gaokao_analysis_data.json <-> question_bank/catalog.json interlock
- Phase 1: L0 XSS scan & 4-delimiter LaTeX brace/delimiter integrity across all fields
- Phase 2: L1 Structural topology, NULL/JSON integrity, and case-sensitive on-disk image verification
- Phase 3: L2 Complete choice-question options_json & answer regularity (ALL 6,989 choice rows)
- Phase 4: L3 Score conservation, difficulty gradient, and ordered question-number monotonicity
- Phase 5: L4 Real arithmetic & \frac equation funnel across full solution corpus
- Phase 6: L5 Frontend single-source (`public/`), print CSS, asset, and Tailwind hygiene
- Phase 7: L6 Ephemeral ThreadingHTTPServer API & security boundary verification
- Phase 8: L7/L8 Content fingerprint signoff (read-only unless `--update-signoff`) & claim audit
- Phase 9: Honest arbitration summary report (no inflated assertion counts)
"""

import argparse
import hashlib
import http.client
import json
import os
import re
import sqlite3
import sys
import threading
import urllib.parse
from collections import Counter
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
DB_PATH = WORKSPACE / "question_bank" / "gaokao_math.db"
ANALYSIS_JSON_PATH = WORKSPACE / "analysis" / "gaokao_analysis_data.json"
CATALOG_JSON_PATH = WORKSPACE / "question_bank" / "catalog.json"
PUBLIC_DIR = WORKSPACE / "public"
WEB_SYSTEM_DIR = WORKSPACE / "web_system"
INDEX_HTML_PATH = PUBLIC_DIR / "index.html"
APP_JS_PATH = PUBLIC_DIR / "app.js"
STYLE_CSS_PATH = PUBLIC_DIR / "style.css"
IMG_DIR = WORKSPACE / "latex_source" / "img"
IMG_REPAINT_DIR = WORKSPACE / "latex_source" / "img_repaint"
SIGNOFF_STATE_PATH = WORKSPACE / "tests" / "signoff_state.json"

CHOICE_SECTIONS = ("单选题", "多选题", "选择题", "附加题：选择题")
ALLOWED_DUAL_SINGLE_CHOICE = {
    "GK-2022-national_paper_b_science-11": "AC",
}


def open_db_ro(db_path: Path = DB_PATH) -> sqlite3.Connection:
    uri = db_path.resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def _strip_balanced_frac(s: str) -> str:
    s = re.sub(r"\\[dt]?frac\b", r"\\frac", s)
    for _ in range(5):
        new_s = re.sub(r"\\frac\{([^{}]+)\}\{([^{}]+)\}", r"((\1)/(\2))", s)
        new_s = re.sub(r"\\frac(\d)(\d)", r"((\1)/(\2))", new_s)
        if new_s == s:
            break
        s = new_s
    return s


def eval_arithmetic_expr(s: str):
    """
    Independent recursive descent arithmetic evaluator (L4 Funnel).
    Supports +, -, *, /, parenthesis, decimals, and \\frac / \\dfrac / \\tfrac.
    """
    clean = (
        s.replace(" ", "")
        .replace("×", "*")
        .replace("÷", "/")
        .replace("＋", "+")
        .replace("－", "-")
        .replace(r"\times", "*")
        .replace(r"\cdot", "*")
        .replace(r"\div", "/")
        .replace(r"\left", "")
        .replace(r"\right", "")
    )
    clean = re.sub(r"\\[,;!]", "", clean)
    clean = _strip_balanced_frac(clean)

    # Reject any remaining variables, Greek letters, TeX macros, or non-arithmetic tokens
    if re.search(r"[a-zA-Z\\\u0391-\u03c9\u4e00-\u9fff{}\[\]|^_!]", clean):
        return None
    if not re.match(r"^[0-9.+\-*/()]+$", clean):
        return None
    # Reject implicit multiplication or mixed fractions like 2(3) or 3((1)/(2))
    if re.search(r"\d\(|\)\d|\)\(", clean):
        return None
    if re.search(r"[*/]{2}|[+-]{3}|^[*/]|\(\)", clean):
        return None

    i = 0

    def peek():
        return clean[i] if i < len(clean) else ""

    def num():
        nonlocal i
        st = i
        dots = 0
        while i < len(clean) and (clean[i].isdigit() or clean[i] == "."):
            if clean[i] == ".":
                dots += 1
            i += 1
        if st == i or dots > 1 or clean[st:i] == ".":
            return None
        try:
            return float(clean[st:i])
        except ValueError:
            return None

    def factor():
        nonlocal i
        if peek() == "(":
            i += 1
            v = expr()
            if peek() != ")":
                return None
            i += 1
            return v
        if peek() == "-":
            i += 1
            f = factor()
            return -f if f is not None else None
        if peek() == "+":
            i += 1
            return factor()
        return num()

    def term():
        nonlocal i
        v = factor()
        if v is None:
            return None
        while i < len(clean) and peek() in ("*", "/"):
            op = peek()
            i += 1
            rhs = factor()
            if rhs is None:
                return None
            if op == "*":
                v *= rhs
            else:
                if abs(rhs) < 1e-12:
                    return None
                v /= rhs
        return v

    def expr():
        nonlocal i
        v = term()
        if v is None:
            return None
        while i < len(clean) and peek() in ("+", "-"):
            op = peek()
            i += 1
            rhs = term()
            if rhs is None:
                return None
            v = v + rhs if op == "+" else v - rhs
        return v

    res = expr()
    return res if (res is not None and i == len(clean)) else None


def _is_escaped(text: str, idx: int) -> bool:
    bs = 0
    k = idx - 1
    while k >= 0 and text[k] == "\\":
        bs += 1
        k -= 1
    return (bs & 1) == 1


def extract_math_segments(text: str):
    """Extract all 4 math delimiter pairs ($$, \\[, \\(, $) respecting escape parity."""
    segs = []
    errors = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and not _is_escaped(text, i):
            nxt = text[i + 1]
            if nxt in ("(", "["):
                close_ch = ")" if nxt == "(" else "]"
                j = i + 2
                found = False
                while j < n:
                    if text[j] == "\\" and j + 1 < n and text[j + 1] == close_ch and not _is_escaped(text, j):
                        segs.append(text[i + 2 : j])
                        i = j + 2
                        found = True
                        break
                    j += 1
                if not found:
                    errors.append(f"unclosed \\{nxt}")
                    break
                continue
        if ch == "$" and not _is_escaped(text, i):
            if i + 1 < n and text[i + 1] == "$":
                j = i + 2
                found = False
                while j < n:
                    if text[j] == "$" and j + 1 < n and text[j + 1] == "$" and not _is_escaped(text, j):
                        segs.append(text[i + 2 : j])
                        i = j + 2
                        found = True
                        break
                    j += 1
                if not found:
                    errors.append("unclosed $$")
                    break
                continue
            else:
                j = i + 1
                found = False
                while j < n:
                    if text[j] == "$" and not _is_escaped(text, j):
                        segs.append(text[i + 1 : j])
                        i = j + 1
                        found = True
                        break
                    j += 1
                if not found:
                    errors.append("unclosed $")
                    break
                continue
        i += 1
    return segs, errors


def count_unbalanced_braces(expr: str) -> bool:
    depth = 0
    i = 0
    n = len(expr)
    while i < n:
        c = expr[i]
        if c in ("{", "}") and not _is_escaped(expr, i):
            depth += 1 if c == "{" else -1
            if depth < 0:
                return True
        i += 1
    return depth != 0


def build_exact_disk_image_sets():
    """Walk disk with os.walk to build exact case-sensitive relative path sets."""
    img_exact = set()
    if IMG_DIR.is_dir():
        for root, _, files in os.walk(IMG_DIR):
            for fname in files:
                rel = os.path.relpath(os.path.join(root, fname), IMG_DIR).replace(os.sep, "/")
                img_exact.add(rel)
    repaint_exact = set()
    if IMG_REPAINT_DIR.is_dir():
        for root, _, files in os.walk(IMG_REPAINT_DIR):
            for fname in files:
                rel = os.path.relpath(os.path.join(root, fname), IMG_REPAINT_DIR).replace(os.sep, "/")
                repaint_exact.add(rel)
    return img_exact, repaint_exact


def _rel_display(path: Path) -> str:
    try:
        return str(path.relative_to(WORKSPACE))
    except ValueError:
        return str(path)


class SystematicVerifier:
    def __init__(self, update_signoff: bool = False, base_url: str = None, skip_api: bool = False):
        self.conn = open_db_ro(DB_PATH)
        self.cursor = self.conn.cursor()
        self.findings = []
        self.passed_checks = 0
        self.diagnostics = Counter()
        self.inventory = {}
        self.update_signoff = update_signoff
        self.base_url = base_url
        self.skip_api = skip_api

    def log_pass(self, count: int = 1):
        self.passed_checks += count

    def add_finding(
        self,
        layer: str,
        severity: str,
        title: str,
        body: str,
        file_path: str = None,
    ):
        self.findings.append(
            {
                "layer": layer,
                "severity": severity,
                "title": title,
                "body": body,
                "file": file_path,
            }
        )

    # =========================================================================
    # Phase 0: Complete DB <-> analysis JSON <-> catalog JSON Interlock
    # =========================================================================
    def phase_0_inventory_and_interlock(self):
        print("\n============================================================")
        print("  [Phase 0] L5 System Typing & Full JSON/DB Interlock")
        print("============================================================")

        db_papers_count = self.cursor.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
        db_questions_count = self.cursor.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        min_yr, max_yr, distinct_yrs = self.cursor.execute(
            "SELECT MIN(year), MAX(year), COUNT(DISTINCT year) FROM papers"
        ).fetchone()
        db_sections = dict(
            self.cursor.execute("SELECT section, COUNT(*) FROM questions GROUP BY section").fetchall()
        )
        db_categories = dict(
            self.cursor.execute("SELECT primary_category, COUNT(*) FROM questions GROUP BY primary_category").fetchall()
        )
        db_difficulties = dict(
            self.cursor.execute("SELECT difficulty, COUNT(*) FROM questions GROUP BY difficulty").fetchall()
        )
        db_provinces = {
            r[0] for r in self.cursor.execute("SELECT DISTINCT province FROM papers").fetchall()
        }
        db_tracks = {
            r[0] for r in self.cursor.execute("SELECT DISTINCT track FROM papers").fetchall()
        }
        db_qtypes = {
            r[0] for r in self.cursor.execute("SELECT DISTINCT question_type FROM questions").fetchall()
        }
        db_paper_ids = {
            r[0] for r in self.cursor.execute("SELECT paper_id FROM papers").fetchall()
        }

        try:
            with open(ANALYSIS_JSON_PATH, "r", encoding="utf-8") as f:
                analysis = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            self.diagnostics["json_file_load_errors"] += 1
            self.add_finding(
                "L5",
                "Critical",
                "analysis/gaokao_analysis_data.json 读取或解析失败",
                str(exc),
                str(ANALYSIS_JSON_PATH.relative_to(WORKSPACE)),
            )
            return

        try:
            with open(CATALOG_JSON_PATH, "r", encoding="utf-8") as f:
                catalog = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            self.diagnostics["json_file_load_errors"] += 1
            self.add_finding(
                "L5",
                "Critical",
                "question_bank/catalog.json 读取或解析失败",
                str(exc),
                str(CATALOG_JSON_PATH.relative_to(WORKSPACE)),
            )
            return

        # 1. meta & overview cross-lock (dynamic, not hardcoded 775/16273)
        meta = analysis.get("meta", {})
        overview = analysis.get("overview", {})
        if db_papers_count > 0 and meta.get("total_papers") == db_papers_count:
            self.log_pass()
        else:
            self.add_finding(
                "L5",
                "High",
                "analysis meta.total_papers 与 DB 失配",
                f"DB={db_papers_count}, analysis.meta={meta.get('total_papers')}",
                str(ANALYSIS_JSON_PATH.relative_to(WORKSPACE)),
            )

        if db_questions_count > 0 and meta.get("total_questions") == db_questions_count:
            self.log_pass()
        else:
            self.add_finding(
                "L5",
                "High",
                "analysis meta.total_questions 与 DB 失配",
                f"DB={db_questions_count}, analysis.meta={meta.get('total_questions')}",
                str(ANALYSIS_JSON_PATH.relative_to(WORKSPACE)),
            )

        for key_name, db_map in [
            ("sections", db_sections),
            ("categories", db_categories),
            ("difficulties", db_difficulties),
        ]:
            json_map = overview.get(key_name, {})
            if json_map == db_map:
                self.log_pass()
            else:
                diffs = {
                    k: (db_map.get(k), json_map.get(k))
                    for k in set(db_map) | set(json_map)
                    if db_map.get(k) != json_map.get(k)
                }
                self.add_finding(
                    "L5",
                    "High",
                    f"analysis overview.{key_name} 与 DB 失配",
                    f"差异项({len(diffs)}): {list(diffs.items())[:5]}",
                    str(ANALYSIS_JSON_PATH.relative_to(WORKSPACE)),
                )

        # 2. year_trends full cross-check (all exam years!)
        yt_list = analysis.get("year_trends", [])
        yt_by_year = {int(item["year"]): item for item in yt_list if "year" in item}
        db_years = sorted(
            r[0] for r in self.cursor.execute("SELECT DISTINCT year FROM questions").fetchall()
        )
        yt_mismatches = []
        if sorted(yt_by_year.keys()) != db_years:
            yt_mismatches.append(("years_set", len(db_years), len(yt_by_year)))
        for yr in db_years:
            item = yt_by_year.get(yr)
            if not item:
                yt_mismatches.append((yr, "missing_in_json"))
                continue
            yr_total = self.cursor.execute("SELECT COUNT(*) FROM questions WHERE year = ?", (yr,)).fetchone()[0]
            yr_cats = dict(
                self.cursor.execute(
                    "SELECT primary_category, COUNT(*) FROM questions WHERE year = ? GROUP BY primary_category", (yr,)
                ).fetchall()
            )
            yr_secs = dict(
                self.cursor.execute(
                    "SELECT section, COUNT(*) FROM questions WHERE year = ? GROUP BY section", (yr,)
                ).fetchall()
            )
            yr_diffs = dict(
                self.cursor.execute(
                    "SELECT difficulty, COUNT(*) FROM questions WHERE year = ? GROUP BY difficulty", (yr,)
                ).fetchall()
            )
            if (
                item.get("total") != yr_total
                or item.get("categories") != yr_cats
                or item.get("sections") != yr_secs
                or item.get("difficulties") != yr_diffs
            ):
                yt_mismatches.append((yr, "field_drift"))

        if not yt_mismatches:
            self.log_pass()
        else:
            self.add_finding(
                "L5",
                "High",
                "analysis year_trends 与 DB 存在年份统计漂移",
                f"失配年份数: {len(yt_mismatches)}/{len(db_years)}, 样本: {yt_mismatches[:5]}",
                str(ANALYSIS_JSON_PATH.relative_to(WORKSPACE)),
            )

        # 3. province_distribution full cross-check
        pd_list = analysis.get("province_distribution", [])
        pd_by_prov = {item["province"]: item for item in pd_list if "province" in item}
        db_prov_rows = self.cursor.execute(
            "SELECT province, COUNT(*), MIN(year), MAX(year) FROM questions GROUP BY province"
        ).fetchall()
        pd_mismatches = []
        if set(pd_by_prov.keys()) != {r[0] for r in db_prov_rows}:
            pd_mismatches.append(("province_set", len(db_prov_rows), len(pd_by_prov)))
        for prov, cnt, y_min, y_max in db_prov_rows:
            entry = pd_by_prov.get(prov)
            if not entry:
                pd_mismatches.append((prov, "missing"))
                continue
            entry_cnt = entry.get("total_questions", entry.get("total"))
            if entry_cnt != cnt:
                pd_mismatches.append((prov, f"count DB={cnt} JSON={entry_cnt}"))
            db_top3 = [
                r[0]
                for r in self.cursor.execute(
                    "SELECT primary_category, COUNT(*) c FROM questions WHERE province = ? "
                    "GROUP BY primary_category ORDER BY c DESC, primary_category ASC LIMIT 3",
                    (prov,),
                ).fetchall()
            ]
            raw_top = entry.get("top_categories", [])
            json_top3 = [x[0] if isinstance(x, list) else x for x in raw_top[:3]]
            if set(json_top3) != set(db_top3) and json_top3 != db_top3:
                # Allow tie-break at rank 3
                db_counts = dict(
                    self.cursor.execute(
                        "SELECT primary_category, COUNT(*) FROM questions WHERE province = ? GROUP BY primary_category",
                        (prov,),
                    ).fetchall()
                )
                third_val = db_counts[db_top3[-1]] if db_top3 else 0
                if any(db_counts.get(c, -1) < third_val for c in json_top3):
                    pd_mismatches.append((prov, f"top_categories DB={db_top3} JSON={json_top3}"))

        if not pd_mismatches:
            self.log_pass()
        else:
            self.add_finding(
                "L5",
                "High",
                "analysis province_distribution 与 DB 失配",
                f"失配省份数: {len(pd_mismatches)}, 样本: {pd_mismatches[:5]}",
                str(ANALYSIS_JSON_PATH.relative_to(WORKSPACE)),
            )

        # 4. category_deep_dive full cross-check
        cdd_list = analysis.get("category_deep_dive", [])
        cdd_by_cat = {item["category"]: item for item in cdd_list if "category" in item}
        cdd_mismatches = []
        if set(cdd_by_cat.keys()) != set(db_categories.keys()):
            cdd_mismatches.append(("category_set", sorted(db_categories), sorted(cdd_by_cat)))
        for cat, cat_total in db_categories.items():
            entry = cdd_by_cat.get(cat)
            if not entry:
                continue
            if entry.get("total") != cat_total:
                cdd_mismatches.append((cat, f"total DB={cat_total} JSON={entry.get('total')}"))
            db_cdiff = dict(
                self.cursor.execute(
                    "SELECT difficulty, COUNT(*) FROM questions WHERE primary_category = ? GROUP BY difficulty",
                    (cat,),
                ).fetchall()
            )
            if entry.get("difficulties") != db_cdiff:
                cdd_mismatches.append((cat, "difficulties_drift"))
            db_cyr = {
                str(r[0]): r[1]
                for r in self.cursor.execute(
                    "SELECT year, COUNT(*) FROM questions WHERE primary_category = ? GROUP BY year",
                    (cat,),
                ).fetchall()
            }
            if entry.get("year_distribution") != db_cyr:
                cdd_mismatches.append((cat, "year_distribution_drift"))

        if not cdd_mismatches:
            self.log_pass()
        else:
            self.add_finding(
                "L5",
                "High",
                "analysis category_deep_dive 与 DB 失配",
                f"失配分类数: {len(cdd_mismatches)}, 样本: {cdd_mismatches[:5]}",
                str(ANALYSIS_JSON_PATH.relative_to(WORKSPACE)),
            )

        # 5. core_pillars avg_score cross-check against DB track='新高考'
        ngk_papers = self.cursor.execute(
            "SELECT COUNT(*) FROM papers WHERE year >= 2020 AND track = '新高考'"
        ).fetchone()[0]
        cp_mismatches = []
        for pillar in analysis.get("core_pillars", []):
            cat = pillar.get("category")
            avg_sc = pillar.get("avg_score")
            if ngk_papers > 0 and cat and avg_sc is not None:
                cat_sum = self.cursor.execute(
                    "SELECT COALESCE(SUM(score), 0) FROM questions WHERE year >= 2020 AND track = '新高考' AND primary_category = ?",
                    (cat,),
                ).fetchone()[0]
                expected_avg = round(cat_sum / ngk_papers, 1)
                if abs(float(avg_sc) - expected_avg) > 0.25:
                    cp_mismatches.append((cat, f"JSON={avg_sc} vs DB_new_gaokao={expected_avg}"))
        if not cp_mismatches:
            self.log_pass()
        else:
            self.add_finding(
                "L5",
                "Medium",
                "analysis core_pillars 新高考均分与 DB 失配",
                f"失配主干: {cp_mismatches}",
                str(ANALYSIS_JSON_PATH.relative_to(WORKSPACE)),
            )

        # 6. question_bank/catalog.json cross-check
        cat_meta = catalog.get("metadata", {})
        cat_papers = catalog.get("papers", [])
        cat_paper_ids = {p.get("paper_id") for p in cat_papers}
        catalog_errors = []
        if cat_meta.get("total_papers") != db_papers_count:
            catalog_errors.append(f"total_papers DB={db_papers_count} JSON={cat_meta.get('total_papers')}")
        if cat_meta.get("total_questions") != db_questions_count:
            catalog_errors.append(f"total_questions DB={db_questions_count} JSON={cat_meta.get('total_questions')}")
        if set(cat_meta.get("categories", [])) != set(db_categories.keys()):
            catalog_errors.append(
                f"categories diff: DB-JSON={set(db_categories) - set(cat_meta.get('categories', []))}"
            )
        if set(cat_meta.get("provinces", [])) != db_provinces:
            catalog_errors.append(
                f"provinces diff: DB-JSON={db_provinces - set(cat_meta.get('provinces', []))}"
            )
        if sorted(cat_meta.get("years", [])) != db_years:
            catalog_errors.append(
                f"years diff: count JSON={len(cat_meta.get('years', []))} vs DB={len(db_years)}"
            )
        if set(cat_meta.get("tracks", [])) != db_tracks:
            catalog_errors.append(
                f"tracks diff: DB-JSON={db_tracks - set(cat_meta.get('tracks', []))}"
            )
        if set(cat_meta.get("sections", [])) != set(db_sections.keys()):
            catalog_errors.append(
                f"sections diff: DB-JSON={set(db_sections.keys()) - set(cat_meta.get('sections', []))}"
            )
        if set(cat_meta.get("question_types", [])) != db_qtypes:
            catalog_errors.append(
                f"question_types diff: DB-JSON={db_qtypes - set(cat_meta.get('question_types', []))}"
            )
        if len(cat_papers) != db_papers_count or cat_paper_ids != db_paper_ids:
            catalog_errors.append(f"papers list mismatch: len={len(cat_papers)} vs DB={db_papers_count}")

        if not catalog_errors:
            self.log_pass()
        else:
            self.add_finding(
                "L5",
                "High",
                "question_bank/catalog.json 与 DB 失配",
                "; ".join(catalog_errors),
                str(CATALOG_JSON_PATH.relative_to(WORKSPACE)),
            )

        self.inventory = {
            "papers": db_papers_count,
            "questions": db_questions_count,
            "years": f"{min_yr}-{max_yr} ({distinct_yrs}个开考年份)",
            "sections": db_sections,
            "categories": len(db_categories),
            "difficulties": db_difficulties,
        }
        print(
            f"  [L5 数据互锁] 试卷: {db_papers_count} | 试题: {db_questions_count} | "
            f"年份: {min_yr}-{max_yr} ({distinct_yrs}个开考年) | 分类: {len(db_categories)}"
        )

    # =========================================================================
    # Phase 1: L0 Security, XSS Defense & 4-Delimiter Math Integrity
    # =========================================================================
    def phase_1_security_and_katex(self):
        print("\n============================================================")
        print("  [Phase 1] L0 Security, XSS Defense & Math Delimiter Check")
        print("============================================================")

        xss_patterns = [
            (r"<\s*script\b", "裸 <script> 标签"),
            (r"javascript\s*:", "javascript: 伪协议"),
            (r"\bonerror\s*=", "onerror 危险内联事件"),
            (r"\bonload\s*=", "onload 危险内联事件"),
            (r"\beval\s*\(", "裸 eval 执行注入"),
        ]

        rows = self.cursor.execute(
            "SELECT uid, body, options_json, answer, solution FROM questions"
        ).fetchall()

        xss_hits = []
        invalid_opt_json = []
        scanned_segments = 0
        brace_errors = []
        delim_errors = []

        for uid, body, opt_json, ans, sol in rows:
            opts = []
            if opt_json:
                try:
                    parsed = json.loads(opt_json)
                    if isinstance(parsed, list):
                        opts = [str(x) for x in parsed]
                    else:
                        self.diagnostics["phase1_options_json_errors"] += 1
                        invalid_opt_json.append((uid, f"non-list:{type(parsed).__name__}"))
                except (json.JSONDecodeError, TypeError) as exc:
                    self.diagnostics["phase1_options_json_errors"] += 1
                    invalid_opt_json.append((uid, str(exc)))
            fields = [str(body or ""), *opts, str(ans or ""), str(sol or "")]
            full_text = " ".join(fields)
            for pat, desc in xss_patterns:
                if re.search(pat, full_text, re.IGNORECASE):
                    xss_hits.append((uid, desc))
                    break

            for text in fields:
                if not text:
                    continue
                segs, errs = extract_math_segments(text)
                if errs:
                    delim_errors.append((uid, errs[0]))
                for seg in segs:
                    scanned_segments += 1
                    if count_unbalanced_braces(seg):
                        brace_errors.append((uid, seg[:60]))

        if invalid_opt_json:
            self.add_finding(
                "L0",
                "High",
                "Phase 1 options_json 解析失败",
                f"异常数: {len(invalid_opt_json)}, 样本: {invalid_opt_json[:5]}",
            )
        else:
            self.log_pass()

        if not xss_hits:
            self.log_pass()
            print(f"  [L0 XSS] 全库 {len(rows)} 题 0 高危特征。")
        else:
            self.add_finding("L0", "Critical", "试题存在 XSS 高危特征", f"命中数: {len(xss_hits)}, 样本: {xss_hits[:5]}")

        if not delim_errors and not brace_errors:
            self.log_pass()
            print(f"  [L0 数学定界符] 全字段扫描 {scanned_segments} 处公式片段（4种定界符），0 未闭合定界符，0 花括号不对称。")
        else:
            if delim_errors:
                self.add_finding("L0", "High", "数学定界符未闭合", f"异常数: {len(delim_errors)}, 样本: {delim_errors[:5]}")
            if brace_errors:
                self.add_finding("L0", "High", "LaTeX 花括号不对称", f"异常数: {len(brace_errors)}, 样本: {brace_errors[:5]}")

    # =========================================================================
    # Phase 2: L1 Topology, NULL/JSON Integrity & Case-Sensitive Disk Images
    # =========================================================================
    def phase_2_topology_and_images(self):
        print("\n============================================================")
        print("  [Phase 2] L1 Topology, JSON Validity & Case-Sensitive Images")
        print("============================================================")

        orphan_q = self.cursor.execute(
            "SELECT COUNT(*) FROM questions q LEFT JOIN papers p ON q.paper_id = p.paper_id WHERE p.paper_id IS NULL"
        ).fetchone()[0]
        if orphan_q == 0:
            self.log_pass()
        else:
            self.add_finding("L1", "Critical", "存在孤儿题目", f"发现 {orphan_q} 道无对应试卷记录")

        mismatched_papers = self.cursor.execute(
            """
            SELECT p.paper_id, p.total_questions, COUNT(q.uid)
            FROM papers p LEFT JOIN questions q ON p.paper_id = q.paper_id
            GROUP BY p.paper_id HAVING p.total_questions != COUNT(q.uid)
            """
        ).fetchall()
        if not mismatched_papers:
            self.log_pass()
        else:
            self.add_finding("L1", "High", "试卷标称题量与实际题数不一致", f"失配试卷: {mismatched_papers[:5]}")

        null_critical = self.cursor.execute(
            """
            SELECT COUNT(*) FROM questions
            WHERE uid IS NULL OR paper_id IS NULL OR section IS NULL
               OR question_number IS NULL OR primary_category IS NULL OR difficulty IS NULL
               OR body IS NULL OR options_json IS NULL OR images_json IS NULL
               OR subtags_json IS NULL OR methods_json IS NULL OR adaptation_json IS NULL
            """
        ).fetchone()[0]
        if null_critical == 0:
            self.log_pass()
        else:
            self.add_finding("L1", "Critical", "试题关键字段存在 NULL", f"记录数: {null_critical}")

        # Validate ALL 5 JSON columns
        bad_json = []
        rows = self.cursor.execute(
            "SELECT uid, body, options_json, solution, images_json, subtags_json, methods_json, adaptation_json FROM questions"
        ).fetchall()
        img_exact, repaint_exact = build_exact_disk_image_sets()
        img_src_re = re.compile(r'<img\b[^>]*\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)
        missing_or_case_imgs = []
        total_img_refs = 0

        def check_img_ref(uid: str, source_field: str, raw_path: str):
            nonlocal total_img_refs
            if not raw_path or raw_path.startswith("http://") or raw_path.startswith("https://") or raw_path.startswith("data:"):
                return
            total_img_refs += 1
            p = raw_path.lstrip("/")
            if p.startswith("img/"):
                rel = p[4:]
                if rel not in img_exact:
                    missing_or_case_imgs.append((uid, source_field, raw_path))
            elif p.startswith("img_repaint/"):
                rel = p[12:]
                if rel not in repaint_exact:
                    missing_or_case_imgs.append((uid, source_field, raw_path))
            else:
                missing_or_case_imgs.append((uid, source_field, raw_path))

        for uid, body, opt_j, sol, img_j, sub_j, met_j, adp_j in rows:
            parsed_cols = {}
            for col_name, raw_j in [
                ("options_json", opt_j),
                ("images_json", img_j),
                ("subtags_json", sub_j),
                ("methods_json", met_j),
                ("adaptation_json", adp_j),
            ]:
                try:
                    parsed_cols[col_name] = json.loads(raw_j)
                except (json.JSONDecodeError, TypeError) as exc:
                    self.diagnostics["phase2_json_errors"] += 1
                    bad_json.append((uid, col_name, str(exc)))

            # Check HTML <img> in body, options_json, solution
            for fname, txt in [("body", body or ""), ("solution", sol or "")]:
                for src in img_src_re.findall(txt):
                    check_img_ref(uid, fname, src)
            opts = parsed_cols.get("options_json")
            if isinstance(opts, list):
                for idx, o in enumerate(opts):
                    for src in img_src_re.findall(str(o)):
                        check_img_ref(uid, f"option_{idx}", src)

            # Check images_json entries
            imgs = parsed_cols.get("images_json")
            if isinstance(imgs, list):
                for item in imgs:
                    p = item.get("path", "") if isinstance(item, dict) else str(item)
                    if p:
                        check_img_ref(uid, "images_json", p)

        if not bad_json:
            self.log_pass()
        else:
            self.add_finding("L1", "High", "JSON 字段格式非法", f"非法数: {len(bad_json)}, 样本: {bad_json[:5]}")

        if not missing_or_case_imgs:
            self.log_pass()
            print(f"  [L1 图片校验] 共校验 {total_img_refs} 处图片引用（含大小写敏感磁盘比对），0 缺失 / 0 大小写失配。")
        else:
            self.add_finding(
                "L1",
                "High",
                "图片路径在磁盘不存在或大小写不匹配（Linux/Vercel 会 404）",
                f"异常引用数: {len(missing_or_case_imgs)}/{total_img_refs}, 样本: {missing_or_case_imgs[:8]}",
            )

    # =========================================================================
    # Phase 3: L2 ALL Choice Questions Regularity (All ~6,989 rows!)
    # =========================================================================
    def phase_3_dual_oracle_and_concordance(self):
        print("\n============================================================")
        print("  [Phase 3] L2 Full Choice-Question Options & Answer Audit")
        print("============================================================")

        placeholders = ",".join(["?"] * len(CHOICE_SECTIONS))
        choice_rows = self.cursor.execute(
            f"SELECT uid, section, options_json, answer FROM questions WHERE section IN ({placeholders})",
            CHOICE_SECTIONS,
        ).fetchall()

        invalid_options = []
        duplicate_options = []
        invalid_single_ans = []
        invalid_multi_ans = []
        single_cnt = 0
        multi_cnt = 0

        for uid, section, opt_json, ans in choice_rows:
            clean_ans = (ans or "").strip()
            try:
                opts = json.loads(opt_json) if opt_json else None
            except (json.JSONDecodeError, TypeError):
                self.diagnostics["phase3_options_json_errors"] += 1
                opts = None

            min_opts = 4 if section in ("单选题", "多选题") else 2
            if not isinstance(opts, list) or len(opts) < min_opts or any(not str(o).strip() for o in opts):
                invalid_options.append((uid, section, len(opts) if isinstance(opts, list) else type(opts).__name__))
            else:
                norm_opts = [str(o).strip() for o in opts]
                if len(set(norm_opts)) != len(norm_opts):
                    duplicate_options.append((uid, section))

            if section == "多选题":
                multi_cnt += 1
                if not re.match(r"^[A-D]{2,4}$", clean_ans) or list(clean_ans) != sorted(list(clean_ans)):
                    invalid_multi_ans.append((uid, ans))
            else:
                single_cnt += 1
                allowed_dual = ALLOWED_DUAL_SINGLE_CHOICE.get(uid)
                if re.match(r"^[A-F]$", clean_ans):
                    opt_idx = ord(clean_ans) - ord("A")
                    if not isinstance(opts, list) or opt_idx < len(opts):
                        continue
                if allowed_dual and clean_ans == allowed_dual:
                    continue
                invalid_single_ans.append((uid, ans))

        if not invalid_options and not duplicate_options:
            self.log_pass()
            print(f"  [L2 全量选项] 全部 {len(choice_rows)} 道选择题 options_json 有效且无重复选项。")
        else:
            if invalid_options:
                self.add_finding("L2", "High", "选择题 options_json 无效或选项不足", f"异常数: {len(invalid_options)}, 样本: {invalid_options[:5]}")
            if duplicate_options:
                self.add_finding("L2", "Medium", "选择题存在重复选项", f"异常数: {len(duplicate_options)}, 样本: {duplicate_options[:5]}")

        if not invalid_single_ans:
            self.log_pass()
            print(f"  [L2 单选答案] 全部 {single_cnt} 道单选/选择题答案格式规范。")
        else:
            self.add_finding("L2", "High", "单选题答案格式异常", f"异常数: {len(invalid_single_ans)}/{single_cnt}, 样本: {invalid_single_ans[:8]}")

        if not invalid_multi_ans:
            self.log_pass()
            print(f"  [L2 多选答案] 全部 {multi_cnt} 道多选题答案符合字典序 ^[A-D]{{2,4}}$。")
        else:
            self.add_finding("L2", "High", "多选题答案格式异常", f"异常数: {len(invalid_multi_ans)}/{multi_cnt}, 样本: {invalid_multi_ans[:5]}")

    # =========================================================================
    # Phase 4: L3 Score Conservation, Difficulty Gradient & Monotonicity
    # =========================================================================
    def phase_4_score_conservation_and_gradient(self):
        print("\n============================================================")
        print("  [Phase 4] L3 Score Conservation, Gradient & Monotonicity")
        print("============================================================")

        # 1. Score conservation across ALL papers with positive total_score (elective papers allow mutually exclusive 选考/选做)
        papers_scored = self.cursor.execute(
            "SELECT paper_id, paper_name, total_score FROM papers WHERE total_score IS NOT NULL AND total_score > 0"
        ).fetchall()
        score_mismatches = []
        for pid, pname, declared in papers_scored:
            q_rows = self.cursor.execute(
                "SELECT section, score FROM questions WHERE paper_id = ?", (pid,)
            ).fetchall()
            raw_sum = sum(r[1] or 0 for r in q_rows)
            if raw_sum == declared:
                continue
            # Check mutually-exclusive elective sum: mandatory + 1 elective
            electives = [r[1] or 0 for r in q_rows if any(k in (r[0] or "") for k in ("选考", "选做", "选作"))]
            mandatory = sum(r[1] or 0 for r in q_rows if not any(k in (r[0] or "") for k in ("选考", "选做", "选作")))
            if electives and (mandatory + max(electives) == declared or mandatory + min(electives) == declared):
                continue
            score_mismatches.append((pid, declared, raw_sum))

        if not score_mismatches:
            self.log_pass()
            print(f"  [L3 分值守恒] 全部 {len(papers_scored)} 套试卷分值守恒。")
        else:
            self.add_finding("L3", "High", "试卷总分与小题分值不守恒", f"失配试卷数: {len(score_mismatches)}, 样本: {score_mismatches[:5]}")

        # 2. Difficulty gradient
        diff_counts = dict(self.cursor.execute("SELECT difficulty, COUNT(*) FROM questions GROUP BY difficulty").fetchall())
        tot = sum(diff_counts.values()) or 1
        r_basic = diff_counts.get("基础", 0) / tot
        r_mid = diff_counts.get("中档", 0) / tot
        r_hard = diff_counts.get("压轴", 0) / tot
        print(f"  [L3 难度梯度] 基础: {r_basic:.1%} | 中档: {r_mid:.1%} | 压轴: {r_hard:.1%}")
        if 0.20 <= r_basic <= 0.45 and 0.35 <= r_mid <= 0.65 and 0.10 <= r_hard <= 0.30:
            self.log_pass()
        else:
            self.add_finding("L3", "Medium", "难度梯度分布偏离合理区间", f"基础={r_basic:.1%}, 中档={r_mid:.1%}, 压轴={r_hard:.1%}")

        # 3. Ordered Question Number Monotonicity (explicit ORDER BY question_number ASC!)
        paper_qnums = {}
        for pid, qnum in self.cursor.execute(
            "SELECT paper_id, question_number FROM questions ORDER BY paper_id ASC, question_number ASC"
        ).fetchall():
            paper_qnums.setdefault(pid, []).append(qnum)

        non_monotonic = []
        for pid, nums in paper_qnums.items():
            if nums != list(range(1, len(nums) + 1)):
                non_monotonic.append((pid, nums[:6]))

        if not non_monotonic:
            self.log_pass()
            print(f"  [L3 题号单调] 全部 {len(paper_qnums)} 套试卷小题编号严格 1..N 连续单调。")
        else:
            self.add_finding("L3", "Medium", "试卷小题编号存在断号或乱序", f"异常试卷数: {len(non_monotonic)}, 样本: {non_monotonic[:5]}")

    # =========================================================================
    # Phase 5: L4 Real Solution Arithmetic & \frac Funnel
    # =========================================================================
    def phase_5_arithmetic_funnel(self):
        print("\n============================================================")
        print("  [Phase 5] L4 Solution Arithmetic & \\frac Funnel")
        print("============================================================")

        rows = self.cursor.execute(
            "SELECT uid, solution FROM questions WHERE solution IS NOT NULL AND length(solution) > 20"
        ).fetchall()

        checked = 0
        frac_checked = 0
        passed = 0
        funneled = 0
        failures = []

        for uid, sol in rows:
            for line in sol.split("\n"):
                segs, _ = extract_math_segments(line)
                for seg in segs:
                    for clause in re.split(r"[,，;；]|\\Rightarrow|\\implies|\\iff|\\therefore|\\quad", seg):
                        if "=" not in clause or any(
                            op in clause for op in ("\\ne", "\\neq", "\\le", "\\ge", "\\leq", "\\geq", "<", ">", "\\approx", "\\equiv")
                        ):
                            continue
                        parts = clause.split("=")
                        for lhs, rhs in zip(parts, parts[1:]):
                            lhs, rhs = lhs.strip(), rhs.strip()
                            if not lhs or not rhs:
                                continue
                            if not any(
                                op in lhs for op in ("+", "-", "*", "/", "×", "÷", "\\times", "\\cdot", "\\div", "\\frac", "\\dfrac", "\\tfrac")
                            ):
                                continue
                            if re.fullmatch(r"-\d+(?:\.\d+)?", lhs):
                                continue
                            vl = eval_arithmetic_expr(lhs)
                            vr = eval_arithmetic_expr(rhs)
                            if vl is None or vr is None:
                                continue
                            checked += 1
                            if "frac" in lhs or "frac" in rhs:
                                frac_checked += 1
                            if abs(vl - vr) <= 1e-4 * max(1.0, abs(vl), abs(vr)):
                                passed += 1
                            else:
                                if any(k in line for k in ("矛盾", "无解", "舍去", "不符", "假设", "若", "不等式", "错误", "不成立")):
                                    funneled += 1
                                else:
                                    failures.append((uid, f"{lhs} = {rhs}", vl, vr))

        print(
            f"  [L4 算式漏斗] 校验 {checked} 处数值等式（含 \\frac {frac_checked} 处），"
            f"通过 {passed} 处，反例分流 {funneled} 处，失配 {len(failures)} 处。"
        )
        if checked < 50:
            self.add_finding("L4", "High", "算式漏斗覆盖率异常偏低", f"仅检测 {checked} 处等式（期望 >= 50）")
        elif failures:
            self.add_finding("L4", "Medium", "解析文案数值等式失真", f"失配数: {len(failures)}, 样本: {failures[:5]}")
        else:
            self.log_pass()

    # =========================================================================
    # Phase 6: L5 Frontend Single-Source & Hygiene
    # =========================================================================
    def phase_6_frontend_hygiene(self):
        print("\n============================================================")
        print("  [Phase 6] L5 Frontend Single-Source & Hygiene")
        print("============================================================")

        if not WEB_SYSTEM_DIR.exists():
            self.log_pass()
        else:
            self.add_finding("L5", "Medium", "冗余目录 web_system/ 仍然存在", "应统一以 public/ 作为唯一前端目录", "web_system/")

        if not INDEX_HTML_PATH.is_file() or not APP_JS_PATH.is_file() or not STYLE_CSS_PATH.is_file():
            self.add_finding("L5", "Critical", "public/ 前端核心文件缺失", "缺少 index.html / app.js / style.css", "public/")
            return

        html = INDEX_HTML_PATH.read_text(encoding="utf-8")
        js = APP_JS_PATH.read_text(encoding="utf-8")
        css = STYLE_CSS_PATH.read_text(encoding="utf-8")

        # 1. @media print single source in style.css only
        if "@media print" not in html and "@media print" in css:
            self.log_pass()
        else:
            self.add_finding("L5", "Medium", "@media print 样式重复或缺失", "index.html 不应重复定义 @media print，应仅保留在 public/style.css")

        # 2. Local static asset paths exist in public/
        local_links = [
            link
            for link in (
                re.findall(r'<link[^>]+href="([^"]+)"', html)
                + re.findall(r'<script[^>]+src="([^"]+)"', html)
            )
            if not link.startswith(("http://", "https://", "//", "data:"))
        ]
        missing_assets = [lnk for lnk in local_links if not (PUBLIC_DIR / lnk.lstrip("/")).is_file()]
        if not missing_assets:
            self.log_pass()
        else:
            self.add_finding("L5", "High", "public/index.html 引用了不存在的本地资源", f"缺失资源: {missing_assets}", "public/index.html")

        # 3. No Tailwind v4 / invalid utility classes
        invalid_tw_re = re.compile(r"(?<![\w-])(?:shadow-xs|shadow-2xs|backdrop-blur-xs|py-0\.2|flex-2)(?![\w-])")
        tw_hits = invalid_tw_re.findall(html) + invalid_tw_re.findall(js)
        if not tw_hits:
            self.log_pass()
        else:
            self.add_finding("L5", "Low", "前端存在无效 Tailwind v4 工具类", f"命中 {len(tw_hits)} 处: {Counter(tw_hits)}")

        # 4. No blocking alert() calls in public/app.js
        js_no_comments = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", js)
        alert_hits = re.findall(r"(?<![\w.$])(?:window\.)?alert\s*\(", js_no_comments)
        if not alert_hits:
            self.log_pass()
        else:
            self.add_finding("L5", "Low", "public/app.js 仍存在阻塞式 alert() 调用", f"命中 {len(alert_hits)} 处", "public/app.js")

        print("  [L5 前端巡检] 完成 public/ 目录单源、打印样式、资源链接、Tailwind 类及 alert() 检查。")

    # =========================================================================
    # Phase 7: L6 Ephemeral Live HTTP Server API & Security Checks
    # =========================================================================
    def phase_7_api_and_security(self):
        print("\n============================================================")
        print("  [Phase 7] L6 Ephemeral HTTP Server API & Security Checks")
        print("============================================================")
        if self.skip_api:
            print("  [L6 跳过] 指定了 --skip-api。")
            return

        httpd = None
        thread = None
        if self.base_url:
            parsed = urllib.parse.urlparse(self.base_url)
            host = parsed.hostname or "127.0.0.1"
            port = parsed.port or 80
        else:
            if str(WORKSPACE) not in sys.path:
                sys.path.insert(0, str(WORKSPACE))
            import server

            class _QuietHandler(server.GaokaoMathHandler):
                def log_message(self, format, *args):
                    pass

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
            host, port = httpd.server_address
            thread = threading.Thread(target=httpd.serve_forever, daemon=True)
            thread.start()

        try:
            def request(method: str, path: str, body: bytes = None, headers: dict = None):
                conn = http.client.HTTPConnection(host, port, timeout=5)
                try:
                    hdrs = dict(headers or {})
                    if body is not None:
                        hdrs.setdefault("Content-Type", "application/json")
                        hdrs.setdefault("Content-Length", str(len(body)))
                    conn.request(method, path, body=body, headers=hdrs)
                    resp = conn.getresponse()
                    data = resp.read()
                    return resp.status, dict(resp.getheaders()), data
                finally:
                    conn.close()

            # Core endpoints
            cat_q = urllib.parse.quote("函数与导数")
            diff_q = urllib.parse.quote("压轴")
            api_checks = [
                ("GET", "/api/health", 200, lambda d: d.get("status") == "ok" and d.get("questions", 0) > 0),
                ("GET", "/api/stats", 200, lambda d: d.get("meta", {}).get("total_questions") == self.inventory.get("questions")),
                ("GET", "/api/catalog", 200, lambda d: len(d.get("papers", [])) == self.inventory.get("papers")),
                ("GET", "/api/papers", 200, lambda d: d.get("total") == self.inventory.get("papers")),
                ("GET", "/api/paper?id=P-2024-new_gaokao_paper_1", 200, lambda d: d.get("paper", {}).get("year") == 2024),
                ("GET", f"/api/questions?year=2024&category={cat_q}&difficulty={diff_q}&limit=5", 200, lambda d: len(d.get("questions", [])) > 0),
                ("GET", "/api/paper?id=NON_EXISTENT_PAPER_999", 404, None),
            ]
            for method, route, exp_status, validator in api_checks:
                status, _, raw = request(method, route)
                if status != exp_status:
                    self.add_finding("L6", "High", f"API 状态码异常: {route}", f"期望 {exp_status}, 实际 {status}")
                    continue
                if validator:
                    try:
                        data = json.loads(raw.decode("utf-8"))
                    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                        self.diagnostics["phase7_api_json_errors"] += 1
                        self.add_finding("L6", "High", f"API 响应 JSON 解析失败: {route}", str(exc))
                        continue
                    if not validator(data):
                        self.add_finding("L6", "High", f"API 响应校验失败: {route}", raw.decode("utf-8", "replace")[:200])
                        continue
                self.log_pass()

            # Security probes: path traversal, limit=-1 cap, HEAD 0-body
            for bad_path in ("/../server.py", "/img/../../server.py", "/img_repaint//etc/hosts"):
                st, _, _ = request("GET", bad_path)
                if st in (400, 403, 404):
                    self.log_pass()
                else:
                    self.add_finding("L6", "Critical", f"路径穿越未拦截: {bad_path}", f"返回状态码 {st}")

            st, _, raw = request("GET", "/api/questions?limit=-1")
            limit_ok = False
            if st == 200:
                try:
                    limit_ok = len(json.loads(raw.decode("utf-8")).get("questions", [])) <= 100
                except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                    self.diagnostics["phase7_api_json_errors"] += 1
                    self.add_finding("L6", "High", "LIMIT -1 响应 JSON 解析失败", str(exc))
                    limit_ok = True  # finding already recorded
            if st == 200 and limit_ok:
                self.log_pass()
            elif st != 200:
                self.add_finding("L6", "Critical", "LIMIT -1 防护失效", f"status={st}, body_bytes={len(raw)}")

            st, _, raw = request("HEAD", "/api/stats")
            if st == 200 and len(raw) == 0:
                self.log_pass()
            else:
                self.add_finding("L6", "High", "HEAD /api/stats 违反 RFC 9110", f"status={st}, body_bytes={len(raw)}")

            print(f"  [L6 接口与安全] 已在 http://{host}:{port} 完成核心 API 与安全边界实时测试。")
        finally:
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()
            if thread is not None:
                thread.join(timeout=3)

    # =========================================================================
    # Phase 8: L7/L8 Fingerprint Signoff (Strictly Read-Only by Default)
    # =========================================================================
    def phase_8_fingerprint_and_claim_audit(self):
        print("\n============================================================")
        print("  [Phase 8] L7/L8 Fingerprint Signoff & Claim Audit")
        print("============================================================")

        if not SIGNOFF_STATE_PATH.is_file():
            self.add_finding("L7", "Medium", "缺少人工审定指纹文件", f"未找到 {SIGNOFF_STATE_PATH}")
        else:
            historical = None
            try:
                historical = json.loads(SIGNOFF_STATE_PATH.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                self.diagnostics["signoff_json_errors"] += 1
                self.add_finding(
                    "L7",
                    "High",
                    "人工审定指纹文件读取或解析失败",
                    str(exc),
                    _rel_display(SIGNOFF_STATE_PATH),
                )
            if isinstance(historical, dict):
                updated = {}
                for uid, entry in historical.items():
                    if not isinstance(entry, dict):
                        self.diagnostics["signoff_entry_errors"] += 1
                        self.add_finding(
                            "L7",
                            "High",
                            f"审定条目格式异常: {uid}",
                            f"期望 dict，实际 {type(entry).__name__}",
                            _rel_display(SIGNOFF_STATE_PATH),
                        )
                        continue
                    row = self.cursor.execute("SELECT solution FROM questions WHERE uid = ?", (uid,)).fetchone()
                    if row is None:
                        self.diagnostics["signoff_missing_uid"] += 1
                        self.add_finding(
                            "L7",
                            "High",
                            f"审定条目在数据库中缺失: {uid}",
                            f"signoff_state.json 中的 {uid} 在 questions 表中不存在，无法校验内容指纹",
                            _rel_display(SIGNOFF_STATE_PATH),
                        )
                        updated[uid] = entry
                        continue
                    sol = row[0] or ""
                    digest = hashlib.sha256(sol.encode("utf-8")).hexdigest()[:16]
                    prev_hash = entry.get("hash")
                    prev_status = entry.get("status")
                    if prev_status != "APPROVED":
                        self.add_finding("L7", "High", f"审定条目未签核: {uid}", f"status={prev_status}")
                    elif prev_hash != digest:
                        if self.update_signoff:
                            updated[uid] = {**entry, "hash": digest, "length": len(sol), "status": "APPROVED"}
                        else:
                            self.add_finding(
                                "L7",
                                "Medium",
                                f"审定注记内容指纹变化: {uid}",
                                f"期望 {prev_hash}, 实际 {digest}（如属预期修复请显式运行 --update-signoff）",
                            )
                            updated[uid] = entry
                    else:
                        self.log_pass()
                        updated[uid] = entry

                if self.update_signoff:
                    SIGNOFF_STATE_PATH.write_text(
                        json.dumps(updated, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                    )
                    print(f"  [L7 指纹更新] 已按 --update-signoff 刷新 {SIGNOFF_STATE_PATH.name}。")
                else:
                    print(f"  [L7 指纹只读校验] 已校验 {len(historical)} 条指纹记录（严格只读，未修改磁盘文件）。")
            elif historical is not None:
                self.diagnostics["signoff_json_errors"] += 1
                self.add_finding(
                    "L7",
                    "High",
                    "人工审定指纹文件根节点类型非法",
                    f"期望 dict，实际 {type(historical).__name__}",
                    _rel_display(SIGNOFF_STATE_PATH),
                )

        try:
            with open(ANALYSIS_JSON_PATH, "r", encoding="utf-8") as f:
                analysis = json.load(f)
        except (OSError, json.JSONDecodeError) as exc:
            self.diagnostics["json_file_load_errors"] += 1
            self.add_finding(
                "L8",
                "High",
                "analysis/gaokao_analysis_data.json 读取或解析失败",
                str(exc),
                str(ANALYSIS_JSON_PATH.relative_to(WORKSPACE)),
            )
            return
        pillars = analysis.get("core_pillars", [])
        for pillar in pillars:
            cat = pillar.get("category")
            avg_sc = pillar.get("avg_score")
            freq = pillar.get("frequency", "")
            if str(avg_sc) in freq:
                self.log_pass()
            else:
                self.add_finding("L8", "Medium", "core_pillars 均分与文案不一致", f"{cat}: avg_score={avg_sc} vs '{freq}'")
        print(f"  [L8 声明校验] 已校验 {len(pillars)} 项 core_pillars 均分与文案一致性。")

    # =========================================================================
    # Phase 9: Summary Report
    # =========================================================================
    def phase_9_arbitration_and_report(self):
        print("\n============================================================")
        print("  [Phase 9] L0 ~ L8 Arbitration & Summary Report")
        print("============================================================")
        if self.inventory:
            print(
                f"  • 试卷: {self.inventory['papers']} 套 | 试题: {self.inventory['questions']} 道 | "
                f"年份: {self.inventory['years']} | 考点大类: {self.inventory['categories']}"
            )
        if self.diagnostics:
            print(f"  • 诊断计数器 (异常/解析/缺失): {dict(self.diagnostics)}")
        print(f"\n[Systematic Verifier] 实际校验项通过: {self.passed_checks} 项")
        print(f"[Systematic Verifier] 发现缺陷总数:   {len(self.findings)} 项\n")
        for idx, f in enumerate(self.findings, 1):
            print(f"[{idx}] [{f['layer']}] ({f['severity']}) {f['title']}")
            print(f"    详情: {f['body']}")
            if f["file"]:
                print(f"    文件: {f['file']}")
        return len(self.findings) == 0

    def run_all(self):
        try:
            self.phase_0_inventory_and_interlock()
            self.phase_1_security_and_katex()
            self.phase_2_topology_and_images()
            self.phase_3_dual_oracle_and_concordance()
            self.phase_4_score_conservation_and_gradient()
            self.phase_5_arithmetic_funnel()
            self.phase_6_frontend_hygiene()
            self.phase_7_api_and_security()
            self.phase_8_fingerprint_and_claim_audit()
            return self.phase_9_arbitration_and_report()
        finally:
            self.conn.close()


def main():
    parser = argparse.ArgumentParser(description="GaokaoMath strictly read-only systematic verifier")
    parser.add_argument("--update-signoff", action="store_true", help="Explicitly update tests/signoff_state.json")
    parser.add_argument("--base-url", default=None, help="Existing server base URL (default: ephemeral local server)")
    parser.add_argument("--skip-api", action="store_true", help="Skip Phase 7 live HTTP server checks")
    args = parser.parse_args()

    verifier = SystematicVerifier(
        update_signoff=args.update_signoff,
        base_url=args.base_url,
        skip_api=args.skip_api,
    )
    ok = verifier.run_all()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

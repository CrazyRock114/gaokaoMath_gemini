#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/test_data_integrity.py
Strictly read-only (?mode=ro) database, asset, taxonomy, analytics, and
ground-truth mathematical integrity test suite for GaokaoMath.
"""

import json
import os
import re
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
DB_PATH = WORKSPACE / "question_bank" / "gaokao_math.db"
ANALYSIS_JSON_PATH = WORKSPACE / "analysis" / "gaokao_analysis_data.json"
CATALOG_JSON_PATH = WORKSPACE / "question_bank" / "catalog.json"
LATEX_CONTENT_DIR = WORKSPACE / "latex_source" / "content"
IMG_DIR = WORKSPACE / "latex_source" / "img"
IMG_REPAINT_DIR = WORKSPACE / "latex_source" / "img_repaint"
ENRICHMENT_MANIFEST_PATH = WORKSPACE / "data_overrides" / "enrichment" / "enrichment_manifest.json"


def _open_ro() -> sqlite3.Connection:
    return sqlite3.connect(DB_PATH.resolve().as_uri() + "?mode=ro", uri=True)


def _walk_exact_relpaths(base_dir: Path) -> set:
    exact = set()
    if base_dir.is_dir():
        for root, _, files in os.walk(base_dir):
            for fname in files:
                rel = os.path.relpath(os.path.join(root, fname), base_dir).replace(os.sep, "/")
                exact.add(rel)
    return exact


def _strip_tex_comments(tex: str) -> str:
    # Remove full-line and unescaped inline TeX comments for accurate macro detection
    out_lines = []
    for line in tex.splitlines():
        m = re.search(r"(?<!\\)(?:\\\\)*%", line)
        out_lines.append(line[: m.start()] if m else line)
    return "\n".join(out_lines)


def _extract_tex_problems(tex: str):
    """Split on \\begin{problem} so each slice covers the stem plus its trailing answer & solution."""
    parts = re.split(r"\\begin\{problem\}(?:\[[^\]]*\])?", tex)
    return parts[1:] if len(parts) > 1 else []


class TestDataIntegrity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.conn = _open_ro()
        cls.conn.row_factory = sqlite3.Row

    @classmethod
    def tearDownClass(cls):
        cls.conn.close()

    def test_sqlite_structural_health(self):
        integrity = self.conn.execute("PRAGMA integrity_check").fetchone()[0]
        self.assertEqual(integrity, "ok")
        fk_errors = self.conn.execute("PRAGMA foreign_key_check").fetchall()
        self.assertEqual(len(fk_errors), 0, f"Foreign key violations: {fk_errors[:5]}")
        journal = self.conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
        self.assertEqual(journal, "delete", f"Vercel RO requires journal_mode=delete, got {journal}")

    def test_zero_nulls_across_all_columns(self):
        for table in ("papers", "questions"):
            cols = [r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})").fetchall()]
            for col in cols:
                cnt = self.conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {col} IS NULL").fetchone()[0]
                self.assertEqual(cnt, 0, f"Found {cnt} NULL values in {table}.{col}")

    def test_zero_invalid_json_blobs(self):
        json_cols = ("options_json", "images_json", "subtags_json", "methods_json", "adaptation_json")
        rows = self.conn.execute(f"SELECT uid, {', '.join(json_cols)} FROM questions").fetchall()
        bad = []
        for r in rows:
            for col in json_cols:
                try:
                    json.loads(r[col])
                except Exception as exc:
                    bad.append((r["uid"], col, str(exc)))
        self.assertEqual(len(bad), 0, f"Invalid JSON blobs ({len(bad)}): {bad[:5]}")

    def test_zero_dropped_texfigure_vs_latex_source(self):
        papers = self.conn.execute("SELECT paper_id, file_path FROM papers").fetchall()
        q_map = {}
        for r in self.conn.execute(
            "SELECT paper_id, question_number, uid, body, options_json, solution, has_image FROM questions"
        ).fetchall():
            q_map[(r["paper_id"], r["question_number"])] = r

        dropped = []
        texfig_re = re.compile(r"\\(?:choice)?texfigure(?:\[[^\]]*\])?\{([^}]+)\}")
        sol_env_re = re.compile(r"\\begin\{solution\}[\s\S]*?\\end\{solution\}")

        for p in papers:
            tex_file = LATEX_CONTENT_DIR / p["file_path"]
            if not tex_file.is_file():
                continue
            tex = _strip_tex_comments(tex_file.read_text(encoding="utf-8", errors="replace"))
            blocks = _extract_tex_problems(tex)
            for idx, blk in enumerate(blocks, 1):
                all_figs = texfig_re.findall(blk)
                if not all_figs:
                    continue
                q = q_map.get((p["paper_id"], idx))
                if not q:
                    dropped.append((p["paper_id"], idx, "missing_db_row"))
                    continue
                stem_only = blk.split(r"\end{problem}", 1)[0]
                stem_only = sol_env_re.sub("", stem_only)
                stem_figs = texfig_re.findall(stem_only)
                combined_stem = (q["body"] or "") + " " + (q["options_json"] or "")
                combined_all = combined_stem + " " + (q["solution"] or "")
                if stem_figs:
                    if "<img" not in combined_stem.lower() or not q["has_image"]:
                        dropped.append((q["uid"], "stem_texfigure_dropped", stem_figs))
                else:
                    # Solution-only \texfigure
                    if "<img" not in combined_all.lower():
                        dropped.append((q["uid"], "solution_texfigure_dropped", all_figs))

        self.assertEqual(len(dropped), 0, f"Dropped \\texfigure diagrams ({len(dropped)}): {dropped[:10]}")

    def test_zero_case_mismatched_image_paths_vs_disk(self):
        img_exact = _walk_exact_relpaths(IMG_DIR)
        repaint_exact = _walk_exact_relpaths(IMG_REPAINT_DIR)
        img_src_re = re.compile(r'<img\b[^>]*\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)

        bad_paths = []
        rows = self.conn.execute("SELECT uid, body, options_json, solution, images_json FROM questions").fetchall()

        def verify(uid, field, raw_path):
            if not raw_path or raw_path.startswith(("http://", "https://", "data:")):
                return
            p = raw_path.lstrip("/")
            if p.startswith("img/"):
                if p[4:] not in img_exact:
                    bad_paths.append((uid, field, raw_path))
            elif p.startswith("img_repaint/"):
                if p[12:] not in repaint_exact:
                    bad_paths.append((uid, field, raw_path))
            else:
                bad_paths.append((uid, field, raw_path))

        for r in rows:
            uid = r["uid"]
            for fname in ("body", "solution"):
                for src in img_src_re.findall(r[fname] or ""):
                    verify(uid, fname, src)
            for idx, opt in enumerate(json.loads(r["options_json"] or "[]")):
                for src in img_src_re.findall(str(opt)):
                    verify(uid, f"option_{idx}", src)
            for item in json.loads(r["images_json"] or "[]"):
                p = item.get("path", "") if isinstance(item, dict) else str(item)
                if p:
                    verify(uid, "images_json", p)

        self.assertEqual(len(bad_paths), 0, f"Missing or case-mismatched image paths ({len(bad_paths)}): {bad_paths[:10]}")

    def test_zero_leaked_percent_comments_or_opt_prefixes(self):
        rows = self.conn.execute("SELECT uid, body, options_json, answer, solution FROM questions").fetchall()
        leaked_comments = []
        leaked_opts = []
        dup_endings = []

        line_comment_re = re.compile(r"(?m)^\s*%")
        th_percent_re = re.compile(r"<th\b[^>]*>[^<]*%\s*(?:\n|$)", re.IGNORECASE)
        opt_prefix_re = re.compile(r"^\[(?:甲|乙|丙|丁|A|B|C|D|文|理)\]")

        for r in rows:
            uid = r["uid"]
            body = (r["body"] or "").lstrip()
            if opt_prefix_re.match(body):
                leaked_opts.append((uid, body[:40]))
            for fname in ("body", "answer", "solution"):
                txt = r[fname] or ""
                if line_comment_re.search(txt) or th_percent_re.search(txt):
                    leaked_comments.append((uid, fname))
            sol = (r["solution"] or "").strip()
            if re.search(r"(故答案为：[^\n]+)\n+\1$", sol):
                dup_endings.append(uid)

        self.assertEqual(len(leaked_comments), 0, f"Leaked TeX % comments ({len(leaked_comments)}): {leaked_comments[:10]}")
        self.assertEqual(len(leaked_opts), 0, f"Leaked [opt] prefixes ({len(leaked_opts)}): {leaked_opts[:10]}")
        self.assertEqual(len(dup_endings), 0, f"Duplicated 故答案为 endings ({len(dup_endings)}): {dup_endings[:10]}")

    def test_taxonomy_no_zonghe_no_empty_no_orphan_subtags(self):
        zonghe = self.conn.execute("SELECT COUNT(*) FROM questions WHERE primary_category = '综合题'").fetchone()[0]
        self.assertEqual(zonghe, 0, f"Expected 0 '综合题' questions remaining, found {zonghe}")

        empty_sub = self.conn.execute(
            "SELECT COUNT(*) FROM questions WHERE subtags_json = '[]' OR json_array_length(subtags_json) = 0"
        ).fetchone()[0]
        self.assertEqual(empty_sub, 0, f"Expected 0 empty subtags_json, found {empty_sub}")

        # Verify key 2025-2026 taxonomy fixes from #12/#15
        for uid, expected_cat in [
            ("GK-2026-national_paper_1-08", "概率与统计"),
            ("GK-2026-national_paper_2-14", "立体几何与空间向量"),
            ("GK-2025-beijing-10", "平面向量与复数"),
        ]:
            actual = self.conn.execute("SELECT primary_category FROM questions WHERE uid = ?", (uid,)).fetchone()[0]
            self.assertEqual(actual, expected_cat, f"{uid}: expected {expected_cat}, got {actual}")

        # Cross-category orphan subtag check using enrichment manifest schema if available
        allowed_map = None
        if ENRICHMENT_MANIFEST_PATH.is_file():
            manifest = json.loads(ENRICHMENT_MANIFEST_PATH.read_text(encoding="utf-8"))
            for key in ("CATEGORY_ALLOWED_SUBTAGS", "category_allowed_subtags", "allowed_subtags", "schema"):
                if isinstance(manifest.get(key), dict):
                    allowed_map = {k: set(v) for k, v in manifest[key].items()}
                    break

        rows = self.conn.execute("SELECT uid, primary_category, subtags_json FROM questions").fetchall()
        orphans = []
        if allowed_map:
            for r in rows:
                cat = r["primary_category"]
                allowed = allowed_map.get(cat, set())
                for st in json.loads(r["subtags_json"] or "[]"):
                    if st not in allowed:
                        orphans.append((r["uid"], cat, st))
        else:
            # Fallback invariant: each subtag belongs exclusively to one primary_category
            subtag_owners = {}
            for r in rows:
                for st in json.loads(r["subtags_json"] or "[]"):
                    subtag_owners.setdefault(st, set()).add(r["primary_category"])
            for st, cats in subtag_owners.items():
                if len(cats) > 1:
                    orphans.append((st, sorted(cats)))

        self.assertEqual(len(orphans), 0, f"Cross-category orphan subtags ({len(orphans)}): {orphans[:10]}")

    def test_zero_empty_2018_2024_solutions_and_no_stubs(self):
        empty_recent = self.conn.execute(
            "SELECT COUNT(*) FROM questions WHERE year BETWEEN 2018 AND 2024 AND trim(solution) = ''"
        ).fetchone()[0]
        self.assertEqual(empty_recent, 0, f"Found {empty_recent} empty 2018-2024 solutions")

        stubs = self.conn.execute(
            "SELECT uid FROM questions WHERE year BETWEEN 2018 AND 2022 AND section NOT IN ('单选题','多选题','填空题') "
            "AND solution LIKE '%短答案%'"
        ).fetchall()
        self.assertEqual(len(stubs), 0, f"Found {len(stubs)} subjective 短答案 stubs: {[r['uid'] for r in stubs[:5]]}")

    def test_zero_analysis_and_catalog_drift(self):
        analysis = json.loads(ANALYSIS_JSON_PATH.read_text(encoding="utf-8"))
        catalog = json.loads(CATALOG_JSON_PATH.read_text(encoding="utf-8"))

        db_p = self.conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
        db_q = self.conn.execute("SELECT COUNT(*) FROM questions").fetchone()[0]
        db_cats = dict(self.conn.execute("SELECT primary_category, COUNT(*) FROM questions GROUP BY primary_category").fetchall())
        db_secs = dict(self.conn.execute("SELECT section, COUNT(*) FROM questions GROUP BY section").fetchall())
        db_diffs = dict(self.conn.execute("SELECT difficulty, COUNT(*) FROM questions GROUP BY difficulty").fetchall())
        db_provs = {r[0] for r in self.conn.execute("SELECT DISTINCT province FROM papers").fetchall()}

        # meta + overview
        self.assertEqual(analysis["meta"]["total_papers"], db_p)
        self.assertEqual(analysis["meta"]["total_questions"], db_q)
        self.assertEqual(analysis["overview"]["categories"], db_cats)
        self.assertEqual(analysis["overview"]["sections"], db_secs)
        self.assertEqual(analysis["overview"]["difficulties"], db_diffs)

        # year_trends (all exam years)
        yt_by_yr = {int(x["year"]): x for x in analysis["year_trends"]}
        db_years = sorted(r[0] for r in self.conn.execute("SELECT DISTINCT year FROM questions").fetchall())
        self.assertEqual(sorted(yt_by_yr.keys()), db_years)
        for yr in db_years:
            entry = yt_by_yr[yr]
            self.assertEqual(entry["total"], self.conn.execute("SELECT COUNT(*) FROM questions WHERE year = ?", (yr,)).fetchone()[0], f"year {yr} total")
            self.assertEqual(
                entry["categories"],
                dict(self.conn.execute("SELECT primary_category, COUNT(*) FROM questions WHERE year = ? GROUP BY primary_category", (yr,)).fetchall()),
                f"year {yr} categories",
            )
            self.assertEqual(
                entry["sections"],
                dict(self.conn.execute("SELECT section, COUNT(*) FROM questions WHERE year = ? GROUP BY section", (yr,)).fetchall()),
                f"year {yr} sections",
            )
            self.assertEqual(
                entry["difficulties"],
                dict(self.conn.execute("SELECT difficulty, COUNT(*) FROM questions WHERE year = ? GROUP BY difficulty", (yr,)).fetchall()),
                f"year {yr} difficulties",
            )

        # province_distribution
        pd_by_prov = {x["province"]: x for x in analysis["province_distribution"]}
        self.assertEqual(set(pd_by_prov.keys()), db_provs)
        for prov, cnt in self.conn.execute("SELECT province, COUNT(*) FROM questions GROUP BY province").fetchall():
            entry = pd_by_prov[prov]
            self.assertEqual(entry.get("total_questions", entry.get("total")), cnt, f"province {prov} total")

        # catalog.json
        cmeta = catalog["metadata"]
        self.assertEqual(cmeta["total_papers"], db_p)
        self.assertEqual(cmeta["total_questions"], db_q)
        self.assertEqual(set(cmeta["categories"]), set(db_cats.keys()))
        self.assertEqual(set(cmeta["provinces"]), db_provs)
        self.assertEqual(len(catalog["papers"]), db_p)

    def test_ground_truth_math_fixes(self):
        # 1. GK-2023-national_paper_b_science-05: authentic geometric probability stem (NOT fabricated extremum)
        q05 = self.conn.execute("SELECT body FROM questions WHERE uid = 'GK-2023-national_paper_b_science-05'").fetchone()
        self.assertIsNotNone(q05)
        self.assertNotIn("x^2 - xy + y^2", q05["body"], "Fabricated invalid stem still in DB")
        self.assertIn("倾斜角", q05["body"], "Expected authentic geometric-probability stem with 倾斜角")

        # 2. GK-2026-shanghai-13: answer B matching 2026上海.pdf
        q13 = self.conn.execute("SELECT answer, options_json FROM questions WHERE uid = 'GK-2026-shanghai-13'").fetchone()
        self.assertIsNotNone(q13)
        self.assertEqual(q13["answer"].strip(), "B")
        opts13 = json.loads(q13["options_json"])
        self.assertEqual(len(opts13), 4)
        self.assertIn("4", opts13[1])
        self.assertIn("3", opts13[1])

        # 3. GK-2025-beijing-20: proper l_1, l_2 order (NOT swapped l_2 与 l_1 分别交 x 轴于 x_1, x_2)
        q20 = self.conn.execute("SELECT body FROM questions WHERE uid = 'GK-2025-beijing-20'").fetchone()
        self.assertIsNotNone(q20)
        body20 = q20["body"]
        self.assertNotIn(r"l_2\) 与 \(l_1\) 分别交", body20, "Swapped l_2/l_1 order still in GK-2025-beijing-20")
        idx_x1 = body20.find("x_1")
        self.assertGreater(idx_x1, 0)
        clause = body20[max(0, idx_x1 - 60) : idx_x1 + 20]
        p_l1 = clause.rfind("l_1")
        p_l2 = clause.rfind("l_2")
        if p_l1 != -1 and p_l2 != -1:
            self.assertLess(p_l1, p_l2, f"Expected l_1 before l_2 near x_1, got: {clause}")

        # 4. GK-2026-beijing-10: answer B AND matches latex_source/content/2026/beijing.tex
        q10 = self.conn.execute("SELECT answer, options_json FROM questions WHERE uid = 'GK-2026-beijing-10'").fetchone()
        self.assertIsNotNone(q10)
        self.assertEqual(q10["answer"].strip(), "B")
        bj2026_tex = (LATEX_CONTENT_DIR / "2026" / "beijing.tex").read_text(encoding="utf-8")
        bj_blocks = _extract_tex_problems(_strip_tex_comments(bj2026_tex))
        self.assertGreaterEqual(len(bj_blocks), 10)
        q10_tex = bj_blocks[9]
        self.assertRegex(q10_tex, r"\\begin\{answer\}\s*B\s*\\end\{answer\}", "2026/beijing.tex Q10 answer should match B")
        self.assertIn("73", q10_tex)

        # 5. GK-2022-national_paper_b_science-11: dual-valid answer AC
        q11 = self.conn.execute("SELECT answer FROM questions WHERE uid = 'GK-2022-national_paper_b_science-11'").fetchone()
        self.assertIsNotNone(q11)
        self.assertEqual(q11["answer"].strip(), "AC")

    def test_sqlite_indexes_and_fts5_exist(self):
        indexes = {
            r["name"]: (r["tbl_name"], r["sql"] or "")
            for r in self.conn.execute("SELECT name, tbl_name, sql FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL").fetchall()
        }
        q_idx_sqls = [sql.lower() for tbl, sql in indexes.values() if tbl == "questions"]
        p_idx_sqls = [sql.lower() for tbl, sql in indexes.values() if tbl == "papers"]

        self.assertTrue(any("paper_id" in s for s in q_idx_sqls), f"Missing questions(paper_id) index; found: {indexes}")
        self.assertTrue(any("primary_category" in s or "year" in s for s in q_idx_sqls), f"Missing questions filter index; found: {indexes}")
        self.assertTrue(any("year" in s and "province" in s for s in p_idx_sqls), f"Missing papers(year, province) index; found: {indexes}")

        fts_tbl = self.conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'questions_fts'"
        ).fetchone()
        self.assertIsNotNone(fts_tbl, "Missing questions_fts FTS5 virtual table")
        hits = self.conn.execute("SELECT uid FROM questions_fts WHERE questions_fts MATCH '导数' LIMIT 5").fetchall()
        self.assertGreater(len(hits), 0, "questions_fts MATCH query returned 0 results")


if __name__ == "__main__":
    unittest.main()

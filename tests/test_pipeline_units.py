#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/test_pipeline_units.py
Unit and CLI wrapper tests for the 3-stage ETL pipeline (scripts/build_pipeline.py),
compatibility wrappers (scripts/build_question_bank.py, scripts/update_analysis_data.py),
and SQL-verified report generator (scripts/generate_analysis_report.py).
Strictly read-only against repository artifacts; all outputs go into TemporaryDirectory().
"""

import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest import mock

WORKSPACE = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = WORKSPACE / "scripts"
for _p in (str(WORKSPACE), str(SCRIPTS_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import build_pipeline as bp  # noqa: E402
import generate_analysis_report as gar  # noqa: E402

BUILD_PIPELINE_PY = SCRIPTS_DIR / "build_pipeline.py"
BUILD_QUESTION_BANK_PY = SCRIPTS_DIR / "build_question_bank.py"
UPDATE_ANALYSIS_DATA_PY = SCRIPTS_DIR / "update_analysis_data.py"
GENERATE_REPORT_PY = SCRIPTS_DIR / "generate_analysis_report.py"


def _sample_question(uid: str, paper_id: str, qnum: int, **overrides):
    q = {
        "uid": uid,
        "paper_id": paper_id,
        "year": 2024,
        "province": "全国",
        "paper_name": "2024年合成测试卷",
        "track": "新高考",
        "paper_type": "新高考全国卷",
        "section": "单选题",
        "question_type": "单选题",
        "section_tag": "必考",
        "question_number": qnum,
        "body": f"已知集合 $A=\\{{1,2\\}}$，第 {qnum} 题。",
        "options": ["$1$", "$2$", "$3$", "$4$"],
        "answer": "A",
        "solution": "由集合性质可得答案为 A。",
        "images": [],
        "has_image": 0,
        "has_solution_image": 0,
        "primary_category": "集合与常用逻辑用语",
        "subtags": ["集合的基本运算(交并补)"],
        "methods": ["直接计算与推导演绎"],
        "difficulty": "基础",
        "score": 5,
        "adaptation": {"adaptable_parameters": ["集合元素"], "variation_strategies": ["求补集"]},
    }
    q.update(overrides)
    return q


def _sample_paper(paper_id: str, total_questions: int = 2, total_score: int = 10, **overrides):
    p = {
        "paper_id": paper_id,
        "year": 2024,
        "province": "全国",
        "paper_name": "2024年合成测试卷",
        "track": "新高考",
        "paper_type": "新高考全国卷",
        "file_path": "2024/synthetic.tex",
        "total_questions": total_questions,
        "total_score": total_score,
    }
    p.update(overrides)
    return p


class TestStage1LatexParsers(unittest.TestCase):
    def test_strip_tex_comments(self):
        src = (
            "% full line comment\n"
            "  % indented pure comment\n"
            r"已知概率为 50\% % trailing comment" + "\n"
            r"第二行 \\% line break then comment" + "\n"
            r"第三行正常"
        )
        out = bp.strip_tex_comments(src)
        self.assertEqual(
            out,
            "已知概率为 50\\%\n"
            "第二行 \\\\\n"
            "第三行正常",
        )
        self.assertEqual(bp.strip_tex_comments("no comment here"), "no comment here")

    def test_parse_balanced_braces(self):
        # Nested balanced braces
        inner, end_pos = bp.parse_balanced_braces("prefix {a{b}c} suffix", 0)
        self.assertEqual(inner, "a{b}c")
        self.assertEqual("prefix {a{b}c} suffix"[end_pos:], " suffix")

        # Escaped braces inside group must not close early
        escaped = r"\cmd{x \in \{1, 2\}} rest"
        inner_esc, end_esc = bp.parse_balanced_braces(escaped, 0)
        self.assertEqual(inner_esc, r"x \in \{1, 2\}")
        self.assertEqual(escaped[end_esc:], " rest")

        # Unclosed & missing braces
        self.assertEqual(bp.parse_balanced_braces("abc {unclosed {nested}", 2), (None, 2))
        self.assertEqual(bp.parse_balanced_braces("plain text", 3), (None, 3))

    def test_convert_enumerate_depth_aware(self):
        tex = (
            "设函数：\n"
            r"\begin{enumerate}" "\n"
            r"\item 求定义域；" "\n"
            r"\item 证明：" "\n"
            r"\begin{enumerate}" "\n"
            r"\item 第一小步；" "\n"
            r"\item (2) 已有编号不重复；" "\n"
            r"\item[★] 自定义标签；" "\n"
            r"\end{enumerate}" "\n"
            r"\end{enumerate}"
        )
        out = bp.convert_enumerate_depth_aware(tex)
        self.assertIn("(1) 求定义域；", out)
        self.assertIn("(2) 证明：", out)
        self.assertIn("(i) 第一小步；", out)
        self.assertNotIn("(ii) (2)", out)
        self.assertIn("(2) 已有编号不重复；", out)
        self.assertIn("★ 自定义标签；", out)

    def test_clean_outer_tabular(self):
        tex = (
            r"\begin{tabular}{|c|c|c|}" "\n"
            r"\hline" "\n"
            r"\multicolumn{2}{|c|}{分组} & 合计 \\ \hline" "\n"
            r"\multirow{2}{*}{男} & {a \& b} & 10 \\" "\n"
            r"& \begin{tabular}{c}x\\y\end{tabular} & 20 \\ \hline" "\n"
            r"\end{tabular}"
        )
        html = bp.clean_outer_tabular(tex)
        self.assertIn("<table", html)
        self.assertIn('colspan="2"', html)
        self.assertIn("分组", html)
        self.assertIn('rowspan="2"', html)
        self.assertIn("{a \\& b}", html)
        self.assertIn("x<br/>y", html)

        # Empty tabular returns empty string
        self.assertEqual(bp.clean_outer_tabular(r"\begin{tabular}{c}\hline\end{tabular}"), "")

    def test_clean_math_segment(self):
        self.assertEqual(bp.clean_math_segment("$x + 1$"), r"\(x + 1\)")
        self.assertEqual(bp.clean_math_segment(r"\(a\u3000b\)".replace(r"\u3000", "\u3000")), r"\(a\quad b\)")
        self.assertEqual(bp.clean_math_segment(r"\(x = ____\)"), r"\(x = \underline{\hspace{2.5em}}\)")
        self.assertEqual(
            bp.clean_math_segment(r"\(x \in \R, z \in \C, n \in \N, k \in \Z\)"),
            r"\(x \in \mathbb{R}, z \in \mathbb{C}, n \in \mathbb{N}, k \in \mathbb{Z}\)",
        )
        self.assertEqual(
            bp.clean_math_segment(r"\(\frac1\e + \frac\e2 + \e^\i + \bs u + \myarc{AB} + \,^2\)"),
            r"\(\frac{1}{\mathrm{e}} + \frac{\mathrm{e}}{2} + \mathrm{e}^{\mathrm{i}} + \boldsymbol{u} + \overset{\frown}{AB} + \,{}^2\)",
        )
        # Circled numeral hoisting
        self.assertEqual(bp.clean_math_segment(r"\(①②\)"), "①②")
        self.assertEqual(bp.clean_math_segment(r"\(①\sim⑤\)"), "①～⑤")
        self.assertEqual(bp.clean_math_segment(r"\(\text{①}\, a=6\)"), r"① \(a=6\)")

    def test_unwrap_macro_arity(self):
        self.assertEqual(bp.unwrap_macro_arity(r"\makebox[2cm]{hello} {world}", "makebox", 0), "hello {world}")
        self.assertEqual(bp.unwrap_macro_arity(r"\rotatebox{90}{text} rest", "rotatebox", 1), "text rest")
        self.assertEqual(bp.unwrap_macro_arity(r"\resizebox{1cm}{!}{inner} end", "resizebox", 2), "inner end")
        # Malformed/missing 3rd arg should terminate cleanly without modifying text
        malformed = r"\resizebox{1cm}{only_two} plain"
        self.assertEqual(bp.unwrap_macro_arity(malformed, "resizebox", 2), malformed)
        unclosed = r"\resizebox{1cm}{!}{unclosed"
        self.assertEqual(bp.unwrap_macro_arity(unclosed, "resizebox", 2), unclosed)

    def test_split_math_segments(self):
        self.assertEqual(bp.split_math_segments(""), [""])
        segs = bp.split_math_segments(r"价格 \$5，设 $x>0$ 且 \[y=1\] 结束")
        self.assertEqual(segs[0], r"价格 \$5，设 ")
        self.assertEqual(segs[1], "$x>0$")
        self.assertEqual(segs[2], " 且 ")
        self.assertEqual(segs[3], r"\[y=1\]")
        self.assertEqual(segs[4], " 结束")


class TestStage2OverridesAndInvariants(unittest.TestCase):
    def test_load_json_override_valid_missing_and_invalid(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            valid_dict = tdir / "ok.json"
            valid_dict.write_text('{"a": 1}', encoding="utf-8")
            self.assertEqual(bp.load_json_override(valid_dict, dict), {"a": 1})

            missing = tdir / "missing.json"
            with self.assertRaises(OSError):
                bp.load_json_override(missing, dict)

            bad_json = tdir / "bad.json"
            bad_json.write_text("{not json", encoding="utf-8")
            with self.assertRaises(ValueError):
                bp.load_json_override(bad_json, dict)

            wrong_root = tdir / "list.json"
            wrong_root.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(ValueError):
                bp.load_json_override(wrong_root, dict)

    def test_stage2_overlay_precedence_and_subtag_invariant_repair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_dir = root / "base"
            audit_dir = root / "audit_labels"
            enrich_dir = root / "enrichment"
            base_dir.mkdir(parents=True)
            audit_dir.mkdir(parents=True)
            enrich_dir.mkdir(parents=True)

            # Layer 1: base/papers.json
            (base_dir / "papers.json").write_text(
                json.dumps({
                    "paper_overrides": {
                        "P-2024-syn": {
                            "paper_name": "2024年覆盖后试卷名",
                            "province": "浙江",
                            "track": "新高考",
                        }
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            # Layer 2: base/questions.json
            (base_dir / "questions.json").write_text(
                json.dumps({
                    "overrides": {
                        "GK-2024-syn-01": {
                            "body_replace": [["第 1 题", "第一题"]],
                            "solution_prefix": "【前置提示】",
                            "solution_suffix": " 故答案为：A。",
                            "section": "多选题",
                            "difficulty": "中档",
                        },
                        "GK-2024-syn-02": {
                            "primary_category": "数列",
                            "subtags": ["非法跨类子标签"],
                        },
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            # Layer 3: audit_labels
            (audit_dir / "judge_category.json").write_text(
                json.dumps({"GK-2024-syn-01": [1, "不等式"]}, ensure_ascii=False),
                encoding="utf-8",
            )
            # Layer 4: enrichment (overrides audit_labels & base)
            (enrich_dir / "enrichment_manifest.json").write_text(
                json.dumps({
                    "CATEGORY_ALLOWED_SUBTAGS": {
                        "集合与常用逻辑用语": ["集合的基本运算(交并补)", "集合与常用逻辑用语综合应用"],
                        "数列": ["等差数列与等比数列基本量", "数列综合应用"],
                        "函数与导数": ["单调性与极值最值", "函数与导数综合应用"],
                        "不等式": ["基本不等式求最值", "不等式综合应用"],
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (enrich_dir / "taxonomy_fixes.json").write_text(
                json.dumps({
                    "GK-2024-syn-01": {
                        "primary_category": "函数与导数",
                        "subtags": ["单调性与极值最值", "不存在的子标签"],
                        "methods": ["分类讨论"],
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (enrich_dir / "solutions_backfill.json").write_text(
                json.dumps({
                    "GK-2024-syn-02": {
                        "solution": "回填解析。\n故答案为：B\n故答案为：B",
                        "answer": "B",
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )
            (enrich_dir / "question_fixes.json").write_text(
                json.dumps({
                    "GK-2024-syn-02": {
                        "answer": "C",
                    }
                }, ensure_ascii=False),
                encoding="utf-8",
            )

            papers = [_sample_paper("P-2024-syn")]
            questions = [
                _sample_question("GK-2024-syn-01", "P-2024-syn", 1),
                _sample_question("GK-2024-syn-02", "P-2024-syn", 2),
            ]

            with (
                mock.patch.object(bp, "BASE_OVERRIDES_DIR", base_dir),
                mock.patch.object(bp, "AUDIT_LABELS_DIR", audit_dir),
                mock.patch.object(bp, "ENRICHMENT_DIR", enrich_dir),
            ):
                stats = bp.stage2_apply_overlays(papers, questions, {}, skip_enrichment=False)

            q1, q2 = questions
            # Base paper override propagated to both paper and questions
            self.assertEqual(papers[0]["province"], "浙江")
            self.assertEqual(q1["paper_name"], "2024年覆盖后试卷名")
            self.assertEqual(q2["province"], "浙江")

            # Base question override applied
            self.assertIn("第一题", q1["body"])
            self.assertTrue(q1["solution"].startswith("【前置提示】"))
            self.assertEqual(q1["question_type"], "多选题")
            self.assertEqual(q1["section_tag"], "必考")
            self.assertEqual(q1["difficulty"], "中档")

            # Enrichment taxonomy_fixes beat audit_labels ("不等式")
            self.assertEqual(q1["primary_category"], "函数与导数")
            # Invalid subtag stripped by invariant check
            self.assertEqual(q1["subtags"], ["单调性与极值最值"])
            self.assertEqual(q1["methods"], ["分类讨论"])

            # question_fixes beat solutions_backfill on answer; trailing duplicate answer line deduped
            self.assertEqual(q2["answer"], "C")
            self.assertEqual(q2["solution"].count("故答案为：B"), 1)
            # Invalid subtag on 数列 repaired to allowed subtag for 数列
            self.assertEqual(q2["primary_category"], "数列")
            self.assertTrue(len(q2["subtags"]) >= 1)
            self.assertIn(q2["subtags"][0], {"等差数列与等比数列基本量", "数列综合应用"})
            self.assertGreaterEqual(stats.get("subtag_repaired", 0), 1)

            # Verify skip_enrichment=True ignores enrichment files
            papers_skip = [_sample_paper("P-2024-syn")]
            qs_skip = [_sample_question("GK-2024-syn-01", "P-2024-syn", 1)]
            with (
                mock.patch.object(bp, "BASE_OVERRIDES_DIR", base_dir),
                mock.patch.object(bp, "AUDIT_LABELS_DIR", audit_dir),
                mock.patch.object(bp, "ENRICHMENT_DIR", enrich_dir),
            ):
                bp.stage2_apply_overlays(papers_skip, qs_skip, {}, skip_enrichment=True)
            # Falls back to audit_labels ("不等式") instead of enrichment ("函数与导数")
            self.assertEqual(qs_skip[0]["primary_category"], "不等式")


class TestPipelineCliWrappersAndReport(unittest.TestCase):
    def _build_synthetic_db(self, out_dir: Path) -> Path:
        db_path = out_dir / "question_bank" / "gaokao_math.db"
        papers = [_sample_paper("P-2024-syn", total_questions=2, total_score=10)]
        questions = [
            _sample_question("GK-2024-syn-01", "P-2024-syn", 1),
            _sample_question(
                "GK-2024-syn-02",
                "P-2024-syn",
                2,
                primary_category="函数与导数",
                subtags=["单调性与极值最值"],
                difficulty="压轴",
            ),
        ]
        bp.stage3_write_sqlite(db_path, papers, questions)
        return db_path

    def test_analytics_only_and_update_analysis_data_wrapper_parity(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_a = root / "pipe"
            out_b = root / "wrap"
            self._build_synthetic_db(out_a)
            self._build_synthetic_db(out_b)

            res_a = subprocess.run(
                [sys.executable, str(BUILD_PIPELINE_PY), "--analytics-only", "--out-dir", str(out_a)],
                cwd=str(WORKSPACE),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res_a.returncode, 0, res_a.stderr)

            res_b = subprocess.run(
                [sys.executable, str(UPDATE_ANALYSIS_DATA_PY), "--out-dir", str(out_b)],
                cwd=str(WORKSPACE),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res_b.returncode, 0, res_b.stderr)

            cat_a = json.loads((out_a / "question_bank" / "catalog.json").read_text(encoding="utf-8"))
            cat_b = json.loads((out_b / "question_bank" / "catalog.json").read_text(encoding="utf-8"))
            ana_a = json.loads((out_a / "analysis" / "gaokao_analysis_data.json").read_text(encoding="utf-8"))
            ana_b = json.loads((out_b / "analysis" / "gaokao_analysis_data.json").read_text(encoding="utf-8"))

            self.assertEqual(cat_a, cat_b)
            self.assertEqual(ana_a, ana_b)
            self.assertEqual(cat_a["metadata"]["total_papers"], 1)
            self.assertEqual(cat_a["metadata"]["total_questions"], 2)
            self.assertEqual(ana_a["meta"]["total_questions"], 2)

            # Missing DB fails cleanly with exit 1
            empty_dir = root / "missing_db"
            empty_dir.mkdir()
            res_miss_a = subprocess.run(
                [sys.executable, str(BUILD_PIPELINE_PY), "--analytics-only", "--out-dir", str(empty_dir)],
                cwd=str(WORKSPACE),
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res_miss_a.returncode, 1)
            self.assertIn("Error:", res_miss_a.stderr)

            res_miss_b = subprocess.run(
                [sys.executable, str(UPDATE_ANALYSIS_DATA_PY), "--out-dir", str(empty_dir)],
                cwd=str(WORKSPACE),
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(res_miss_b.returncode, 1)
            self.assertIn("Error:", res_miss_b.stderr)

    def test_build_question_bank_help_matches_build_pipeline_help(self):
        res_pipe = subprocess.run(
            [sys.executable, str(BUILD_PIPELINE_PY), "--help"],
            cwd=str(WORKSPACE),
            capture_output=True,
            text=True,
            timeout=15,
        )
        res_wrap = subprocess.run(
            [sys.executable, str(BUILD_QUESTION_BANK_PY), "--help"],
            cwd=str(WORKSPACE),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res_pipe.returncode, 0, res_pipe.stderr)
        self.assertEqual(res_wrap.returncode, 0, res_wrap.stderr)
        for flag in ("--out-dir", "--skip-enrichment", "--analytics-only"):
            self.assertIn(flag, res_pipe.stdout)
            self.assertIn(flag, res_wrap.stdout)

    def test_run_pipeline_skip_enrichment_on_synthetic_corpus(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            latex_dir = root / "latex_source" / "content" / "2024"
            latex_dir.mkdir(parents=True)
            (latex_dir / "syn_test.tex").write_text(
                "\\chapter*{2024年合成测试卷}\n"
                "\\section*{单选题}\n"
                "\\begin{problem}\n"
                "已知集合 $A=\\{1,2\\}$，求 $A \\cap \\{2,3\\}$。\n"
                "\\choices{$\\{1\\}$}{$\\{2\\}$}{$\\{3\\}$}{$\\varnothing$}\n"
                "\\begin{answer}B\\end{answer}\n"
                "\\begin{solution}交集为 $\\{2\\}$。\\end{solution}\n"
                "\\end{problem}\n",
                encoding="utf-8",
            )
            enrich_dir = root / "enrichment"
            enrich_dir.mkdir()
            (enrich_dir / "question_fixes.json").write_text(
                json.dumps({"GK-2024-syn_test-01": {"answer": "D"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            out_dir = root / "out"
            empty_dir = root / "empty"
            empty_dir.mkdir()

            with (
                mock.patch.object(bp, "LATEX_CONTENT_DIR", root / "latex_source" / "content"),
                mock.patch.object(bp, "IMG_DIR", empty_dir),
                mock.patch.object(bp, "IMG_REPAINT_DIR", empty_dir),
                mock.patch.object(bp, "BASE_OVERRIDES_DIR", empty_dir),
                mock.patch.object(bp, "AUDIT_LABELS_DIR", empty_dir),
                mock.patch.object(bp, "ENRICHMENT_DIR", enrich_dir),
            ):
                with redirect_stdout(io.StringIO()):
                    rc = bp.main(["--out-dir", str(out_dir), "--skip-enrichment"])

            self.assertEqual(rc, 0)
            db_path = out_dir / "question_bank" / "gaokao_math.db"
            self.assertTrue(db_path.is_file())
            self.assertTrue((out_dir / "question_bank" / "catalog.json").is_file())
            self.assertTrue((out_dir / "analysis" / "gaokao_analysis_data.json").is_file())

            with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
                self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0].lower(), "delete")
                row = conn.execute("SELECT answer FROM questions WHERE uid='GK-2024-syn_test-01'").fetchone()
                # Because --skip-enrichment was passed, enrichment override 'D' must NOT be applied
                self.assertEqual(row[0], "B")

    def test_generate_analysis_report_out_and_strict_json_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out_md = root / "report.md"

            # 1. Real DB + matching analysis JSON -> exit 0
            res_real = subprocess.run(
                [sys.executable, str(GENERATE_REPORT_PY), "--out", str(out_md), "--strict-json-check"],
                cwd=str(WORKSPACE),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res_real.returncode, 0, res_real.stderr)
            self.assertTrue(out_md.is_file())
            text = out_md.read_text(encoding="utf-8")
            self.assertIn("1952～2026年中国高考数学真题全景数据分析与命题演进白皮书", text)
            self.assertIn("16,273", text)

            # 2. Synthetic DB + drifted analysis JSON -> --strict-json-check exits 2
            syn_out = root / "syn"
            db_path = self._build_synthetic_db(syn_out)
            bp.generate_analytics_and_catalog_from_db(
                db_path,
                syn_out / "question_bank" / "catalog.json",
                syn_out / "analysis" / "gaokao_analysis_data.json",
            )
            ana_path = syn_out / "analysis" / "gaokao_analysis_data.json"
            ana_obj = json.loads(ana_path.read_text(encoding="utf-8"))
            ana_obj["meta"]["total_questions"] = 9999
            drifted_json = root / "drifted.json"
            drifted_json.write_text(json.dumps(ana_obj, ensure_ascii=False), encoding="utf-8")

            syn_report = root / "syn_report.md"
            res_drift = subprocess.run(
                [
                    sys.executable,
                    str(GENERATE_REPORT_PY),
                    "--db",
                    str(db_path),
                    "--analysis-json",
                    str(drifted_json),
                    "--out",
                    str(syn_report),
                    "--strict-json-check",
                ],
                cwd=str(WORKSPACE),
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(res_drift.returncode, 2, res_drift.stderr)
            self.assertIn("drift", res_drift.stderr.lower())


class TestM3PipelineAndBenchmarkRegression(unittest.TestCase):
    def test_pipeline_package_submodules_and_build_pipeline_reexports(self):
        import scripts.build_pipeline as build_pipe_mod
        import scripts.pipeline as pipeline_pkg
        from scripts.pipeline import latex_cleaner, overrides, sqlite_analytics

        # All scripts.pipeline.__all__ exports remain exposed on scripts.build_pipeline
        self.assertTrue(set(pipeline_pkg.__all__).issubset(set(build_pipe_mod.__all__)))
        for name in pipeline_pkg.__all__:
            self.assertTrue(hasattr(build_pipe_mod, name), f"Missing re-export on scripts.build_pipeline: {name}")

        # Direct submodule identity checks
        self.assertIs(build_pipe_mod.clean_latex, latex_cleaner.clean_latex)
        self.assertIs(pipeline_pkg.clean_latex, latex_cleaner.clean_latex)
        self.assertIs(build_pipe_mod.load_json_override, overrides.load_json_override)
        self.assertIs(pipeline_pkg.load_json_override, overrides.load_json_override)
        self.assertIs(build_pipe_mod.stage3_write_sqlite, sqlite_analytics.stage3_write_sqlite)
        self.assertIs(pipeline_pkg.stage3_write_sqlite, sqlite_analytics.stage3_write_sqlite)
        self.assertIs(
            pipeline_pkg.generate_analytics_and_catalog_from_db,
            sqlite_analytics.generate_analytics_and_catalog_from_db,
        )
        self.assertTrue(callable(build_pipe_mod.generate_analytics_and_catalog_from_db))
        self.assertTrue(callable(build_pipe_mod.run_pipeline))

    def test_benchmark_suite_json_and_git_status_untouched(self):
        bench_script = SCRIPTS_DIR / "benchmark_suite.py"
        self.assertTrue(bench_script.is_file(), "Missing scripts/benchmark_suite.py")

        git_before = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=str(WORKSPACE),
            text=True,
            timeout=15,
        )

        res = subprocess.run(
            [sys.executable, str(bench_script), "--skip-node", "--format", "json"],
            cwd=str(WORKSPACE),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(res.returncode, 0, f"benchmark_suite.py failed:\n{res.stderr}")

        payload = json.loads(res.stdout)
        self.assertIn("meta", payload)
        self.assertIn("coupling", payload)
        self.assertIn("benchmarks", payload)

        coupling = payload["coupling"]
        self.assertIn("python_modules", coupling)
        self.assertGreaterEqual(len(coupling["python_modules"]), 1)

        bench = payload["benchmarks"]
        self.assertIn("cold_start", bench)
        self.assertIn("metric", bench["cold_start"])
        self.assertIn("repository_and_composer", bench)
        self.assertIn("analytics_generation", bench)
        self.assertIn("http_api", bench)
        self.assertTrue(bench["frontend_format_math_html"].get("skipped"))

        names = [row.get("name", "") for row in bench["repository_and_composer"]]
        self.assertTrue(any(n.startswith("search_questions") for n in names), f"Missing repository search metrics: {names}")
        self.assertTrue(any(n.startswith("get_similar_question") for n in names), f"Missing repository similar metrics: {names}")
        self.assertTrue(any(n == "get_paper_detail" for n in names), f"Missing repository paper detail metric: {names}")
        self.assertTrue(any(n.startswith("compose_paper[") for n in names), f"Missing composer metrics: {names}")

        git_after = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=str(WORKSPACE),
            text=True,
            timeout=15,
        )
        self.assertEqual(git_before, git_after, "benchmark_suite.py mutated git working tree state")


if __name__ == "__main__":
    unittest.main()

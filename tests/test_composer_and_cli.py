#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/test_composer_and_cli.py
Tests for gaokao_core/composer.py (all 5 presets) and scripts/gaokao_cli.py
(read-only subprocess verification writing any outputs strictly into temp dirs).
"""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import closing
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from gaokao_core.composer import VALID_PRESETS, compose_paper
from gaokao_core.db import get_db
from gaokao_core.serializer import normalize_body_fingerprint

CLI_PATH = WORKSPACE / "scripts" / "gaokao_cli.py"
UPDATE_ANALYSIS_PATH = WORKSPACE / "scripts" / "update_analysis_data.py"


class TestComposerEngine(unittest.TestCase):
    def test_all_five_presets_registered(self):
        expected = {"new_gaokao_standard", "high_order_focus", "full_paper", "timed_objective", "topic_drill"}
        self.assertTrue(expected.issubset(VALID_PRESETS))

    def test_new_gaokao_standard_structure_and_invariants(self):
        with closing(get_db()) as conn:
            # Deterministic seeding check
            run_a = compose_paper(conn, {"preset": "new_gaokao_standard", "seed": 2026})
            run_b = compose_paper(conn, {"preset": "new_gaokao_standard", "seed": 2026})
            self.assertEqual([q["uid"] for q in run_a["questions"]], [q["uid"] for q in run_b["questions"]])

            # Multi-seed stress check
            for seed in range(10):
                comp = compose_paper(conn, {"preset": "new_gaokao_standard", "seed": 100 + seed})
                qs = comp["questions"]
                self.assertEqual(comp["total_questions"], 19)
                self.assertEqual(comp["total_score"], 150)
                self.assertEqual(sum(q["score"] for q in qs), 150)

                sections = [q["section"] for q in qs]
                self.assertEqual(sections, ["单选题"] * 8 + ["多选题"] * 3 + ["填空题"] * 3 + ["解答题"] * 5)

                scores = [q["score"] for q in qs]
                self.assertEqual(scores, [5] * 8 + [6] * 3 + [5] * 3 + [13, 15, 15, 17, 17])

                # Track default is 新高考
                for q in qs:
                    self.assertEqual(q.get("track"), "新高考", f"Expected track='新高考' for {q['uid']}, got {q.get('track')}")
                    self.assertNotIn("选修", q.get("body", ""))
                    self.assertNotIn("选考", q.get("section", ""))
                    self.assertNotIn("附加", q.get("section", ""))
                    self.assertTrue((q.get("solution") or "").strip(), f"Empty solution on {q['uid']}")
                    if q["section"] in ("单选题", "多选题", "填空题"):
                        self.assertTrue((q.get("answer") or "").strip(), f"Empty objective answer on {q['uid']}")

                # Unique UIDs and no 文/理 identical-body twins
                uids = [q["uid"] for q in qs]
                self.assertEqual(len(set(uids)), 19)
                fps = [normalize_body_fingerprint(q.get("body", "")) for q in qs]
                self.assertEqual(len(set(fps)), 19, "Duplicate body twin detected in composed paper")

                # MCQ category cap <= 2 and 5 distinct subjective categories
                mcq_cats = Counter(q["category"] for q in qs[:8])
                self.assertLessEqual(max(mcq_cats.values()), 2)
                big_cats = [q["category"] for q in qs[14:]]
                self.assertEqual(len(set(big_cats)), 5)

    def test_high_order_focus_strictly_hard(self):
        with closing(get_db()) as conn:
            comp = compose_paper(conn, {"preset": "high_order_focus", "seed": 7})
            qs = comp["questions"]
            self.assertGreaterEqual(len(qs), 5)
            self.assertEqual(comp["total_score"], sum(q["score"] for q in qs))
            self.assertIn("压轴", comp["paper_title"])
            self.assertNotEqual(comp["paper_title"], "2026年高考数学全真模拟预测试卷")
            for q in qs:
                self.assertEqual(q["difficulty"], "压轴", f"Non-压轴 question in high_order_focus: {q['uid']} ({q['difficulty']})")
            fps = [normalize_body_fingerprint(q.get("body", "")) for q in qs]
            self.assertEqual(len(set(fps)), len(qs))

    def test_full_paper_exact_title_and_determinism(self):
        with closing(get_db()) as conn:
            # Explicit paper_id must match exact DB paper_name
            db_name = conn.execute(
                "SELECT paper_name FROM papers WHERE paper_id = ?", ("P-2024-new_gaokao_paper_1",)
            ).fetchone()[0]
            comp = compose_paper(conn, {"preset": "full_paper", "paper_id": "P-2024-new_gaokao_paper_1"})
            self.assertEqual(comp["total_questions"], 19)
            self.assertEqual(comp["paper_title"], db_name)
            self.assertEqual(comp["total_score"], sum(q["score"] for q in comp["questions"]))

            # Default full_paper must be deterministic (P-2026-national_paper_1)
            d1 = compose_paper(conn, {"preset": "full_paper"})
            d2 = compose_paper(conn, {"preset": "full_paper"})
            self.assertEqual(d1["paper_title"], d2["paper_title"])
            self.assertEqual([q["uid"] for q in d1["questions"]], [q["uid"] for q in d2["questions"]])
            self.assertNotEqual(d1["paper_title"], "2026年高考数学全真模拟预测试卷")

    def test_timed_objective_73_points(self):
        with closing(get_db()) as conn:
            comp = compose_paper(conn, {"preset": "timed_objective", "seed": 99})
            qs = comp["questions"]
            self.assertEqual(comp["total_questions"], 14)
            self.assertEqual(comp["total_score"], 73)
            self.assertEqual([q["section"] for q in qs], ["单选题"] * 8 + ["多选题"] * 3 + ["填空题"] * 3)
            self.assertEqual([q["score"] for q in qs], [5] * 8 + [6] * 3 + [5] * 3)
            fps = [normalize_body_fingerprint(q.get("body", "")) for q in qs]
            self.assertEqual(len(set(fps)), 14)

    def test_topic_drill_respects_category_and_count(self):
        with closing(get_db()) as conn:
            comp = compose_paper(conn, {"preset": "topic_drill", "category": "数列", "count": 7, "seed": 11})
            qs = comp["questions"]
            self.assertEqual(comp["total_questions"], 7)
            self.assertEqual(comp["total_score"], sum(q["score"] for q in qs))
            self.assertIn("数列", comp["paper_title"])
            for q in qs:
                self.assertEqual(q["category"], "数列")


class TestGaokaoCLI(unittest.TestCase):
    def run_cli(self, *args, cwd=None):
        return subprocess.run(
            [sys.executable, str(CLI_PATH), *args],
            cwd=str(cwd or WORKSPACE),
            capture_output=True,
            text=True,
            timeout=30,
        )

    def test_cli_stats(self):
        res = self.run_cli("stats")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("试卷", res.stdout)
        self.assertIn("1952", res.stdout)

    def test_cli_papers_reports_true_total(self):
        res = self.run_cli("papers", "--limit", "3")
        self.assertEqual(res.returncode, 0, res.stderr)
        # Must NOT misleadingly say "找到 3 套试卷" when >= 775 papers match
        self.assertNotIn("找到 3 套试卷", res.stdout)
        m = re.search(r"找到\s+(\d+)\s+套试卷", res.stdout)
        self.assertIsNotNone(m, f"Missing total paper summary header in CLI output:\n{res.stdout[:300]}")
        self.assertGreaterEqual(int(m.group(1)), 775)

    def test_cli_search_read_only(self):
        res = self.run_cli("search", "--category", "函数与导数", "--limit", "5")
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("函数与导数", res.stdout)

    def test_cli_compose_to_tempdir_only(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            out_md = Path(tmpdir) / "composed_test.md"
            res = self.run_cli(
                "compose",
                "--preset",
                "new_gaokao_standard",
                "--seed",
                "42",
                "--with-answers",
                "--output",
                str(out_md),
            )
            self.assertEqual(res.returncode, 0, res.stderr)
            self.assertTrue(out_md.is_file(), "CLI compose did not write target markdown file")
            content = out_md.read_text(encoding="utf-8")
            self.assertTrue(content.startswith("# "), f"Missing Markdown H1 title:\n{content[:120]}")
            self.assertIn("考试时间：120分钟  |  题量：19题  |  满分：150分", content)
            self.assertIn("## 一、单选题（共8小题，每小题5分，共40分）", content)
            self.assertIn("## 二、多选题（共3小题，每小题6分，共18分）", content)
            self.assertIn("## 三、填空题（共3小题，每小题5分，共15分）", content)
            self.assertIn("## 四、解答题（共5小题，共77分）", content)
            self.assertNotIn("选考题", content)
            self.assertIn("### 第 1 题（5分", content)
            self.assertIn("### 第 19 题（17分", content)
            self.assertIn("> **【参考答案】**", content)
            self.assertIn("> **【详细解析】**", content)

            # Ensure CLI did not pollute workspace root with default generated_paper.md
            self.assertFalse((WORKSPACE / "generated_paper.md").exists())

    def test_cli_year_min_gt_year_max_fails_cleanly(self):
        res = self.run_cli("search", "--year-min", "2025", "--year-max", "2020")
        self.assertNotEqual(res.returncode, 0)
        self.assertNotIn("Traceback", res.stderr)
        self.assertIn("Error:", res.stderr)

    def test_cli_info_missing_uid_json_error_on_stderr(self):
        res = self.run_cli("info", "GK-DOES-NOT-EXIST-999", "--format", "json")
        self.assertEqual(res.returncode, 1)
        self.assertEqual(res.stdout.strip(), "")
        self.assertNotIn("Traceback", res.stderr)
        err_obj = json.loads(res.stderr.strip())
        self.assertIn("error", err_obj)
        self.assertTrue(err_obj["error"])

    def test_cli_broken_pipe_exits_zero_without_traceback(self):
        proc = subprocess.Popen(
            [sys.executable, str(CLI_PATH), "papers", "--limit", "50"],
            cwd=str(WORKSPACE),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert proc.stdout is not None and proc.stderr is not None
        proc.stdout.read(16)
        proc.stdout.close()
        stderr_bytes = proc.stderr.read()
        proc.stderr.close()
        rc = proc.wait(timeout=15)
        stderr_text = stderr_bytes.decode("utf-8", errors="replace")
        self.assertEqual(rc, 0, f"Expected exit code 0 on BrokenPipeError, got {rc}: {stderr_text}")
        self.assertNotIn("Traceback", stderr_text)
        self.assertNotIn("BrokenPipeError", stderr_text)

    def test_update_analysis_data_help_shows_wrapper_help(self):
        res = subprocess.run(
            [sys.executable, str(UPDATE_ANALYSIS_PATH), "--help"],
            cwd=str(WORKSPACE),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("--out-dir", res.stdout)
        self.assertNotIn("--analytics-only", res.stdout)
        self.assertNotIn("--skip-enrichment", res.stdout)

    def test_cli_paper_by_id_text_md_json_and_output(self):
        # Text format with answers
        res_txt = self.run_cli("paper", "P-2024-new_gaokao_paper_1", "--with-answers")
        self.assertEqual(res_txt.returncode, 0, res_txt.stderr)
        self.assertIn("【试卷】:", res_txt.stdout)
        self.assertIn("题量: 19 题 | 总分: 150 分", res_txt.stdout)
        self.assertIn("答案:", res_txt.stdout)
        self.assertIn("解析:", res_txt.stdout)

        # Markdown format to stdout
        res_md = self.run_cli("paper", "P-2024-new_gaokao_paper_1", "--format", "md", "--with-answers")
        self.assertEqual(res_md.returncode, 0, res_md.stderr)
        self.assertTrue(res_md.stdout.startswith("# "))
        self.assertIn("### 第 1 题", res_md.stdout)
        self.assertIn("> **【参考答案】**", res_md.stdout)

        # JSON format to stdout
        res_json = self.run_cli("paper", "P-2024-new_gaokao_paper_1", "--format", "json")
        self.assertEqual(res_json.returncode, 0, res_json.stderr)
        payload = json.loads(res_json.stdout)
        self.assertEqual(payload["paper"]["paper_id"], "P-2024-new_gaokao_paper_1")
        self.assertEqual(payload["total_questions"], 19)
        self.assertEqual(payload["total_score"], 150)
        self.assertEqual(len(payload["questions"]), 19)
        self.assertIn("difficulty_distribution", payload)

        # --output <tmpfile> for both md and json
        with tempfile.TemporaryDirectory() as tmpdir:
            out_json = Path(tmpdir) / "paper.json"
            out_md = Path(tmpdir) / "paper.md"
            r1 = self.run_cli("paper", "P-2024-new_gaokao_paper_1", "--format", "json", "--output", str(out_json))
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertTrue(out_json.is_file())
            self.assertEqual(json.loads(out_json.read_text(encoding="utf-8"))["paper"]["paper_id"], "P-2024-new_gaokao_paper_1")

            r2 = self.run_cli("paper", "P-2024-new_gaokao_paper_1", "--format", "md", "--output", str(out_md))
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertTrue(out_md.is_file())
            self.assertIn("### 第 19 题", out_md.read_text(encoding="utf-8"))

    def test_cli_paper_by_year_and_province_and_errors(self):
        res = self.run_cli("paper", "--year", "2024", "--province", "全国", "--format", "json")
        self.assertEqual(res.returncode, 0, res.stderr)
        data = json.loads(res.stdout)
        self.assertEqual(data["paper"]["year"], 2024)
        self.assertEqual(data["paper"]["province"], "全国")
        self.assertGreaterEqual(data["total_questions"], 19)

        # Missing paper_id and filters -> exit 1
        res_empty = self.run_cli("paper")
        self.assertEqual(res_empty.returncode, 1)
        self.assertNotIn("Traceback", res_empty.stderr)
        self.assertIn("Error:", res_empty.stderr)

        # Nonexistent paper_id -> exit 1
        res_404 = self.run_cli("paper", "P-DOES-NOT-EXIST-999")
        self.assertEqual(res_404.returncode, 1)
        self.assertNotIn("Traceback", res_404.stderr)
        self.assertIn("Error:", res_404.stderr)

    def test_cli_info_text_json_and_missing_uid_text(self):
        uid = "GK-2024-new_gaokao_paper_1-01"
        res_txt = self.run_cli("info", uid)
        self.assertEqual(res_txt.returncode, 0, res_txt.stderr)
        self.assertIn(f"试题编号: {uid}", res_txt.stdout)
        self.assertIn("【题干】:", res_txt.stdout)
        self.assertIn("【选项】:", res_txt.stdout)
        self.assertIn("【参考答案】:", res_txt.stdout)

        res_json = self.run_cli("info", uid, "--format", "json")
        self.assertEqual(res_json.returncode, 0, res_json.stderr)
        q = json.loads(res_json.stdout)
        self.assertEqual(q["uid"], uid)
        self.assertEqual(q["paper_id"], "P-2024-new_gaokao_paper_1")
        for key in ("body", "options", "answer", "solution", "category", "subtags", "methods"):
            self.assertIn(key, q)

        res_miss = self.run_cli("info", "GK-DOES-NOT-EXIST-999")
        self.assertEqual(res_miss.returncode, 1)
        self.assertNotIn("Traceback", res_miss.stderr)
        self.assertIn("Error:", res_miss.stderr)

    def test_cli_compose_json_presets_and_invalid_args(self):
        # JSON format for new_gaokao_standard
        res_std = self.run_cli("compose", "--preset", "new_gaokao_standard", "--seed", "42", "--format", "json")
        self.assertEqual(res_std.returncode, 0, res_std.stderr)
        std_data = json.loads(res_std.stdout)
        self.assertEqual(std_data["preset"], "new_gaokao_standard")
        self.assertEqual(std_data["total_questions"], 19)
        self.assertEqual(std_data["total_score"], 150)

        # --preset full_paper
        res_full = self.run_cli("compose", "--preset", "full_paper", "--paper-id", "P-2024-new_gaokao_paper_1", "--format", "json")
        self.assertEqual(res_full.returncode, 0, res_full.stderr)
        full_data = json.loads(res_full.stdout)
        self.assertEqual(full_data["preset"], "full_paper")
        self.assertEqual(full_data["paper_id"], "P-2024-new_gaokao_paper_1")
        self.assertEqual(full_data["total_questions"], 19)

        # --preset topic_drill
        res_drill = self.run_cli("compose", "--preset", "topic_drill", "--category", "数列", "--count", "6", "--seed", "7", "--format", "json")
        self.assertEqual(res_drill.returncode, 0, res_drill.stderr)
        drill_data = json.loads(res_drill.stdout)
        self.assertEqual(drill_data["preset"], "topic_drill")
        self.assertEqual(drill_data["total_questions"], 6)
        self.assertTrue(all(q["category"] == "数列" for q in drill_data["questions"]))

        # Invalid preset -> argparse nonzero
        res_bad_preset = self.run_cli("compose", "--preset", "invalid_preset_name")
        self.assertNotEqual(res_bad_preset.returncode, 0)
        self.assertNotIn("Traceback", res_bad_preset.stderr)

        # Out-of-range --count -> argparse nonzero
        res_bad_count = self.run_cli("compose", "--preset", "topic_drill", "--count", "99")
        self.assertNotEqual(res_bad_count.returncode, 0)
        self.assertNotIn("Traceback", res_bad_count.stderr)

        # Nonexistent paper_id in full_paper JSON mode -> exit 1 + JSON error on stderr
        res_missing_paper = self.run_cli("compose", "--preset", "full_paper", "--paper-id", "P-DOES-NOT-EXIST", "--format", "json")
        self.assertNotEqual(res_missing_paper.returncode, 0)
        self.assertNotIn("Traceback", res_missing_paper.stderr)
        err_obj = json.loads(res_missing_paper.stderr.strip())
        self.assertIn("error", err_obj)

        # Invalid difficulty -> exit 1 + JSON error on stderr
        res_bad_diff = self.run_cli("compose", "--preset", "topic_drill", "--difficulty", "不存在难度", "--format", "json")
        self.assertNotEqual(res_bad_diff.returncode, 0)
        self.assertNotIn("Traceback", res_bad_diff.stderr)
        self.assertIn("error", json.loads(res_bad_diff.stderr.strip()))

    def test_cli_papers_json_and_search_json_has_image(self):
        res_papers = self.run_cli("papers", "--year", "2024", "--province", "全国", "--format", "json")
        self.assertEqual(res_papers.returncode, 0, res_papers.stderr)
        p_data = json.loads(res_papers.stdout)
        self.assertGreaterEqual(p_data["total"], 1)
        self.assertGreaterEqual(len(p_data["papers"]), 1)
        for p in p_data["papers"]:
            self.assertEqual(p["year"], 2024)
            self.assertEqual(p["province"], "全国")
            self.assertNotIn("file_path", p)

        res_search = self.run_cli("search", "--format", "json", "--has-image", "1", "--limit", "5")
        self.assertEqual(res_search.returncode, 0, res_search.stderr)
        s_data = json.loads(res_search.stdout)
        self.assertGreater(s_data["total"], 0)
        self.assertEqual(len(s_data["questions"]), 5)
        for q in s_data["questions"]:
            self.assertEqual(q["has_image"], 1)
            self.assertTrue(isinstance(q["images"], list) and len(q["images"]) >= 1)


if __name__ == "__main__":
    unittest.main()

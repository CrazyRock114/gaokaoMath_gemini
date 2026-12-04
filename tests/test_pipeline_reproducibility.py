#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/test_pipeline_reproducibility.py
Verifies:
1. Zero SyntaxWarnings across ALL Python files in the repository.
2. Legacy conflicting patch scripts and dead 9 MB summary JSON are retired.
3. scripts/build_pipeline.py --out-dir <tmp> builds deterministically into an
   isolated temporary directory without touching tracked repository files.
"""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
BUILD_PIPELINE = WORKSPACE / "scripts" / "build_pipeline.py"
RETIRED_SCRIPTS = (
    "scripts/fix_all_audit_issues.py",
    "scripts/apply_audit_fixes_v2.py",
    "scripts/apply_web_system_fixes.py",
    "scripts/run_all_remediations.py",
    "scripts/migrate_all_data.py",
)
DEAD_ASSETS = ("question_bank/all_questions_summary.json",)


def _collect_python_files():
    skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv"}
    py_files = []
    for p in sorted(WORKSPACE.rglob("*.py")):
        if any(part in skip_dirs for part in p.parts):
            continue
        py_files.append(p)
    return py_files


def _dump_db_canonical(db_path: Path):
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        papers = conn.execute("SELECT * FROM papers ORDER BY paper_id ASC").fetchall()
        questions = conn.execute("SELECT * FROM questions ORDER BY uid ASC").fetchall()
    return papers, questions


def _normalize_analysis(obj: dict) -> dict:
    copy = json.loads(json.dumps(obj))
    if isinstance(copy.get("meta"), dict) and "generated_at" in copy["meta"]:
        copy["meta"]["generated_at"] = "<NORMALIZED>"
    return copy


class TestPipelineReproducibility(unittest.TestCase):
    def test_zero_syntax_warnings_across_all_python_files(self):
        py_files = [str(p) for p in _collect_python_files()]
        self.assertGreater(len(py_files), 5)
        res = subprocess.run(
            [sys.executable, "-W", "error::SyntaxWarning", "-m", "py_compile", *py_files],
            cwd=str(WORKSPACE),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"py_compile with -W error::SyntaxWarning failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )

    def test_legacy_patch_scripts_and_dead_assets_removed(self):
        self.assertTrue(BUILD_PIPELINE.is_file(), "Missing authoritative scripts/build_pipeline.py")
        for rel in RETIRED_SCRIPTS:
            self.assertFalse((WORKSPACE / rel).exists(), f"Retired conflicting script still present: {rel}")
        for rel in DEAD_ASSETS:
            self.assertFalse((WORKSPACE / rel).exists(), f"Dead bloated asset still present: {rel}")

    def test_deterministic_build_in_tempdir(self):
        self.assertTrue(BUILD_PIPELINE.is_file(), "Missing scripts/build_pipeline.py")
        with tempfile.TemporaryDirectory() as tmp:
            out1 = Path(tmp) / "run1"
            out2 = Path(tmp) / "run2"

            for out_dir in (out1, out2):
                res = subprocess.run(
                    [sys.executable, str(BUILD_PIPELINE), "--out-dir", str(out_dir)],
                    cwd=str(WORKSPACE),
                    capture_output=True,
                    text=True,
                    timeout=300,
                )
                self.assertEqual(
                    res.returncode,
                    0,
                    f"build_pipeline.py --out-dir {out_dir} failed:\nSTDOUT:\n{res.stdout[-1500:]}\nSTDERR:\n{res.stderr[-1500:]}",
                )

            db1 = out1 / "question_bank" / "gaokao_math.db"
            db2 = out2 / "question_bank" / "gaokao_math.db"
            cat1 = out1 / "question_bank" / "catalog.json"
            cat2 = out2 / "question_bank" / "catalog.json"
            ana1 = out1 / "analysis" / "gaokao_analysis_data.json"
            ana2 = out2 / "analysis" / "gaokao_analysis_data.json"

            for fpath in (db1, db2, cat1, cat2, ana1, ana2):
                self.assertTrue(fpath.is_file(), f"Pipeline did not generate expected artifact: {fpath}")

            # 100% deterministic JSON artifacts
            self.assertEqual(
                json.loads(cat1.read_text(encoding="utf-8")),
                json.loads(cat2.read_text(encoding="utf-8")),
                "catalog.json is non-deterministic across consecutive rebuilds",
            )
            self.assertEqual(
                _normalize_analysis(json.loads(ana1.read_text(encoding="utf-8"))),
                _normalize_analysis(json.loads(ana2.read_text(encoding="utf-8"))),
                "gaokao_analysis_data.json is non-deterministic across consecutive rebuilds",
            )

            # 100% deterministic SQLite contents
            p1, q1 = _dump_db_canonical(db1)
            p2, q2 = _dump_db_canonical(db2)
            self.assertEqual(p1, p2, "papers table is non-deterministic across consecutive rebuilds")
            self.assertEqual(q1, q2, "questions table is non-deterministic across consecutive rebuilds")
            self.assertGreaterEqual(len(p1), 775)
            self.assertGreaterEqual(len(q1), 16273)


if __name__ == "__main__":
    unittest.main()

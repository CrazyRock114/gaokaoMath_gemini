#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/verify_audit_remediations.py
Strictly read-only audit remediation verification script.

Zero file mutations, zero hardcoded machine paths:
1. Verifies CURATED_MOTHER_QUESTIONS in public/app.js (single-source; web_system/ removed)
2. Verifies key SQLite database audit fixes strictly via `?mode=ro`
3. Spins up a real ephemeral ThreadingHTTPServer on port 0 to verify 20 trials of
   POST /api/compose (new_gaokao_standard)
4. Runs tests/systematic_verifier.py strictly read-only
"""

import http.client
import json
import re
import sqlite3
import sys
import threading
from collections import Counter
from contextlib import closing
from http.server import ThreadingHTTPServer
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

PUBLIC_APP_JS = WORKSPACE / "public" / "app.js"
WEB_SYSTEM_DIR = WORKSPACE / "web_system"
DB_PATH = WORKSPACE / "question_bank" / "gaokao_math.db"


def _skip_js_string_or_comment(src: str, idx: int) -> int:
    """If src[idx:] starts a JS string literal or comment, return index just after it; else idx."""
    n = len(src)
    ch = src[idx]
    if ch in ("'", '"', "`"):
        quote = ch
        j = idx + 1
        while j < n:
            if src[j] == "\\":
                j += 2
                continue
            if src[j] == quote:
                return j + 1
            j += 1
        return n
    if ch == "/" and idx + 1 < n:
        if src[idx + 1] == "/":
            nl = src.find("\n", idx + 2)
            return nl + 1 if nl != -1 else n
        if src[idx + 1] == "*":
            end = src.find("*/", idx + 2)
            return end + 2 if end != -1 else n
    return idx


def _extract_js_array_literal(code: str, marker: str) -> str:
    """Extract a balanced `[...]` JS array literal following `marker`, respecting strings and comments."""
    idx = code.find(marker)
    assert idx != -1, f"{marker} not found in public/app.js"
    start = code.find("[", idx + len(marker))
    assert start != -1, f"Opening '[' not found after {marker}"
    depth = 0
    i = start
    n = len(code)
    while i < n:
        nxt = _skip_js_string_or_comment(code, i)
        if nxt != i:
            i = nxt
            continue
        if code[i] == "[":
            depth += 1
        elif code[i] == "]":
            depth -= 1
            if depth == 0:
                return code[start : i + 1]
        i += 1
    raise AssertionError(f"Unclosed array literal for {marker}")


def _split_top_level_js_objects(array_literal: str) -> list[str]:
    """Split top-level `{...}` object literals inside a JS array literal."""
    objs: list[str] = []
    depth = 0
    obj_start = -1
    i = 0
    n = len(array_literal)
    while i < n:
        nxt = _skip_js_string_or_comment(array_literal, i)
        if nxt != i:
            i = nxt
            continue
        ch = array_literal[i]
        if ch == "{":
            if depth == 0:
                obj_start = i
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and obj_start != -1:
                objs.append(array_literal[obj_start : i + 1])
                obj_start = -1
        i += 1
    return objs


def verify_curated_mothers():
    assert not WEB_SYSTEM_DIR.exists(), "Duplicate web_system/ directory should be removed"
    code = PUBLIC_APP_JS.read_text(encoding="utf-8")
    block = _extract_js_array_literal(code, "const CURATED_MOTHER_QUESTIONS =")
    mother_objs = _split_top_level_js_objects(block)
    assert len(mother_objs) >= 6, f"Expected >= 6 curated mother objects, got {len(mother_objs)}"

    # Reject raw unescaped single-backslash LaTeX commands inside JS string literals
    single_bs = re.findall(r"(?<!\\)\\(?!\\)[a-zA-Z\{\}]+", block)
    assert len(single_bs) == 0, f"Found single-backslash escapes in public/app.js: {single_bs[:10]}"

    assert r"-\\frac{2}{3}" in block, "Q18 answer missing"
    assert r"-\\frac{1}{12}" in block, "Q18 param variant answer missing"
    assert "3x-2y-6=0" in block and "x-2y=0" in block, "Q16 answer missing"
    assert "A(0,6)" in block and "P(6, 3)" in block and "3x-2y-12=0" in block, "Q16 param variant not self-consistent"

    # Verified curated math fixes from audit #11/#15
    assert r"3\\sqrt{6}+\\frac{9}{2}" not in block, "Q16 inverse math error (3*sqrt(6)) still present"
    assert r"3\\sqrt{3}+\\frac{9}{2}" in block, "Q16 inverse fix (3*sqrt(3)+9/2) missing"
    assert "3p_1 + p_2 = 2" not in block and "3p_1+p_2=2" not in block, "Q21 inverse math error (3p_1+p_2=2) still present"
    assert "3p_2 - p_1 = 2" in block or "3p_2-p_1=2" in block, "Q21 inverse fix (3p_2-p_1=2) missing"

    q17_objs = [
        obj
        for obj in mother_objs
        if re.search(r"""uid\s*:\s*['"]GK-2024-new_gaokao_paper_1-17['"]""", obj)
    ]
    assert len(q17_objs) == 1, f"Expected 1 Q17 curated object, found {len(q17_objs)}"
    q17_mother = q17_objs[0].split("variants:", 1)[0]
    assert r"2\\sqrt{2}" not in q17_mother, "Q17 mother extraneous root (AD = 2*sqrt(2)) still present"
    assert r"P_m > \\frac{1}{8}" in block, "Q19 subquestion (3) missing"
    assert r"\\sin C = \\sqrt{2}\\cos B" in block and "注意题干" not in block, "Q15 stem/solution not fixed"
    print("[PASS] public/app.js: CURATED_MOTHER_QUESTIONS escapes & math fixes verified (web_system/ absent).")


def verify_db_remediations():
    uri = DB_PATH.resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as conn:
        c = conn.cursor()

        less_than_4 = c.execute(
            "SELECT COUNT(*) FROM questions WHERE section='单选题' AND json_array_length(options_json) < 4"
        ).fetchone()[0]
        assert less_than_4 == 0, f"Expected 0 single-choice questions with <4 options, got {less_than_4}"

        five_opts = c.execute(
            "SELECT COUNT(*) FROM questions "
            "WHERE paper_id IN ('P-1985-guangdong_liberal', 'P-1985-guangdong_science', "
            "'P-1986-guangdong_liberal', 'P-1986-guangdong_science') "
            "AND section='单选题' AND json_array_length(options_json) = 5"
        ).fetchone()[0]
        assert five_opts == 85, f"Expected 85 5-choice questions in 1985-86 Guangdong, got {five_opts}"

        choicetex = c.execute(
            "SELECT COUNT(*) FROM questions WHERE body LIKE '%choicetexfigure%' OR options_json LIKE '%choicetexfigure%'"
        ).fetchone()[0]
        assert choicetex == 0, "choicetexfigure macro still present"

        # Verify previously broken nested-enumerate bodies use (i) sub-items and no unexpected duplicate (1)...(1)
        for nested_uid in (
            "GK-2023-national_paper_a_liberal-19",
            "GK-2010-sichuan_liberal-19",
            "GK-2010-sichuan_science-19",
        ):
            nb = c.execute("SELECT body FROM questions WHERE uid = ?", (nested_uid,)).fetchone()[0]
            assert "(i)" in nb, f"Expected nested (i) sub-item in {nested_uid}"
            assert len(re.findall(r"(?:^|\n)\s*\(1\)\s+", nb or "")) == 1, f"Duplicate (1) in {nested_uid}"

        # GK-2010-shandong_science-20 authentically has two separate top-level enumerate lists (rules 1-3 + questions 1-2)
        allowed_dual_top_level = {"GK-2010-shandong_science-20"}
        rem_nested = [
            uid
            for uid, b in c.execute("SELECT uid, body FROM questions").fetchall()
            if uid not in allowed_dual_top_level and len(re.findall(r"(?:^|\n)\s*\(1\)\s+", b or "")) >= 2
        ]
        assert len(rem_nested) == 0, f"Expected 0 unexpected nested line-start (1)...(1) in body, got {rem_nested}"

        for row in c.execute(
            "SELECT section, options_json, answer FROM questions WHERE uid IN ('GK-2025-beijing-14', 'GK-2025-beijing-15')"
        ).fetchall():
            assert row[0] == "填空题" and row[1] == "[]", f"Beijing 2025 Q14/15 not fixed: {row}"

        for uid, diff in c.execute(
            "SELECT uid, difficulty FROM questions WHERE paper_id='P-2024-new_gaokao_paper_1' AND question_number IN (11, 18, 19)"
        ).fetchall():
            assert diff == "压轴", f"Expected 压轴 for {uid}, got {diff}"

        for uid in ("GK-1995-national_science-14", "GK-2007-sichuan_science-01", "GK-2010-anhui_liberal-10"):
            opts = json.loads(c.execute("SELECT options_json FROM questions WHERE uid = ?", (uid,)).fetchone()[0])
            assert len(opts) == 4 and len(set(opts)) == 4, f"Duplicate options in {uid}: {opts}"

        # Verified dual-valid official answer 'AC' on GK-2022-national_paper_b_science-11 (#12/#15)
        ans11 = c.execute("SELECT answer FROM questions WHERE uid = 'GK-2022-national_paper_b_science-11'").fetchone()[0]
        assert ans11 == "AC", f"Expected dual-valid answer 'AC' for GK-2022-national_paper_b_science-11, got {ans11!r}"

        # Authentic GK-2023-national_paper_b_science-05 (not fabricated extremum question)
        body05 = c.execute("SELECT body FROM questions WHERE uid = 'GK-2023-national_paper_b_science-05'").fetchone()[0]
        assert "x^2 - xy + y^2" not in body05, "Fabricated GK-2023-national_paper_b_science-05 still present"

        # Verified 2026 Shanghai Q13 fix
        ans_sh13 = c.execute("SELECT answer FROM questions WHERE uid = 'GK-2026-shanghai-13'").fetchone()[0]
        assert ans_sh13 == "B", f"Expected answer 'B' for GK-2026-shanghai-13, got {ans_sh13!r}"

    print("[PASS] SQLite DB read-only audit remediations verified.")


def verify_live_compose_trials():
    import server

    class _QuietHandler(server.GaokaoMathHandler):
        def log_message(self, format, *args):
            pass

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _QuietHandler)
    host, port = httpd.server_address
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    try:
        seq_included = 0
        for trial in range(20):
            payload = json.dumps({"preset": "new_gaokao_standard", "seed": 1000 + trial}).encode("utf-8")
            conn = http.client.HTTPConnection(host, port, timeout=5)
            try:
                conn.request(
                    "POST",
                    "/api/compose",
                    body=payload,
                    headers={"Content-Type": "application/json", "Content-Length": str(len(payload))},
                )
                resp = conn.getresponse()
                raw = resp.read()
                assert resp.status == 200, f"Trial {trial}: HTTP {resp.status}"
                comp = json.loads(raw.decode("utf-8"))
            finally:
                conn.close()

            assert comp["total_questions"] == 19, f"Expected 19 questions, got {comp['total_questions']}"
            assert comp["total_score"] == 150, f"Expected 150 total_score, got {comp['total_score']}"
            secs = [q["section"] for q in comp["questions"]]
            assert secs == ["单选题"] * 8 + ["多选题"] * 3 + ["填空题"] * 3 + ["解答题"] * 5, f"Bad sections: {secs}"
            scores = [q["score"] for q in comp["questions"]]
            assert scores == [5] * 8 + [6] * 3 + [5] * 3 + [13, 15, 15, 17, 17], f"Bad scores: {scores}"
            uids = [q["uid"] for q in comp["questions"]]
            assert len(set(uids)) == 19, "Duplicate UIDs in composed paper"
            for q in comp["questions"]:
                assert "选修" not in q["body"], f"Found 选修 in composed paper: {q['uid']}"
                assert q.get("track") == "新高考", f"Non-新高考 question leaked: {q['uid']} ({q.get('track')})"
            mcq_cats = Counter(q["category"] for q in comp["questions"][:8])
            assert max(mcq_cats.values()) <= 2, f"MCQ category cap exceeded: {mcq_cats}"
            big_cats = [q["category"] for q in comp["questions"][14:]]
            assert len(set(big_cats)) == 5, f"Duplicate big-question categories: {big_cats}"
            if "数列" in big_cats:
                seq_included += 1

        print(
            f"[PASS] Live ephemeral server: 20/20 trials of POST /api/compose (new_gaokao_standard) "
            f"satisfied 19 Qs / 150 pts / 新高考 / 0 选修 (数列 in {seq_included}/20 trials)."
        )
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=3)


def main():
    verify_curated_mothers()
    verify_db_remediations()
    verify_live_compose_trials()

    from tests.systematic_verifier import SystematicVerifier

    verifier = SystematicVerifier(update_signoff=False)
    ok = verifier.run_all()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()

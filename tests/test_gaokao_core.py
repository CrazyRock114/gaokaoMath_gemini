#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/test_gaokao_core.py
Comprehensive unit tests for gaokao_core (db, repository, serializer, composer).
Strictly read-only against question_bank/gaokao_math.db; uses :memory: and
tempfile.TemporaryDirectory() for synthetic databases.
"""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

WORKSPACE = Path(__file__).resolve().parent.parent
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from gaokao_core.composer import VALID_PRESETS, compose_paper
from gaokao_core.db import _SCHEMA_CACHE, get_db, get_schema_info
from gaokao_core.repository import (
    BadRequestError,
    NotFoundError,
    build_keyword_filter,
    build_question_type_filter,
    build_section_filter,
    escape_like,
    find_paper_id,
    get_catalog_metadata_from_db,
    get_db_stats,
    get_health,
    get_paper_detail,
    get_question_by_uid,
    get_similar_question,
    list_papers,
    parse_bool_filter,
    search_questions,
)
from gaokao_core.serializer import (
    _expand_private_latex_macros,
    clean_text_for_markdown,
    format_blockquote,
    infer_question_type,
    infer_section_tag,
    is_complete_question,
    is_obsolete_question,
    normalize_body_fingerprint,
    question_select_sql,
    render_paper_markdown,
    safe_json_loads,
    serialize_paper,
    serialize_question,
    summarize_serialized_questions,
)

LEGACY_DDL = """
CREATE TABLE papers (
    paper_id TEXT PRIMARY KEY,
    year INTEGER NOT NULL,
    province TEXT NOT NULL,
    paper_name TEXT NOT NULL,
    track TEXT NOT NULL,
    paper_type TEXT NOT NULL,
    file_path TEXT NOT NULL,
    total_questions INTEGER NOT NULL,
    total_score INTEGER NOT NULL
);
CREATE TABLE questions (
    uid TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL,
    year INTEGER NOT NULL,
    province TEXT NOT NULL,
    paper_name TEXT NOT NULL,
    track TEXT NOT NULL,
    paper_type TEXT NOT NULL,
    section TEXT NOT NULL,
    question_number INTEGER NOT NULL,
    body TEXT NOT NULL,
    options_json TEXT NOT NULL,
    answer TEXT NOT NULL,
    solution TEXT NOT NULL,
    images_json TEXT NOT NULL,
    has_image INTEGER NOT NULL,
    primary_category TEXT NOT NULL,
    subtags_json TEXT NOT NULL,
    methods_json TEXT NOT NULL,
    difficulty TEXT NOT NULL,
    score INTEGER NOT NULL,
    adaptation_json TEXT NOT NULL,
    FOREIGN KEY (paper_id) REFERENCES papers (paper_id)
);
"""

MODERN_DDL = """
CREATE TABLE papers (
    paper_id TEXT PRIMARY KEY,
    year INTEGER NOT NULL,
    province TEXT NOT NULL,
    paper_name TEXT NOT NULL,
    track TEXT NOT NULL,
    paper_type TEXT NOT NULL,
    file_path TEXT NOT NULL,
    total_questions INTEGER NOT NULL,
    total_score INTEGER NOT NULL
);
CREATE TABLE questions (
    uid TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL,
    year INTEGER NOT NULL,
    province TEXT NOT NULL,
    paper_name TEXT NOT NULL,
    track TEXT NOT NULL,
    paper_type TEXT NOT NULL,
    section TEXT NOT NULL,
    question_number INTEGER NOT NULL,
    body TEXT NOT NULL,
    options_json TEXT NOT NULL,
    answer TEXT NOT NULL,
    solution TEXT NOT NULL,
    images_json TEXT NOT NULL,
    has_image INTEGER NOT NULL,
    primary_category TEXT NOT NULL,
    subtags_json TEXT NOT NULL,
    methods_json TEXT NOT NULL,
    difficulty TEXT NOT NULL,
    score INTEGER NOT NULL,
    adaptation_json TEXT NOT NULL,
    question_type TEXT NOT NULL DEFAULT '',
    section_tag TEXT NOT NULL DEFAULT '',
    has_solution_image INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY (paper_id) REFERENCES papers (paper_id)
);
"""


def _insert_paper(conn: sqlite3.Connection, paper_id: str, year: int, province: str, paper_name: str,
                  track: str = "新高考", paper_type: str = "全国卷", file_path: str = "x.tex",
                  total_questions: int = 1, total_score: int = 5) -> None:
    conn.execute(
        "INSERT INTO papers (paper_id, year, province, paper_name, track, paper_type, file_path, total_questions, total_score) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (paper_id, year, province, paper_name, track, paper_type, file_path, total_questions, total_score),
    )


def _insert_legacy_question(
    conn: sqlite3.Connection,
    uid: str,
    paper_id: str,
    *,
    year: int = 2024,
    province: str = "全国",
    paper_name: str = "测试卷",
    track: str = "新高考",
    paper_type: str = "全国卷",
    section: str = "单选题",
    question_number: int = 1,
    body: str = "测试题干",
    options_json: str = '["A1","B1","C1","D1"]',
    answer: str = "A",
    solution: str = "详细解析过程",
    images_json: str = "[]",
    has_image: int = 0,
    primary_category: str = "函数与导数",
    subtags_json: str = '["导数"]',
    methods_json: str = '["分类讨论"]',
    difficulty: str = "基础",
    score: int = 5,
    adaptation_json: str = "{}",
) -> None:
    conn.execute(
        "INSERT INTO questions (uid, paper_id, year, province, paper_name, track, paper_type, section, "
        "question_number, body, options_json, answer, solution, images_json, has_image, primary_category, "
        "subtags_json, methods_json, difficulty, score, adaptation_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            uid, paper_id, year, province, paper_name, track, paper_type, section,
            question_number, body, options_json, answer, solution, images_json, has_image,
            primary_category, subtags_json, methods_json, difficulty, score, adaptation_json,
        ),
    )


class TestDbModule(unittest.TestCase):
    def test_missing_db_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            get_db(Path("/nonexistent/gaokao_missing_999.db"))

    def test_get_db_is_strictly_read_only(self):
        with closing(get_db()) as conn:
            row = conn.execute("SELECT COUNT(*) FROM papers").fetchone()
            self.assertGreater(row[0], 0)
            with self.assertRaises(sqlite3.OperationalError):
                conn.execute("CREATE TABLE should_fail (id INT)")

    def test_get_schema_info_caching_and_invalidation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = Path(tmpdir) / "cache_test.db"
            with closing(sqlite3.connect(str(db_file))) as raw:
                raw.executescript(LEGACY_DDL)
                raw.commit()

            with closing(get_db(db_file)) as ro_conn:
                s1 = get_schema_info(ro_conn)
                s2 = get_schema_info(ro_conn)
                self.assertIs(s1, s2, "Expected cached schema dict on repeated call")
                self.assertFalse(s1["has_fts"])
                self.assertFalse(s1["has_question_type"])
                self.assertFalse(s1["has_section_tag"])
                self.assertNotIn("has_solution_image", s1["question_columns"])

            # Mutate schema (changes size & mtime) and verify cache invalidates
            with closing(sqlite3.connect(str(db_file))) as raw:
                raw.execute("ALTER TABLE questions ADD COLUMN question_type TEXT NOT NULL DEFAULT ''")
                raw.commit()
            st = db_file.stat()
            os.utime(db_file, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))

            with closing(get_db(db_file)) as ro_conn2:
                s3 = get_schema_info(ro_conn2)
                self.assertIsNot(s1, s3)
                self.assertTrue(s3["has_question_type"])
                self.assertFalse(s3["has_section_tag"])

    def test_memory_db_never_cached_and_isolated(self):
        cache_before = len(_SCHEMA_CACHE)
        with closing(sqlite3.connect(":memory:")) as mem_legacy:
            mem_legacy.executescript(LEGACY_DDL)
            s_legacy = get_schema_info(mem_legacy)
            self.assertFalse(s_legacy["has_fts"])
            self.assertFalse(s_legacy["has_question_type"])
            self.assertFalse(s_legacy["has_section_tag"])

        with closing(sqlite3.connect(":memory:")) as mem_modern:
            mem_modern.executescript(MODERN_DDL)
            s_modern = get_schema_info(mem_modern)
            self.assertFalse(s_modern["has_fts"])
            self.assertTrue(s_modern["has_question_type"])
            self.assertTrue(s_modern["has_section_tag"])
            self.assertIn("has_solution_image", s_modern["question_columns"])

        self.assertEqual(len(_SCHEMA_CACHE), cache_before, ":memory: DB must not populate _SCHEMA_CACHE")

    def test_fts_tokenizer_detection_trigram_unicode61_default_none(self):
        with closing(sqlite3.connect(":memory:")) as conn_none:
            conn_none.executescript(MODERN_DDL)
            s_none = get_schema_info(conn_none)
            self.assertFalse(s_none["has_fts"])
            self.assertEqual(s_none["fts_tokenizer"], "none")

        with closing(sqlite3.connect(":memory:")) as conn_uni:
            conn_uni.executescript(MODERN_DDL)
            conn_uni.execute(
                "CREATE VIRTUAL TABLE questions_fts USING fts5(uid UNINDEXED, body, tokenize='unicode61')"
            )
            s_uni = get_schema_info(conn_uni)
            self.assertTrue(s_uni["has_fts"])
            self.assertEqual(s_uni["fts_tokenizer"], "unicode61")

        with closing(sqlite3.connect(":memory:")) as conn_def:
            conn_def.executescript(MODERN_DDL)
            conn_def.execute(
                "CREATE VIRTUAL TABLE questions_fts USING fts5(uid UNINDEXED, body)"
            )
            s_def = get_schema_info(conn_def)
            self.assertTrue(s_def["has_fts"])
            self.assertEqual(s_def["fts_tokenizer"], "default")

        with closing(sqlite3.connect(":memory:")) as conn_tri:
            conn_tri.executescript(MODERN_DDL)
            conn_tri.execute(
                "CREATE VIRTUAL TABLE questions_fts USING fts5(uid UNINDEXED, body, tokenize='trigram')"
            )
            s_tri = get_schema_info(conn_tri)
            self.assertTrue(s_tri["has_fts"])
            self.assertEqual(s_tri["fts_tokenizer"], "trigram")

    def test_legacy_db_missing_optional_columns_queries_cleanly(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(LEGACY_DDL)
            _insert_paper(conn, "P-LEG-1", 2019, "全国", "2019测试卷")
            _insert_legacy_question(conn, "U-LEG-1", "P-LEG-1", year=2019, section="附加题：选择题")
            schema = get_schema_info(conn)
            self.assertFalse(schema["has_question_type"])
            self.assertFalse(schema["has_section_tag"])
            self.assertNotIn("question_type", question_select_sql(schema))
            detail = get_paper_detail(conn, "P-LEG-1", schema_info=schema)
            self.assertEqual(detail["total_questions"], 1)
            self.assertEqual(detail["questions"][0]["question_type"], "单选题")
            self.assertEqual(detail["questions"][0]["section_tag"], "附加")


class TestRepositoryModule(unittest.TestCase):
    def test_escape_like(self):
        self.assertEqual(escape_like("100%_a\\b"), "100\\%\\_a\\\\b")
        self.assertEqual(escape_like("导数"), "导数")

    def test_parse_bool_filter(self):
        for truthy in ("1", "true", "TRUE", "yes", " Yes "):
            self.assertIs(parse_bool_filter(truthy), True)
        for falsy in ("0", "false", "FALSE", "no", " No "):
            self.assertIs(parse_bool_filter(falsy), False)
        for none_val in (None, "", "  ", "全部", "all", "ALL"):
            self.assertIsNone(parse_bool_filter(none_val))
        for bad in ("maybe", "2", 2, 1.0):
            with self.assertRaises(BadRequestError):
                parse_bool_filter(bad)

    def test_build_section_filter_variants(self):
        for label in ("选考", "选考题", "选做", "选做题", "选作", "选作题"):
            sql, params = build_section_filter(label)
            self.assertIn("选考%", sql)
            self.assertIn("选做%", sql)
            self.assertIn("选作%", sql)
            self.assertEqual(params, [])

        for label in ("附加", "附加题"):
            sql, params = build_section_filter(label)
            self.assertIn("附加%", sql)
            self.assertEqual(params, [])

        for label in ("其他", "其他题"):
            sql, params = build_section_filter(label)
            self.assertIn("综合题", sql)
            self.assertEqual(params, [])

        sql_colon, params_colon = build_section_filter("附加题：选择题")
        self.assertEqual(sql_colon, "section = ?")
        self.assertEqual(params_colon, ["附加题：选择题"])

        sql_like, params_like = build_section_filter("50%_特殊")
        self.assertIn("LIKE ? ESCAPE '\\'", sql_like)
        self.assertEqual(params_like, ["%50\\%\\_特殊%"])

    def test_build_question_type_filter_fallback_and_column_mode(self):
        col_schema = {"has_question_type": True}
        sql, params = build_question_type_filter("多选题", col_schema)
        self.assertEqual(sql, "question_type = ?")
        self.assertEqual(params, ["多选题"])

        legacy_schema = {"has_question_type": False}
        s_mcq, p_mcq = build_question_type_filter("单选题", legacy_schema)
        self.assertIn("附加题：选择题", s_mcq)
        self.assertEqual(p_mcq, [])

        s_multi, _ = build_question_type_filter("多选题", legacy_schema)
        self.assertEqual(s_multi, "section = '多选题'")

        s_fill, _ = build_question_type_filter("填空题", legacy_schema)
        self.assertIn("%填空%", s_fill)

        s_subj, _ = build_question_type_filter("解答题", legacy_schema)
        self.assertIn("NOT IN", s_subj)
        self.assertIn("NOT LIKE", s_subj)

        s_other, p_other = build_question_type_filter("附加", legacy_schema)
        self.assertIn("附加%", s_other)
        self.assertEqual(p_other, [])

    def test_build_keyword_filter_trigram_vs_like(self):
        tri_schema = {"has_fts": True, "fts_tokenizer": "trigram"}
        sql_tri, params_tri = build_keyword_filter("函数导数", tri_schema)
        self.assertIn("questions_fts MATCH ?", sql_tri)
        self.assertEqual(params_tri, ['"函数导数"'])

        # < 3 char term falls back to LIKE even on trigram
        sql_short, params_short = build_keyword_filter("导数", tri_schema)
        self.assertIn("LIKE ?", sql_short)
        self.assertEqual(len(params_short), 5)

        uni_schema = {"has_fts": True, "fts_tokenizer": "unicode61"}
        sql_uni, _ = build_keyword_filter("函数导数", uni_schema)
        self.assertIn("LIKE ?", sql_uni)

        # End-to-end trigram FTS5 search on synthetic DB
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(MODERN_DDL)
            _insert_paper(conn, "P-TRI", 2024, "全国", "测试卷")
            _insert_legacy_question(conn, "U-TRI-1", "P-TRI", body="已知函数的单调递增区间")
            conn.execute(
                "CREATE VIRTUAL TABLE questions_fts USING fts5("
                "uid UNINDEXED, paper_name, body, answer, solution, subtags_json, "
                "content='questions', content_rowid='rowid', tokenize='trigram')"
            )
            conn.execute("INSERT INTO questions_fts(questions_fts) VALUES('rebuild')")
            res = search_questions(conn, keyword="单调递增")
            self.assertEqual(res["total"], 1)
            self.assertEqual(res["questions"][0]["uid"], "U-TRI-1")

    def test_find_paper_id_tie_breaking(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(MODERN_DDL)
            _insert_paper(conn, "P-2023-beijing", 2023, "北京", "2023年北京高考数学")
            _insert_paper(conn, "P-2023-national_paper_2", 2023, "全国", "2023年全国乙卷")
            _insert_paper(conn, "P-2023-new_gaokao_paper_1", 2023, "全国", "2023年新高考I卷")
            _insert_paper(conn, "P-2023-national_paper_1", 2023, "全国", "2023年全国甲卷")
            _insert_paper(conn, "P-2025-zhejiang", 2025, "浙江", "2025年浙江高考数学")
            _insert_paper(conn, "P-2025-anhui", 2025, "安徽", "2025年安徽高考数学")

            # Explicit ID
            self.assertEqual(find_paper_id(conn, paper_id="P-2023-beijing"), "P-2023-beijing")
            self.assertIsNone(find_paper_id(conn, paper_id="P-MISSING"))

            # Year-only priority: national_paper_1 > new_gaokao_paper_1 > province=全国 > others
            self.assertEqual(find_paper_id(conn, year=2023), "P-2023-national_paper_1")
            conn.execute("DELETE FROM papers WHERE paper_id = 'P-2023-national_paper_1'")
            self.assertEqual(find_paper_id(conn, year=2023), "P-2023-new_gaokao_paper_1")
            conn.execute("DELETE FROM papers WHERE paper_id = 'P-2023-new_gaokao_paper_1'")
            self.assertEqual(find_paper_id(conn, year=2023), "P-2023-national_paper_2")

            # Exact paper_name beats shorter LIKE
            self.assertEqual(find_paper_id(conn, paper_name="2023年全国乙卷"), "P-2023-national_paper_2")
            self.assertEqual(find_paper_id(conn, paper_name="高考数学"), "P-2025-anhui")

            # Fallback without P-2026-national_paper_1 picks newest year then paper_id ASC
            self.assertEqual(find_paper_id(conn), "P-2025-anhui")

            # Adding P-2026-national_paper_1 wins default fallback
            _insert_paper(conn, "P-2026-national_paper_1", 2026, "全国", "2026年全国I卷")
            self.assertEqual(find_paper_id(conn), "P-2026-national_paper_1")

    def test_get_similar_question_relaxation_tiers_seed_and_not_found(self):
        def make_conn():
            conn = sqlite3.connect(":memory:")
            conn.row_factory = sqlite3.Row
            conn.executescript(LEGACY_DDL)
            _insert_paper(conn, "P1", 2024, "全国", "测试卷")
            return conn

        # Missing uid -> BadRequestError / NotFoundError
        with closing(make_conn()) as conn:
            with self.assertRaises(BadRequestError):
                get_similar_question(conn, "   ")
            with self.assertRaises(NotFoundError):
                get_similar_question(conn, "MISSING-UID")

        # Tier progression: tier 1 (cat, sec, diff) -> tier 2 (cat, sec) -> tier 3 (cat, qtype)
        # -> tier 4 (cat) -> tier 5 (sec, diff) -> tier 6 (qtype) -> NotFoundError
        with closing(make_conn()) as conn:
            _insert_legacy_question(conn, "SRC", "P1", year=2024, section="单选题", primary_category="数列", difficulty="中档", body="源题干")
            # Duplicate fingerprint candidate must never be picked
            _insert_legacy_question(conn, "DUP-FP", "P1", year=2024, section="单选题", primary_category="数列", difficulty="中档", body="源题干。")
            # Tier 6 (qtype only: 选择题 -> 单选题, diff cat & diff)
            _insert_legacy_question(conn, "T6", "P1", year=2024, section="选择题", primary_category="不等式", difficulty="基础", body="T6题干")
            # Tier 5 (sec, diff: same 单选题, 中档, diff cat)
            _insert_legacy_question(conn, "T5", "P1", year=2024, section="单选题", primary_category="不等式", difficulty="中档", body="T5题干")
            # Tier 4 (cat only: 解答题, 数列, 基础)
            _insert_legacy_question(conn, "T4", "P1", year=2024, section="解答题", primary_category="数列", difficulty="基础", body="T4题干")
            # Tier 3 (cat, qtype: 选择题, 数列, 基础)
            _insert_legacy_question(conn, "T3", "P1", year=2024, section="选择题", primary_category="数列", difficulty="基础", body="T3题干")
            # Tier 2 (cat, sec: 单选题, 数列, 基础)
            _insert_legacy_question(conn, "T2", "P1", year=2024, section="单选题", primary_category="数列", difficulty="基础", body="T2题干")
            # Tier 1 (cat, sec, diff: 单选题, 数列, 中档)
            _insert_legacy_question(conn, "T1", "P1", year=2024, section="单选题", primary_category="数列", difficulty="中档", body="T1题干")

            self.assertEqual(get_similar_question(conn, "SRC", seed=1)["question"]["uid"], "T1")
            self.assertEqual(get_similar_question(conn, "SRC", exclude=["T1"], seed=1)["question"]["uid"], "T2")
            self.assertEqual(get_similar_question(conn, "SRC", exclude=["T1", "T2"], seed=1)["question"]["uid"], "T3")
            self.assertEqual(get_similar_question(conn, "SRC", exclude=["T1", "T2", "T3"], seed=1)["question"]["uid"], "T4")
            self.assertEqual(get_similar_question(conn, "SRC", exclude=["T1", "T2", "T3", "T4"], seed=1)["question"]["uid"], "T5")
            self.assertEqual(get_similar_question(conn, "SRC", exclude=["T1", "T2", "T3", "T4", "T5"], seed=1)["question"]["uid"], "T6")
            with self.assertRaises(NotFoundError):
                get_similar_question(conn, "SRC", exclude=["T1", "T2", "T3", "T4", "T5", "T6"], seed=1)

        # Quality & recent preference + seed determinism
        with closing(make_conn()) as conn:
            _insert_legacy_question(conn, "SRC", "P1", year=2024, section="单选题", primary_category="数列", difficulty="中档", body="源题")
            _insert_legacy_question(conn, "OLD-STUB", "P1", year=2010, section="单选题", primary_category="数列", difficulty="中档", body="旧题短答案", solution="短答案")
            _insert_legacy_question(conn, "OLD-GOOD", "P1", year=2010, section="单选题", primary_category="数列", difficulty="中档", body="旧好题", solution="完整解析")
            _insert_legacy_question(conn, "NEW-GOOD-1", "P1", year=2023, section="单选题", primary_category="数列", difficulty="中档", body="新好题1", solution="完整解析1")
            _insert_legacy_question(conn, "NEW-GOOD-2", "P1", year=2022, section="单选题", primary_category="数列", difficulty="中档", body="新好题2", solution="完整解析2")

            picks_s7 = [get_similar_question(conn, "SRC", seed=7)["question"]["uid"] for _ in range(5)]
            self.assertEqual(len(set(picks_s7)), 1)
            self.assertIn(picks_s7[0], {"NEW-GOOD-1", "NEW-GOOD-2"})

    def test_get_db_stats_and_health(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(MODERN_DDL)
            # Empty DB edge case
            empty_stats = get_db_stats(conn)
            self.assertEqual(empty_stats["total_papers"], 0)
            self.assertEqual(empty_stats["total_questions"], 0)
            self.assertEqual(empty_stats["year_span"], 0)

            _insert_paper(conn, "P1", 2020, "全国", "卷1")
            _insert_paper(conn, "P2", 2024, "北京", "卷2")
            _insert_legacy_question(conn, "U1", "P1", year=2020, primary_category="数列", difficulty="基础")
            _insert_legacy_question(conn, "U2", "P2", year=2024, primary_category="函数与导数", difficulty="压轴")
            _insert_legacy_question(conn, "U3", "P2", year=2024, primary_category="函数与导数", difficulty="中档")

            health = get_health(conn)
            self.assertEqual(health, {"status": "ok", "papers": 2, "questions": 3})

            stats = get_db_stats(conn)
            self.assertEqual(stats["total_papers"], 2)
            self.assertEqual(stats["total_questions"], 3)
            self.assertEqual(stats["min_year"], 2020)
            self.assertEqual(stats["max_year"], 2024)
            self.assertEqual(stats["year_span"], 5)
            self.assertEqual(stats["active_years"], 2)
            self.assertEqual(stats["categories"][0], {"category": "函数与导数", "count": 2})
            self.assertEqual(stats["difficulties"], {"基础": 1, "中档": 1, "压轴": 1})

    def test_list_papers_pagination_vs_unpaginated(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(MODERN_DDL)
            for idx in range(5):
                _insert_paper(conn, f"P-{idx}", 2020 + idx, "全国", f"测试100%_卷{idx}", file_path=f"/secret/{idx}.tex")

            unpaginated = list_papers(conn)
            self.assertEqual(unpaginated["total"], 5)
            self.assertEqual(len(unpaginated["papers"]), 5)
            self.assertNotIn("limit", unpaginated)
            self.assertNotIn("offset", unpaginated)
            for p in unpaginated["papers"]:
                self.assertNotIn("file_path", p)

            paginated = list_papers(conn, limit=2, offset=1)
            self.assertEqual(paginated["total"], 5)
            self.assertEqual(len(paginated["papers"]), 2)
            self.assertEqual(paginated["limit"], 2)
            self.assertEqual(paginated["offset"], 1)

            offset_only = list_papers(conn, offset=3)
            self.assertEqual(offset_only["total"], 5)
            self.assertEqual(len(offset_only["papers"]), 2)
            self.assertEqual(offset_only["offset"], 3)
            self.assertNotIn("limit", offset_only)

            # Clamping and escaped LIKE keyword
            clamped = list_papers(conn, limit=500, offset=-10, year=0, province="全部", keyword="100%_卷")
            self.assertEqual(clamped["limit"], 100)
            self.assertEqual(clamped["offset"], 0)
            self.assertEqual(clamped["total"], 5)

    def test_get_question_by_uid_and_catalog_metadata(self):
        with closing(get_db()) as conn:
            with self.assertRaises(BadRequestError):
                get_question_by_uid(conn, "")
            with self.assertRaises(NotFoundError):
                get_question_by_uid(conn, "NONEXISTENT-UID-999")
            q = get_question_by_uid(conn, "GK-2024-new_gaokao_paper_1-01")
            self.assertEqual(q["uid"], "GK-2024-new_gaokao_paper_1-01")
            meta = get_catalog_metadata_from_db(conn)
            self.assertGreaterEqual(meta["total_papers"], 775)
            self.assertEqual(meta["provinces"][0], "全国")
            self.assertIn("question_types", meta)


class TestSerializerModule(unittest.TestCase):
    def test_safe_json_loads(self):
        default_list = []
        res_none = safe_json_loads(None, default_list)
        self.assertEqual(res_none, [])
        self.assertIsNot(res_none, default_list)

        self.assertEqual(safe_json_loads('["A", "B"]', []), ["A", "B"])
        self.assertEqual(safe_json_loads("{bad", {"k": 1}), {"k": 1})
        self.assertEqual(safe_json_loads('{"a": 1}', []), [])
        self.assertEqual(safe_json_loads("[1, 2]", {}), {})
        self.assertEqual(safe_json_loads(["x"], []), ["x"])

    def test_is_obsolete_and_is_complete_question(self):
        self.assertTrue(is_obsolete_question({"section": "选考题", "body": "普通内容"}))
        self.assertTrue(is_obsolete_question({"section": "选做题", "body": "普通内容"}))
        self.assertTrue(is_obsolete_question({"section": "选作题", "body": "普通内容"}))
        self.assertTrue(is_obsolete_question({"section": "附加题", "body": "普通内容"}))
        self.assertTrue(is_obsolete_question({"section": "解答题", "body": "选修4-4参数方程"}))
        self.assertTrue(is_obsolete_question({"section": "解答题", "body": "坐标系与参数方程"}))
        self.assertTrue(is_obsolete_question({"section": "解答题", "body": "不等式选讲证明"}))
        self.assertFalse(is_obsolete_question({"section": "解答题", "body": "求导数单调区间"}))

        self.assertFalse(is_complete_question({"section": "解答题", "solution": "", "answer": ""}))
        self.assertFalse(is_complete_question({"section": "解答题", "solution": "短答案：1", "answer": "1"}, require_non_stub=True))
        self.assertTrue(is_complete_question({"section": "解答题", "solution": "短答案：1", "answer": "1"}, require_non_stub=False))
        self.assertFalse(is_complete_question({"section": "单选题", "solution": "详细解析", "answer": ""}))
        self.assertFalse(is_complete_question({"section": "附加题：选择题", "solution": "详细解析", "answer": ""}))
        self.assertTrue(is_complete_question({"section": "单选题", "solution": "详细解析", "answer": "A"}))
        self.assertTrue(is_complete_question({"section": "解答题", "solution": "详细解析", "answer": ""}))

    def test_normalize_body_fingerprint(self):
        self.assertEqual(normalize_body_fingerprint(""), "")
        self.assertEqual(normalize_body_fingerprint(None), "")
        fp1 = normalize_body_fingerprint(r"<p>已知 $x \, + \; 1 = 2$ ，求 $x$ 。</p>")
        fp2 = normalize_body_fingerprint("已知 $x+1=2$, 求 $x$!")
        self.assertEqual(fp1, fp2)
        self.assertEqual(len(fp1), 64)

    def test_expand_private_latex_macros_and_nested_myarc(self):
        self.assertEqual(
            _expand_private_latex_macros(r"\myarc{AB} + \myarc{\frac{AB}{2}}"),
            r"\overset{\frown}{AB} + \overset{\frown}{\frac{AB}{2}}",
        )
        self.assertEqual(
            _expand_private_latex_macros(r"\myarc{A\myarc{BC}}"),
            r"\overset{\frown}{A\overset{\frown}{BC}}",
        )
        # Escaped backslash before myarc must remain literal
        self.assertEqual(_expand_private_latex_macros(r"\\myarc{AB}"), r"\\myarc{AB}")
        self.assertEqual(
            _expand_private_latex_macros(r"\bs{a}\in\R,\C,\N,\Z,\e^{\i\theta}"),
            r"\boldsymbol{a}\in\mathbb{R},\mathbb{C},\mathbb{N},\mathbb{Z},\mathrm{e}^{\mathrm{i}\theta}",
        )
        # Preserve longer commands and even-backslash linebreaks
        self.assertEqual(
            _expand_private_latex_macros(r"x \in \Right \\R \varepsilon"),
            r"x \in \Right \\R \varepsilon",
        )

    def test_clean_text_for_markdown(self):
        raw = '<p>已知 $a<b$ 且 $z\\in\\C$，如图所示：<br/><img src="/img/2024/fig1.png"></p>'
        cleaned = clean_text_for_markdown(raw)
        self.assertIn(r"$a<b$", cleaned)
        self.assertIn(r"$z\in\mathbb{C}$", cleaned)
        self.assertIn("![配图](latex_source/img/2024/fig1.png)", cleaned)
        self.assertNotIn("<p>", cleaned)
        self.assertNotIn("<br", cleaned)

        # Custom image_prefix="" preserves original path
        cleaned_raw_img = clean_text_for_markdown('<img src="/img_repaint/a.png">', image_prefix="")
        self.assertIn("![配图](/img_repaint/a.png)", cleaned_raw_img)

    def test_format_blockquote(self):
        self.assertEqual(format_blockquote(""), "")
        bq = format_blockquote("第一步：设 $x\\in\\R$\n\n第二步：得证", label="【详细解析】")
        lines = bq.split("\n")
        self.assertEqual(lines[0], r"> **【详细解析】** 第一步：设 $x\in\mathbb{R}$")
        self.assertEqual(lines[1], ">")
        self.assertEqual(lines[2], "> 第二步：得证")
        self.assertTrue(all(line.startswith(">") for line in lines))

        bq_no_label = format_blockquote("第一行\n第二行")
        self.assertEqual(bq_no_label, "> 第一行\n> 第二行")

    def test_summarize_and_render_paper_markdown(self):
        qs = [
            serialize_question({
                "uid": "Q1",
                "section": "单选题",
                "body": r'已知 $x\in\R$，见 <img src="/img/2024/a.png">',
                "options_json": '["$1$", "$2$"]',
                "answer": "A",
                "solution": "因为 $x\\in\\R$\n所以选A",
                "images_json": json.dumps([
                    {"path": "/img/2024/a.png", "location": "body"},
                    {"path": "/img/2024/extra.png", "location": "body"},
                    {"path": "/img/2024/sol.png", "location": "solution"},
                ]),
                "primary_category": "函数与导数",
                "difficulty": "基础",
                "score": 5,
                "paper_name": "测试卷",
            }),
            serialize_question({
                "uid": "Q2",
                "section": "解答题",
                "body": r"求 $\myarc{AB}$ 的长度",
                "options_json": "[]",
                "answer": "2",
                "solution": "解析第二题",
                "images_json": "[]",
                "primary_category": "立体几何与空间向量",
                "difficulty": "压轴",
                "score": 17,
                "paper_name": "测试卷",
            }),
        ]
        total_score, diff_dist = summarize_serialized_questions(qs)
        self.assertEqual(total_score, 22)
        self.assertEqual(diff_dist, {"基础": 1, "中档": 0, "压轴": 1})

        paper_dict = {
            "paper_title": "单元测试模拟卷",
            "preset": "new_gaokao_standard",
            "total_questions": 2,
            "total_score": 22,
            "questions": qs,
        }
        md_no_ans = render_paper_markdown(paper_dict, with_answers=False)
        self.assertIn("# 单元测试模拟卷", md_no_ans)
        self.assertIn("考试时间：120分钟  |  题量：2题  |  满分：22分", md_no_ans)
        self.assertIn("## 一、单选题（共1小题，每小题5分，共5分）", md_no_ans)
        self.assertIn("## 二、解答题（共1小题，每小题17分，共17分）", md_no_ans)
        self.assertIn("![配图](latex_source/img/2024/extra.png)", md_no_ans)
        self.assertNotIn("latex_source/img/2024/sol.png", md_no_ans)
        self.assertNotIn("【参考答案】", md_no_ans)

        md_with_ans = render_paper_markdown(paper_dict, with_answers=True)
        self.assertIn("> **【参考答案】** A", md_with_ans)
        self.assertIn(r"\overset{\frown}{AB}", md_with_ans)

        p_ser = serialize_paper({"paper_id": "P1", "year": 2024, "file_path": "/secret/path.tex"})
        self.assertNotIn("file_path", p_ser)
        self.assertEqual(infer_question_type("附加题：填空"), "填空题")
        self.assertEqual(infer_section_tag("综合题"), "必考")
        self.assertEqual(infer_section_tag("作图题"), "其他")


class TestComposerModule(unittest.TestCase):
    def test_invalid_inputs_raise_bad_request(self):
        with closing(get_db()) as conn:
            bad_payloads = [
                [],
                "not-a-dict",
                {"preset": "invalid_preset_xyz"},
                {"preset": 123},
                {"preset": "topic_drill", "difficulty": "地狱"},
                {"preset": "topic_drill", "difficulty": 123},
                {"preset": "topic_drill", "count": True},
                {"preset": "topic_drill", "count": 6.5},
                {"preset": "topic_drill", "count": "abc"},
                {"preset": "new_gaokao_standard", "seed": 1.5},
                {"preset": "new_gaokao_standard", "seed": False},
                {"preset": "new_gaokao_standard", "allow_old_syllabus": "maybe"},
                {"preset": "new_gaokao_standard", "paper_title": 42},
            ]
            for payload in bad_payloads:
                with self.subTest(payload=payload):
                    with self.assertRaises(BadRequestError):
                        compose_paper(conn, payload)

    def test_seed_determinism_across_all_five_presets(self):
        cases = [
            {"preset": "new_gaokao_standard", "seed": 123},
            {"preset": "high_order_focus", "seed": 123},
            {"preset": "full_paper", "paper_id": "P-2024-new_gaokao_paper_1", "seed": 123},
            {"preset": "timed_objective", "seed": 123},
            {"preset": "topic_drill", "category": "数列", "count": 6, "seed": 123},
        ]
        self.assertEqual(len(cases), len(VALID_PRESETS))
        with closing(get_db()) as conn:
            for params in cases:
                with self.subTest(preset=params["preset"]):
                    a = compose_paper(conn, params)
                    b = compose_paper(conn, params)
                    self.assertEqual(a["paper_title"], b["paper_title"])
                    self.assertEqual(a["total_score"], b["total_score"])
                    self.assertEqual([q["uid"] for q in a["questions"]], [q["uid"] for q in b["questions"]])

    def test_allow_old_syllabus_controls_track_pool(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(MODERN_DDL)
            _insert_paper(conn, "P-OLD", 2022, "全国", "2022理科卷", track="理科")
            _insert_paper(conn, "P-SPR", 2022, "上海", "2022春考卷", track="春考")
            _insert_legacy_question(conn, "U-LIKE-1", "P-OLD", year=2022, track="理科", section="单选题", difficulty="基础", primary_category="数列")
            _insert_legacy_question(conn, "U-SPR-1", "P-SPR", year=2022, track="春考", section="单选题", difficulty="基础", primary_category="三角函数与解三角形")

            # new_gaokao_standard: allow_old_syllabus=False excludes 理科; True includes 理科 (still excludes 春考)
            strict_res = compose_paper(conn, {"preset": "new_gaokao_standard", "allow_old_syllabus": False, "seed": 1})
            self.assertEqual(strict_res["total_questions"], 0)
            old_res = compose_paper(conn, {"preset": "new_gaokao_standard", "allow_old_syllabus": True, "seed": 1})
            self.assertEqual([q["uid"] for q in old_res["questions"]], ["U-LIKE-1"])

            # topic_drill on 春考-only category fails when allow_old_syllabus=False and succeeds when True
            with self.assertRaises(NotFoundError):
                compose_paper(conn, {"preset": "topic_drill", "category": "三角函数与解三角形", "allow_old_syllabus": False, "seed": 1})
            spr_res = compose_paper(conn, {"preset": "topic_drill", "category": "三角函数与解三角形", "allow_old_syllabus": True, "seed": 1})
            self.assertEqual([q["uid"] for q in spr_res["questions"]], ["U-SPR-1"])

    def test_high_order_focus_empty_pool_raises_not_found(self):
        with closing(sqlite3.connect(":memory:")) as conn:
            conn.row_factory = sqlite3.Row
            conn.executescript(MODERN_DDL)
            _insert_paper(conn, "P-EMPTY", 2024, "全国", "测试卷")
            _insert_legacy_question(conn, "U-EASY", "P-EMPTY", year=2024, section="解答题", difficulty="中档", primary_category="函数与导数")
            with self.assertRaises(NotFoundError):
                compose_paper(conn, {"preset": "high_order_focus", "seed": 42})


if __name__ == "__main__":
    unittest.main()

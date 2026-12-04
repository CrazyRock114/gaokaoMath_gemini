#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Unified read-only SQLite repository layer shared between server.py, api/index.py,
and scripts/gaokao_cli.py.
"""

import random
import sqlite3
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from gaokao_core.db import get_schema_info
from gaokao_core.serializer import (
    OBJECTIVE_SECTIONS,
    OBSOLETE_QUESTION_FILTER_SQL,
    infer_question_type,
    is_complete_question,
    normalize_body_fingerprint,
    question_select_sql,
    serialize_paper,
    serialize_question,
    summarize_serialized_questions,
)


class BadRequestError(ValueError):
    """Raised when user-supplied query or body parameters are invalid."""


class NotFoundError(LookupError):
    """Raised when a requested entity (paper, question, similar candidate) does not exist."""


VALID_SORTS = {
    "year_desc": "year DESC, paper_id ASC, question_number ASC",
    "year_asc": "year ASC, paper_id ASC, question_number ASC",
    "difficulty_asc": (
        "CASE difficulty WHEN '基础' THEN 1 WHEN '中档' THEN 2 WHEN '压轴' THEN 3 ELSE 4 END ASC, "
        "year DESC, paper_id ASC, question_number ASC"
    ),
    "difficulty_desc": (
        "CASE difficulty WHEN '压轴' THEN 1 WHEN '中档' THEN 2 WHEN '基础' THEN 3 ELSE 4 END ASC, "
        "year DESC, paper_id ASC, question_number ASC"
    ),
}

CANONICAL_TRACK_ORDER = [
    "新高考",
    "理科",
    "文科",
    "文理同卷",
    "全国统考",
    "春考",
]

CANONICAL_CATEGORY_ORDER = [
    "函数与导数",
    "三角函数与解三角形",
    "数列",
    "立体几何与空间向量",
    "平面解析几何",
    "概率与统计",
    "平面向量与复数",
    "集合与常用逻辑用语",
    "不等式",
    "初等代数与传统几何",
]

CANONICAL_SECTION_GROUPS = [
    "单选题",
    "多选题",
    "填空题",
    "解答题",
    "选考",
    "附加",
]

CANONICAL_QUESTION_TYPES = [
    "单选题",
    "多选题",
    "填空题",
    "解答题",
]

SQLITE_INT64_MIN = -(2**63)
SQLITE_INT64_MAX = (2**63) - 1
_SQLITE_INT64_MIN = SQLITE_INT64_MIN
_SQLITE_INT64_MAX = SQLITE_INT64_MAX

_SIMILAR_OBSOLETE_FILTER_SQL = OBSOLETE_QUESTION_FILTER_SQL


def validate_sqlite_int(val: Any, param_name: str) -> int:
    """Validate an integer parameter and enforce SQLite 64-bit signed integer bounds."""
    if isinstance(val, (bool, float)):
        raise BadRequestError(f"Invalid integer parameter: {param_name}")
    try:
        iv = int(val)
    except (TypeError, ValueError) as exc:
        raise BadRequestError(f"Invalid integer parameter: {param_name}") from exc
    if iv < SQLITE_INT64_MIN or iv > SQLITE_INT64_MAX:
        raise BadRequestError(f"Integer parameter out of range: {param_name}")
    return iv


_validate_sqlite_int = validate_sqlite_int


def parse_optional_int(
    val: Any,
    param_name: str,
    *,
    default: Optional[int] = None,
    ignore_tokens: Tuple[str, ...] = (),
) -> Optional[int]:
    """Parse an optional integer parameter, rejecting bool/float and enforcing 64-bit SQLite bounds."""
    if val is None:
        return default
    if isinstance(val, (bool, float)):
        raise BadRequestError(f"Invalid integer parameter: {param_name}")
    if isinstance(val, str):
        stripped = val.strip()
        if stripped == "" or stripped in ignore_tokens:
            return default
        return validate_sqlite_int(stripped, param_name)
    return validate_sqlite_int(val, param_name)


def escape_like(value: str) -> str:
    """Escape SQLite LIKE wildcard characters (%, _, \\) using backslash."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def parse_bool_value(
    raw: Any,
    param_name: str,
    *,
    allow_all_tokens: bool = False,
) -> Optional[bool]:
    """
    Parse a boolean input (bool, 0/1 int, or '1'/'true'/'yes'/'0'/'false'/'no' str).
    Returns None when raw is None or empty (or '全部'/'all' when allow_all_tokens=True).
    Rejects floats (e.g. 1.0) and arbitrary strings with BadRequestError.
    """
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        if raw in (0, 1):
            return bool(raw)
        raise BadRequestError(f"Invalid boolean value for {param_name}")
    if isinstance(raw, str):
        val = raw.strip().lower()
        if val == "" or (allow_all_tokens and val in ("全部", "all")):
            return None
        if val in ("1", "true", "yes"):
            return True
        if val in ("0", "false", "no"):
            return False
    raise BadRequestError(f"Invalid boolean value for {param_name}")


def parse_bool_filter(raw: Optional[str], param_name: str = "has_image") -> Optional[bool]:
    """Parse tri-state boolean query filter ('1'/'true' -> True, '0'/'false' -> False, empty/'全部' -> None)."""
    return parse_bool_value(raw, param_name, allow_all_tokens=True)


def build_section_filter(section: str, schema_info: Optional[Dict[str, Any]] = None) -> Tuple[str, List[Any]]:
    """
    Build SQL condition + params for `section` / `section_group` filters.
    Properly handles canonical section groups ('选考', '附加', '单选', '多选', '填空', '解答')
    as well as specific historical section names.
    """
    sec = section.strip()
    if sec in ("选考", "选考题", "选做", "选做题", "选作", "选作题"):
        return (
            "(section LIKE '选考%' ESCAPE '\\' OR section LIKE '选做%' ESCAPE '\\' OR section LIKE '选作%' ESCAPE '\\')",
            [],
        )
    if sec in ("附加", "附加题"):
        return ("section LIKE '附加%' ESCAPE '\\'", [])
    if sec in ("单选", "单选题"):
        return ("section IN ('单选题', '选择题')", [])
    if sec in ("多选", "多选题"):
        return ("section = ?", ["多选题"])
    if sec in ("填空", "填空题"):
        return ("section = ?", ["填空题"])
    if sec in ("解答", "解答题"):
        return ("section = ?", ["解答题"])
    if sec in ("其他", "其他题"):
        return ("section IN ('综合题', '参考题', '补充题', '作图题')", [])
    if "：" in sec:
        return ("section = ?", [sec])
    return ("section LIKE ? ESCAPE '\\'", [f"%{escape_like(sec)}%"])


def build_question_type_filter(question_type: str, schema_info: Optional[Dict[str, Any]] = None) -> Tuple[str, List[Any]]:
    """Build SQL condition for canonical question_type, with automatic fallback if column is absent."""
    qt = question_type.strip()
    if schema_info and schema_info.get("has_question_type"):
        return ("question_type = ?", [qt])
    if qt == "单选题":
        return ("section IN ('单选题', '选择题', '附加题：选择题')", [])
    if qt == "多选题":
        return ("section = '多选题'", [])
    if qt == "填空题":
        return ("section LIKE '%填空%' ESCAPE '\\'", [])
    if qt == "解答题":
        return (
            "section NOT IN ('单选题', '选择题', '附加题：选择题', '多选题') "
            "AND section NOT LIKE '%填空%' ESCAPE '\\'",
            [],
        )
    return build_section_filter(qt, schema_info)


def build_keyword_filter(keyword: str, schema_info: Optional[Dict[str, Any]] = None) -> Tuple[str, List[Any]]:
    """
    Build SQL condition for keyword search.

    Why `unicode61` DB uses `LIKE` (M1-BE-06 / R4):
    The production `gaokao_math.db` defines `questions_fts` with `tokenize='unicode61'`
    (preserved untouched per R4 and `test_sqlite_indexes_and_fts5_exist`). Because
    `unicode61` treats unspaced CJK runs as single tokens rather than character n-grams,
    FTS5 `MATCH` misses Chinese substring queries (e.g. '导数' inside '函数的导数') and
    LaTeX symbol substrings. Therefore runtime search uses escaped `LIKE ... ESCAPE '\\'`
    across body, solution, answer, subtags_json, and paper_name for 100% CJK/math recall,
    while keeping the `trigram` FTS5 branch ready for M3 benchmark evaluation.
    """
    terms = [t for t in keyword.strip().split() if t][:5]
    if not terms:
        return ("1 = 1", [])

    # Activated only if a DB uses FTS5 trigram tokenization with >=3-char terms
    if (
        schema_info
        and schema_info.get("has_fts")
        and schema_info.get("fts_tokenizer") == "trigram"
        and all(len(t) >= 3 for t in terms)
    ):
        fts_query = " ".join('"' + t.replace('"', '""') + '"' for t in terms)
        return ("uid IN (SELECT uid FROM questions_fts WHERE questions_fts MATCH ?)", [fts_query])

    term_clauses: List[str] = []
    params: List[Any] = []
    for term in terms:
        pat = f"%{escape_like(term)}%"
        term_clauses.append(
            "(body LIKE ? ESCAPE '\\' OR solution LIKE ? ESCAPE '\\' OR "
            "answer LIKE ? ESCAPE '\\' OR subtags_json LIKE ? ESCAPE '\\' OR "
            "paper_name LIKE ? ESCAPE '\\')"
        )
        params.extend([pat, pat, pat, pat, pat])
    return ("(" + " AND ".join(term_clauses) + ")", params)


def _order_with_preferred(values: Iterable[str], preferred: Sequence[str]) -> List[str]:
    """Order distinct non-empty strings using a preferred prefix list, keeping any extras deterministically."""
    val_set = {v for v in values if v}
    ordered = [v for v in preferred if v in val_set]
    extras = sorted(val_set - set(ordered))
    return ordered + extras


def get_health(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Return lightweight database health metrics."""
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM papers")
    papers_count = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM questions")
    questions_count = int(cur.fetchone()[0])
    return {
        "status": "ok",
        "papers": papers_count,
        "questions": questions_count,
    }


def get_db_stats(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Compute live database summary statistics (dynamic year range & span)."""
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM papers")
    total_papers = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*), MIN(year), MAX(year), COUNT(DISTINCT year) FROM questions")
    total_questions, min_year, max_year, active_years = cur.fetchone()
    min_y = int(min_year) if min_year is not None else 0
    max_y = int(max_year) if max_year is not None else 0
    year_span = (max_y - min_y + 1) if (min_y and max_y) else 0

    cur.execute(
        "SELECT primary_category, COUNT(*) AS cnt FROM questions GROUP BY primary_category ORDER BY cnt DESC, primary_category ASC"
    )
    categories = [{"category": row[0], "count": int(row[1])} for row in cur.fetchall()]

    cur.execute(
        "SELECT difficulty, COUNT(*) AS cnt FROM questions GROUP BY difficulty ORDER BY cnt DESC"
    )
    difficulties = {row[0]: int(row[1]) for row in cur.fetchall() if row[0]}

    return {
        "total_papers": total_papers,
        "total_questions": int(total_questions or 0),
        "min_year": min_y,
        "max_year": max_y,
        "year_span": year_span,
        "active_years": int(active_years or 0),
        "categories": categories,
        "difficulties": difficulties,
    }


def get_catalog_metadata_from_db(
    conn: sqlite3.Connection,
    existing_meta: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Build or enrich catalog metadata directly from SQLite so /api/catalog ALWAYS
    contains complete provinces, tracks, categories, sections, question_types, and years.
    """
    cur = conn.cursor()
    existing = dict(existing_meta or {})

    cur.execute("SELECT COUNT(*) FROM papers")
    total_papers = int(cur.fetchone()[0])
    cur.execute("SELECT COUNT(*) FROM questions")
    total_questions = int(cur.fetchone()[0])

    cur.execute("SELECT DISTINCT year FROM questions WHERE year IS NOT NULL ORDER BY year DESC")
    years = [int(r[0]) for r in cur.fetchall()]

    cur.execute("SELECT DISTINCT province FROM papers WHERE province IS NOT NULL AND province != ''")
    db_provinces = [r[0] for r in cur.fetchall()]
    preferred_provinces = existing.get("provinces") if isinstance(existing.get("provinces"), list) else ["全国"]
    if "全国" not in preferred_provinces:
        preferred_provinces = ["全国"] + list(preferred_provinces)
    provinces = _order_with_preferred(db_provinces, preferred_provinces)

    cur.execute("SELECT DISTINCT track FROM questions WHERE track IS NOT NULL AND track != ''")
    db_tracks = [r[0] for r in cur.fetchall()]
    tracks = _order_with_preferred(db_tracks, CANONICAL_TRACK_ORDER)

    cur.execute("SELECT DISTINCT primary_category FROM questions WHERE primary_category IS NOT NULL AND primary_category != ''")
    db_categories = [r[0] for r in cur.fetchall()]
    categories = _order_with_preferred(db_categories, CANONICAL_CATEGORY_ORDER)

    cur.execute("SELECT DISTINCT section FROM questions WHERE section IS NOT NULL AND section != '' ORDER BY section ASC")
    raw_sections = [r[0] for r in cur.fetchall()]

    # Filter canonical section groups to those actually represented in DB
    sections: List[str] = []
    for grp in CANONICAL_SECTION_GROUPS:
        if grp == "选考":
            if any(any(k in s for k in ("选考", "选做", "选作")) for s in raw_sections):
                sections.append(grp)
        elif grp == "附加":
            if any("附加" in s for s in raw_sections):
                sections.append(grp)
        elif grp == "单选题":
            if any(s in ("单选题", "选择题") for s in raw_sections):
                sections.append(grp)
        elif grp in raw_sections:
            sections.append(grp)

    question_types = list(CANONICAL_QUESTION_TYPES)

    enriched = dict(existing)
    enriched.update({
        "total_papers": total_papers,
        "total_questions": total_questions,
        "years_range": [min(years), max(years)] if years else [],
        "year_count": len(years),
        "years": years,
        "provinces": provinces,
        "tracks": tracks,
        "categories": categories,
        "sections": sections,
        "all_sections": raw_sections,
        "question_types": question_types,
    })
    return enriched


def list_papers(
    conn: sqlite3.Connection,
    *,
    year: Optional[int] = None,
    province: str = "",
    track: str = "",
    keyword: str = "",
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    max_limit: int = 100,
) -> Dict[str, Any]:
    """Query papers with exact total count, optional pagination, and file_path omitted."""
    conditions: List[str] = []
    params: List[Any] = []

    if year is not None:
        year_val = _validate_sqlite_int(year, "year")
        if year_val != 0:
            conditions.append("year = ?")
            params.append(year_val)
    if province and province != "全部":
        conditions.append("province = ?")
        params.append(province)
    if track and track != "全部":
        conditions.append("track = ?")
        params.append(track)
    if keyword and keyword.strip():
        pat = f"%{escape_like(keyword.strip())}%"
        conditions.append("paper_name LIKE ? ESCAPE '\\'")
        params.append(pat)

    where_clause = (" WHERE " + " AND ".join(conditions)) if conditions else ""
    cur = conn.cursor()

    cur.execute(f"SELECT COUNT(*) FROM papers{where_clause}", params)
    total = int(cur.fetchone()[0])

    sql = (
        "SELECT paper_id, year, province, paper_name, track, paper_type, total_questions, total_score "
        f"FROM papers{where_clause} "
        "ORDER BY year DESC, province ASC, paper_name ASC, paper_id ASC"
    )
    query_params = list(params)

    paginated = limit is not None or offset is not None
    clamped_limit: Optional[int] = None
    clamped_offset = 0
    if paginated:
        if offset is not None:
            clamped_offset = max(0, _validate_sqlite_int(offset, "offset"))
        if limit is not None:
            clamped_limit = max(1, min(_validate_sqlite_int(limit, "limit"), max_limit))
            sql += " LIMIT ? OFFSET ?"
            query_params.extend([clamped_limit, clamped_offset])
        else:
            sql += " LIMIT -1 OFFSET ?"
            query_params.append(clamped_offset)

    cur.execute(sql, query_params)
    papers = [serialize_paper(r) for r in cur.fetchall()]

    result: Dict[str, Any] = {"total": total, "papers": papers}
    if paginated:
        result["offset"] = clamped_offset
        if clamped_limit is not None:
            result["limit"] = clamped_limit
    return result


def find_paper_id(
    conn: sqlite3.Connection,
    *,
    paper_id: str = "",
    year: Optional[int] = None,
    province: str = "",
    paper_name: str = "",
) -> Optional[str]:
    """Deterministically resolve a paper_id from explicit ID or year/province/paper_name filters."""
    cur = conn.cursor()

    if paper_id and paper_id.strip():
        cur.execute("SELECT paper_id FROM papers WHERE paper_id = ?", (paper_id.strip(),))
        row = cur.fetchone()
        return row["paper_id"] if row else None

    conditions: List[str] = []
    params: List[Any] = []
    if year is not None:
        year_val = _validate_sqlite_int(year, "year")
        if year_val != 0:
            conditions.append("year = ?")
            params.append(year_val)
    if province and province.strip() and province.strip() != "全部":
        conditions.append("province = ?")
        params.append(province.strip())

    # Try exact paper_name first when provided
    if paper_name and paper_name.strip():
        exact_conds = conditions + ["paper_name = ?"]
        cur.execute(
            f"SELECT paper_id FROM papers WHERE {' AND '.join(exact_conds)} ORDER BY year DESC, paper_id ASC LIMIT 1",
            params + [paper_name.strip()],
        )
        row = cur.fetchone()
        if row:
            return row["paper_id"]

        like_conds = conditions + ["paper_name LIKE ? ESCAPE '\\'"]
        cur.execute(
            f"SELECT paper_id FROM papers WHERE {' AND '.join(like_conds)} "
            "ORDER BY LENGTH(paper_name) ASC, year DESC, paper_id ASC LIMIT 1",
            params + [f"%{escape_like(paper_name.strip())}%"],
        )
        row = cur.fetchone()
        return row["paper_id"] if row else None

    if conditions:
        # Prefer national paper 1 if only year is specified
        cur.execute(
            f"SELECT paper_id FROM papers WHERE {' AND '.join(conditions)} "
            "ORDER BY CASE WHEN paper_id LIKE '%national_paper_1' THEN 0 "
            "WHEN paper_id LIKE '%new_gaokao_paper_1' THEN 1 "
            "WHEN province = '全国' THEN 2 ELSE 3 END ASC, year DESC, paper_id ASC LIMIT 1",
            params,
        )
        row = cur.fetchone()
        return row["paper_id"] if row else None

    # Default fallback: P-2026-national_paper_1 if present, else newest deterministic paper
    cur.execute("SELECT paper_id FROM papers WHERE paper_id = 'P-2026-national_paper_1'")
    row = cur.fetchone()
    if row:
        return row["paper_id"]
    cur.execute("SELECT paper_id FROM papers ORDER BY year DESC, paper_id ASC LIMIT 1")
    row = cur.fetchone()
    return row["paper_id"] if row else None


def get_paper_detail(
    conn: sqlite3.Connection,
    paper_id: str,
    *,
    schema_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fetch complete paper metadata (without file_path) and ordered questions."""
    if not paper_id or not paper_id.strip():
        raise BadRequestError("Missing paper_id")

    schema = schema_info if schema_info is not None else get_schema_info(conn)
    cur = conn.cursor()

    cur.execute(
        "SELECT paper_id, year, province, paper_name, track, paper_type, total_questions, total_score "
        "FROM papers WHERE paper_id = ?",
        (paper_id.strip(),),
    )
    paper_row = cur.fetchone()
    if not paper_row:
        raise NotFoundError("Paper not found")

    cols_sql = question_select_sql(schema)
    cur.execute(
        f"SELECT {cols_sql} FROM questions WHERE paper_id = ? ORDER BY question_number ASC, uid ASC",
        (paper_id.strip(),),
    )
    rows = cur.fetchall()

    questions = [serialize_question(r) for r in rows]
    total_score, diff_counts = summarize_serialized_questions(questions)

    return {
        "paper": serialize_paper(paper_row),
        "total_questions": len(questions),
        "total_score": total_score,
        "difficulty_distribution": diff_counts,
        "questions": questions,
    }


def search_questions(
    conn: sqlite3.Connection,
    *,
    year: Optional[int] = None,
    year_min: int = 1952,
    year_max: int = 2026,
    province: str = "",
    track: str = "",
    section: str = "",
    section_group: str = "",
    question_type: str = "",
    category: str = "",
    difficulty: str = "",
    has_image: Optional[bool] = None,
    keyword: str = "",
    paper_id: str = "",
    uid: str = "",
    sort: str = "year_desc",
    limit: int = 20,
    offset: int = 0,
    schema_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Unified question search shared by GET /api/questions and CLI search.
    Notes:
    - When `uid` is provided, performs an exact single-UID lookup (superseding other filters).
    - When `year_min > year_max`, safely returns an empty 200 result (`total=0`) so live
      frontend filter transitions do not trigger spurious 400 errors (CLI validates separately).
    """
    sort_key = (sort or "year_desc").strip()
    if sort_key not in VALID_SORTS:
        raise BadRequestError(f"Invalid sort parameter: {sort_key}")

    clamped_limit = max(1, min(_validate_sqlite_int(limit, "limit"), 100))
    clamped_offset = max(0, _validate_sqlite_int(offset, "offset"))

    schema = schema_info if schema_info is not None else get_schema_info(conn)

    year_val = _validate_sqlite_int(year, "year") if year is not None else None
    year_min_val = _validate_sqlite_int(year_min, "year_min")
    year_max_val = _validate_sqlite_int(year_max, "year_max")

    if year_val is not None and year_val != 0:
        eff_min = year_val
        eff_max = year_val
    else:
        eff_min = year_min_val
        eff_max = year_max_val

    conditions: List[str] = ["year >= ?", "year <= ?"]
    params: List[Any] = [eff_min, eff_max]

    if uid and uid.strip():
        conditions = ["uid = ?"]
        params = [uid.strip()]
    else:
        if province and province != "全部":
            conditions.append("province = ?")
            params.append(province)
        if track and track != "全部":
            conditions.append("track = ?")
            params.append(track)

        eff_section = (section or section_group or "").strip()
        if eff_section and eff_section != "全部":
            sec_sql, sec_params = build_section_filter(eff_section, schema)
            conditions.append(sec_sql)
            params.extend(sec_params)

        if question_type and question_type.strip() and question_type.strip() != "全部":
            qt_sql, qt_params = build_question_type_filter(question_type.strip(), schema)
            conditions.append(qt_sql)
            params.extend(qt_params)

        if category and category != "全部":
            conditions.append("primary_category = ?")
            params.append(category)
        if difficulty and difficulty != "全部":
            conditions.append("difficulty = ?")
            params.append(difficulty)
        if has_image is True:
            conditions.append("has_image = 1")
        elif has_image is False:
            conditions.append("(has_image = 0 OR has_image IS NULL)")
        if paper_id and paper_id.strip():
            conditions.append("paper_id = ?")
            params.append(paper_id.strip())
        if keyword and keyword.strip():
            kw_sql, kw_params = build_keyword_filter(keyword, schema)
            conditions.append(kw_sql)
            params.extend(kw_params)

    where_clause = " WHERE " + " AND ".join(conditions)
    order_clause = VALID_SORTS[sort_key]
    cols_sql = question_select_sql(schema)

    cur = conn.cursor()
    try:
        cur.execute(f"SELECT COUNT(*) FROM questions{where_clause}", params)
        total_count = int(cur.fetchone()[0])

        cur.execute(
            f"SELECT {cols_sql} FROM questions{where_clause} ORDER BY {order_clause} LIMIT ? OFFSET ?",
            params + [clamped_limit, clamped_offset],
        )
        rows = cur.fetchall()
    except sqlite3.OperationalError:
        # Safety fallback if an FTS query syntax error ever occurred
        if keyword and keyword.strip() and schema.get("has_fts"):
            fallback_schema = dict(schema)
            fallback_schema["has_fts"] = False
            return search_questions(
                conn,
                year=year,
                year_min=year_min,
                year_max=year_max,
                province=province,
                track=track,
                section=section,
                section_group=section_group,
                question_type=question_type,
                category=category,
                difficulty=difficulty,
                has_image=has_image,
                keyword=keyword,
                paper_id=paper_id,
                uid=uid,
                sort=sort_key,
                limit=clamped_limit,
                offset=clamped_offset,
                schema_info=fallback_schema,
            )
        raise

    return {
        "total": total_count,
        "limit": clamped_limit,
        "offset": clamped_offset,
        "questions": [serialize_question(r) for r in rows],
    }


def get_question_by_uid(
    conn: sqlite3.Connection,
    uid: str,
    *,
    schema_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Fetch a single question by UID."""
    if not uid or not uid.strip():
        raise BadRequestError("Missing uid")

    schema = schema_info if schema_info is not None else get_schema_info(conn)
    cols_sql = question_select_sql(schema)
    cur = conn.cursor()
    cur.execute(f"SELECT {cols_sql} FROM questions WHERE uid = ?", (uid.strip(),))
    row = cur.fetchone()
    if not row:
        raise NotFoundError("Question not found")
    return serialize_question(row)


def _is_high_quality_candidate(row: sqlite3.Row) -> bool:
    """Check whether a candidate question has non-empty solution (and answer for objective items)."""
    return is_complete_question(row, require_non_stub=True)


_SIMILAR_SCREENING_COLUMNS = "uid, year, section, body, answer, solution"


def get_similar_question(
    conn: sqlite3.Connection,
    uid: str,
    *,
    exclude: Optional[Iterable[str]] = None,
    seed: Optional[int] = None,
    schema_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Find a similar replacement question ("换一题") matching primary_category,
    section (or question_type), and difficulty with graceful relaxation.
    Excludes source uid, caller's exclude list, and identical body fingerprints.
    """
    if not uid or not uid.strip():
        raise BadRequestError("Missing uid")

    schema = schema_info if schema_info is not None else get_schema_info(conn)
    cols_sql = question_select_sql(schema)
    cur = conn.cursor()

    cur.execute(
        "SELECT uid, body, primary_category, section, difficulty FROM questions WHERE uid = ?",
        (uid.strip(),),
    )
    source = cur.fetchone()
    if not source:
        raise NotFoundError("Question not found")

    excluded_uids = {source["uid"]}
    if exclude:
        for item in exclude:
            cleaned = str(item).strip()
            if cleaned:
                excluded_uids.add(cleaned)

    source_fp = normalize_body_fingerprint(source["body"])
    src_cat = source["primary_category"] or ""
    src_sec = source["section"] or ""
    src_qtype = infer_question_type(src_sec)
    src_diff = source["difficulty"] or ""

    qt_sql, qt_params = build_question_type_filter(src_qtype, schema)

    # Tiered relaxation: exact (cat, section, diff) -> (cat, section) -> (cat, qtype) -> (cat) -> (section, diff) -> (qtype)
    tiers: List[Tuple[str, List[Any]]] = [
        ("primary_category = ? AND section = ? AND difficulty = ?", [src_cat, src_sec, src_diff]),
        ("primary_category = ? AND section = ?", [src_cat, src_sec]),
        (f"primary_category = ? AND ({qt_sql})", [src_cat] + qt_params),
        ("primary_category = ?", [src_cat]),
        ("section = ? AND difficulty = ?", [src_sec, src_diff]),
        (f"({qt_sql})", list(qt_params)),
    ]

    seed_val = _validate_sqlite_int(seed, "seed") if seed is not None else None
    rng = random.Random(seed_val) if seed_val is not None else random.SystemRandom()

    for cond_sql, cond_params in tiers:
        cur.execute(
            f"SELECT {_SIMILAR_SCREENING_COLUMNS} FROM questions "
            f"WHERE {cond_sql} AND {_SIMILAR_OBSOLETE_FILTER_SQL} ORDER BY uid ASC",
            cond_params,
        )
        rows = cur.fetchall()
        candidates = [
            r
            for r in rows
            if r["uid"] not in excluded_uids
            and (not source_fp or normalize_body_fingerprint(r["body"]) != source_fp)
        ]
        if not candidates:
            continue

        # Prefer non-stub complete questions, then recent years (>= 2015)
        quality = [r for r in candidates if _is_high_quality_candidate(r)]
        pool = quality if quality else candidates
        recent = [r for r in pool if (r["year"] or 0) >= 2015]
        final_pool = recent if recent else pool

        picked = rng.choice(final_pool)
        cur.execute(f"SELECT {cols_sql} FROM questions WHERE uid = ?", (picked["uid"],))
        full_row = cur.fetchone()
        if not full_row:
            raise NotFoundError("No similar question available")
        return {"question": serialize_question(full_row)}

    raise NotFoundError("No similar question available")

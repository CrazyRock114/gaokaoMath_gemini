#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Unified smart paper composer for GaokaoMath (shared by POST /api/compose and CLI).
Supports 5 presets with batch SQL fetching, deterministic seeding, UID + body-fingerprint
deduplication, New Gaokao compliance, and exact score calibration.
"""

import random
import sqlite3
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from gaokao_core.db import get_schema_info
from gaokao_core.repository import (
    BadRequestError,
    NotFoundError,
    find_paper_id,
    parse_bool_value,
    parse_optional_int,
)
from gaokao_core.serializer import (
    OBJECTIVE_SECTIONS,
    VALID_DIFFICULTIES,
    infer_question_type,
    is_complete_question,
    is_obsolete_question,
    normalize_body_fingerprint,
    question_select_sql,
    serialize_question,
    summarize_serialized_questions,
)

VALID_PRESETS = frozenset({
    "new_gaokao_standard",
    "high_order_focus",
    "full_paper",
    "timed_objective",
    "topic_drill",
})

NEW_GAOKAO_STANDARD_SCORES = [5] * 8 + [6] * 3 + [5] * 3 + [13, 15, 15, 17, 17]  # = 150
TIMED_OBJECTIVE_SCORES = [5] * 8 + [6] * 3 + [5] * 3  # = 73

HIGH_ORDER_FOCUS_TOPICS = (
    "函数与导数",
    "平面解析几何",
    "立体几何与空间向量",
    "数列",
    "概率与统计",
    "三角函数与解三角形",
)

_SECTION_SORT_ORDER = {
    "单选题": 1,
    "多选题": 2,
    "填空题": 3,
    "解答题": 4,
}
_DIFF_SORT_ORDER = {
    "基础": 1,
    "中档": 2,
    "压轴": 3,
}


def _parse_optional_str(params: Dict[str, Any], key: str, default: str = "") -> str:
    val = params.get(key)
    if val is None:
        return default
    if not isinstance(val, str):
        raise BadRequestError(f"Invalid string parameter: {key}")
    cleaned = val.strip()
    return cleaned if cleaned else default


def _parse_optional_int(params: Dict[str, Any], key: str, default: Optional[int] = None) -> Optional[int]:
    return parse_optional_int(params.get(key), key, default=default)


def _parse_bool(params: Dict[str, Any], key: str, default: bool = False) -> bool:
    parsed = parse_bool_value(params.get(key), key, allow_all_tokens=False)
    return default if parsed is None else parsed


_is_obsolete_elective = is_obsolete_question
_is_complete_question = is_complete_question


class _PoolSampler:
    """In-memory sampler over batch-fetched rows with UID + body-fingerprint deduplication."""

    def __init__(self, rows: Sequence[sqlite3.Row], rng: random.Random):
        self._rng = rng
        self.used_uids: Set[str] = set()
        self.used_fps: Set[str] = set()
        # Pre-compute fingerprints once for O(1) dedup during sampling
        self._entries: List[Tuple[sqlite3.Row, str]] = [
            (r, normalize_body_fingerprint(r["body"])) for r in rows
        ]

    def _is_unused(self, row: sqlite3.Row, fp: str) -> bool:
        if row["uid"] in self.used_uids:
            return False
        if fp and fp in self.used_fps:
            return False
        return True

    def _claim(self, row: sqlite3.Row, fp: str) -> sqlite3.Row:
        self.used_uids.add(row["uid"])
        if fp:
            self.used_fps.add(fp)
        return row

    def pick_one(
        self,
        *,
        section: Optional[str] = None,
        difficulty: Optional[str] = None,
        category: Optional[str] = None,
        exclude_cats: Optional[Set[str]] = None,
        prefer_complete: bool = True,
        require_non_stub: bool = True,
        allow_relax_exclude: bool = True,
        allow_relax_difficulty: bool = True,
    ) -> Optional[sqlite3.Row]:
        """Pick one unused candidate with progressive fallback only if strict tier is empty."""

        def _filter(
            eff_diff: Optional[str],
            eff_cat: Optional[str],
            eff_exclude: Optional[Set[str]],
            eff_complete: bool,
            eff_non_stub: bool,
        ) -> List[Tuple[sqlite3.Row, str]]:
            out: List[Tuple[sqlite3.Row, str]] = []
            for row, fp in self._entries:
                if not self._is_unused(row, fp):
                    continue
                if section is not None and row["section"] != section:
                    continue
                if eff_diff is not None and row["difficulty"] != eff_diff:
                    continue
                if eff_cat is not None and row["primary_category"] != eff_cat:
                    continue
                if eff_exclude and row["primary_category"] in eff_exclude:
                    continue
                if eff_complete and not _is_complete_question(row, require_non_stub=eff_non_stub):
                    continue
                out.append((row, fp))
            return out

        # Stage 1: exact criteria (complete & non-stub)
        attempts: List[Tuple[Optional[str], Optional[str], Optional[Set[str]], bool, bool]] = [
            (difficulty, category, exclude_cats, prefer_complete, require_non_stub),
        ]
        # Stage 2: relax category exclusion cap
        if allow_relax_exclude and exclude_cats:
            attempts.append((difficulty, category, None, prefer_complete, require_non_stub))
        # Stage 3: allow stub solutions if non-stub empty (still non-empty solution + answer)
        if prefer_complete and require_non_stub:
            attempts.append((difficulty, category, exclude_cats, True, False))
            if allow_relax_exclude and exclude_cats:
                attempts.append((difficulty, category, None, True, False))
        # Stage 4: relax difficulty (preserving section & category)
        if allow_relax_difficulty and difficulty is not None:
            attempts.append((None, category, exclude_cats, prefer_complete, require_non_stub))
            if allow_relax_exclude and exclude_cats:
                attempts.append((None, category, None, prefer_complete, require_non_stub))
        # Stage 5: relax category (preserving section)
        if category is not None:
            attempts.append((difficulty, None, None, prefer_complete, False))
            if allow_relax_difficulty:
                attempts.append((None, None, None, prefer_complete, False))
        # Stage 6: last resort relax completeness (preserving section)
        if prefer_complete:
            attempts.append((difficulty, category, None, False, False))
            if allow_relax_difficulty:
                attempts.append((None, None, None, False, False))

        for eff_diff, eff_cat, eff_excl, eff_comp, eff_non_stub in attempts:
            matches = _filter(eff_diff, eff_cat, eff_excl, eff_comp, eff_non_stub)
            if matches:
                chosen_row, chosen_fp = self._rng.choice(matches)
                return self._claim(chosen_row, chosen_fp)
        return None


_SCREENING_BASE_COLUMNS = (
    "uid",
    "paper_id",
    "year",
    "province",
    "paper_name",
    "track",
    "paper_type",
    "section",
    "question_number",
    "primary_category",
    "difficulty",
    "score",
    "body",
    "answer",
    "solution",
    "has_image",
)


def _screening_select_sql(schema_info: Optional[Dict[str, Any]] = None) -> str:
    """Return lightweight SELECT column list for candidate screening without heavy JSON blobs."""
    cols = list(_SCREENING_BASE_COLUMNS)
    if schema_info:
        if schema_info.get("has_question_type"):
            cols.append("question_type")
        if schema_info.get("has_section_tag"):
            cols.append("section_tag")
    return ", ".join(cols)


def _hydrate_selected_rows(
    conn: sqlite3.Connection,
    rows: Sequence[sqlite3.Row],
    schema_info: Dict[str, Any],
) -> List[sqlite3.Row]:
    """Hydrate full QUESTION_SELECT_COLUMNS via a single WHERE uid IN (...) batch query."""
    if not rows:
        return []
    uids = [r["uid"] for r in rows]
    unique_uids = list(dict.fromkeys(uids))
    cols_sql = question_select_sql(schema_info)
    placeholders = ",".join("?" for _ in unique_uids)
    cur = conn.cursor()
    cur.execute(
        f"SELECT {cols_sql} FROM questions WHERE uid IN ({placeholders})",
        unique_uids,
    )
    by_uid = {r["uid"]: r for r in cur.fetchall()}
    return [by_uid[uid] for uid in uids if uid in by_uid]


def _fetch_modern_pool(
    conn: sqlite3.Connection,
    *,
    allow_old_syllabus: bool,
    sections: Sequence[str],
    schema_info: Dict[str, Any],
) -> List[sqlite3.Row]:
    """Batch-fetch modern candidate pool in a single SQL query."""
    cols_sql = _screening_select_sql(schema_info)
    sec_placeholders = ",".join("?" for _ in sections)
    if allow_old_syllabus:
        track_cond = "track != '春考'"
    else:
        track_cond = "track = '新高考'"

    sql = (
        f"SELECT {cols_sql} FROM questions "
        f"WHERE year >= 2020 AND {track_cond} AND section IN ({sec_placeholders}) "
        "ORDER BY uid ASC"
    )
    cur = conn.cursor()
    cur.execute(sql, list(sections))
    return [r for r in cur.fetchall() if not _is_obsolete_elective(r)]


def _sample_objective_14(sampler: _PoolSampler) -> List[sqlite3.Row]:
    """
    Sample the exact 14-question New Gaokao objective core:
      - 8 单选题 (4 基础 + 3 中档 + 1 压轴), balanced categories
      - 3 多选题 (2 中档 + 1 压轴), distinct categories
      - 3 填空题 (2 基础 + 1 压轴), distinct categories
    """
    rows: List[sqlite3.Row] = []

    # 1. 8 Single Choice
    mcq_cat_counts: Dict[str, int] = {}
    for mandatory_cat in ("集合与常用逻辑用语", "平面向量与复数"):
        picked = sampler.pick_one(section="单选题", difficulty="基础", category=mandatory_cat)
        if picked:
            rows.append(picked)
            cat = picked["primary_category"] or ""
            mcq_cat_counts[cat] = mcq_cat_counts.get(cat, 0) + 1

    while len(rows) < 4:
        saturated = {k for k, v in mcq_cat_counts.items() if v >= 1}
        picked = sampler.pick_one(section="单选题", difficulty="基础", exclude_cats=saturated)
        if not picked:
            break
        rows.append(picked)
        cat = picked["primary_category"] or ""
        mcq_cat_counts[cat] = mcq_cat_counts.get(cat, 0) + 1

    for _ in range(3):
        saturated = {k for k, v in mcq_cat_counts.items() if v >= 1}
        picked = sampler.pick_one(section="单选题", difficulty="中档", exclude_cats=saturated)
        if picked:
            rows.append(picked)
            cat = picked["primary_category"] or ""
            mcq_cat_counts[cat] = mcq_cat_counts.get(cat, 0) + 1

    saturated_hard = {k for k, v in mcq_cat_counts.items() if v >= 2}
    picked = sampler.pick_one(section="单选题", difficulty="压轴", exclude_cats=saturated_hard)
    if picked:
        rows.append(picked)
        cat = picked["primary_category"] or ""
        mcq_cat_counts[cat] = mcq_cat_counts.get(cat, 0) + 1

    # 2. 3 Multiple Choice (2 中档 + 1 压轴) from distinct categories
    multi_cats: Set[str] = set()
    for diff in ("中档", "中档", "压轴"):
        picked = sampler.pick_one(section="多选题", difficulty=diff, exclude_cats=multi_cats)
        if picked:
            rows.append(picked)
            multi_cats.add(picked["primary_category"] or "")

    # 3. 3 Fill-in-the-blank (2 基础 + 1 压轴) from distinct categories
    fill_cats: Set[str] = set()
    for diff in ("基础", "基础", "压轴"):
        picked = sampler.pick_one(section="填空题", difficulty=diff, exclude_cats=fill_cats)
        if picked:
            rows.append(picked)
            fill_cats.add(picked["primary_category"] or "")

    return rows


def _compose_new_gaokao_standard(
    conn: sqlite3.Connection,
    params: Dict[str, Any],
    rng: random.Random,
    schema_info: Dict[str, Any],
) -> Dict[str, Any]:
    """Compose an exact 19-question, 150-point New Gaokao Standard exam."""
    allow_old = _parse_bool(params, "allow_old_syllabus", default=False)
    target_year = _parse_optional_int(params, "year", default=2026)

    pool = _fetch_modern_pool(
        conn,
        allow_old_syllabus=allow_old,
        sections=("单选题", "多选题", "填空题", "解答题"),
        schema_info=schema_info,
    )
    sampler = _PoolSampler(pool, rng)

    rows = _sample_objective_14(sampler)

    # 4. 5 Subjective Big Questions (13 + 15 + 15 + 17 + 17 = 77 pts)
    # Q15 (13pt, 中档): starter big question — 三角函数与解三角形 or 数列
    starter_topics = ["三角函数与解三角形", "数列"]
    q15_cat = rng.choice(starter_topics)
    q15 = sampler.pick_one(section="解答题", difficulty="中档", category=q15_cat)
    used_subj_cats: Set[str] = set()
    if q15:
        rows.append(q15)
        used_subj_cats.add(q15["primary_category"] or "")

    # Q16 & Q17 (15pt each, 中档): 2 distinct remaining core medium topics
    remaining_med = [
        c
        for c in ("三角函数与解三角形", "数列", "立体几何与空间向量", "概率与统计")
        if c not in used_subj_cats
    ]
    chosen_q16_17 = rng.sample(remaining_med, min(2, len(remaining_med)))
    for cat in chosen_q16_17:
        picked = sampler.pick_one(section="解答题", difficulty="中档", category=cat, exclude_cats=used_subj_cats)
        if picked:
            rows.append(picked)
            used_subj_cats.add(picked["primary_category"] or "")

    # Q18 & Q19 (17pt each, 压轴): 平面解析几何 & 函数与导数
    hard_topics = ["平面解析几何", "函数与导数"]
    rng.shuffle(hard_topics)
    for cat in hard_topics:
        picked = sampler.pick_one(section="解答题", difficulty="压轴", category=cat, exclude_cats=used_subj_cats)
        if picked:
            rows.append(picked)
            used_subj_cats.add(picked["primary_category"] or "")

    scores = NEW_GAOKAO_STANDARD_SCORES if len(rows) == 19 else None
    default_title = f"{target_year}年新高考数学全真模拟标准卷" if target_year else "2026年新高考数学全真模拟标准卷"
    title = _parse_optional_str(params, "paper_title", default=default_title)
    hydrated = _hydrate_selected_rows(conn, rows, schema_info)
    return _finalize_composed_paper(hydrated, preset="new_gaokao_standard", paper_title=title, override_scores=scores)


def _compose_timed_objective(
    conn: sqlite3.Connection,
    params: Dict[str, Any],
    rng: random.Random,
    schema_info: Dict[str, Any],
) -> Dict[str, Any]:
    """Compose a 14-question, 73-point New Gaokao 40-minute objective drill."""
    allow_old = _parse_bool(params, "allow_old_syllabus", default=False)
    pool = _fetch_modern_pool(
        conn,
        allow_old_syllabus=allow_old,
        sections=("单选题", "多选题", "填空题"),
        schema_info=schema_info,
    )
    sampler = _PoolSampler(pool, rng)
    rows = _sample_objective_14(sampler)

    scores = TIMED_OBJECTIVE_SCORES if len(rows) == 14 else None
    title = _parse_optional_str(params, "paper_title", default="新高考数学小题限时训练卷（40分钟）")
    hydrated = _hydrate_selected_rows(conn, rows, schema_info)
    return _finalize_composed_paper(hydrated, preset="timed_objective", paper_title=title, override_scores=scores)


def _compose_high_order_focus(
    conn: sqlite3.Connection,
    params: Dict[str, Any],
    rng: random.Random,
    schema_info: Dict[str, Any],
) -> Dict[str, Any]:
    """Compose a 6-question advanced big-question drill strictly enforcing difficulty='压轴'."""
    cols_sql = _screening_select_sql(schema_info)
    cur = conn.cursor()

    # Batch-fetch all 2018+ subjective 压轴 candidates in 1 query
    cur.execute(
        f"SELECT {cols_sql} FROM questions "
        "WHERE year >= 2018 AND section IN ('解答题', '综合题') AND difficulty = '压轴' "
        "ORDER BY uid ASC"
    )
    strict_pool = [r for r in cur.fetchall() if not _is_obsolete_elective(r)]
    strict_sampler = _PoolSampler(strict_pool, rng)

    fallback_sampler: Optional[_PoolSampler] = None
    rows: List[sqlite3.Row] = []

    for topic in HIGH_ORDER_FOCUS_TOPICS:
        picked = strict_sampler.pick_one(
            difficulty="压轴",
            category=topic,
            allow_relax_difficulty=False,
        )
        if not picked:
            # Graceful fallback ONLY if a topic has 0 压轴 questions in 2018+
            if fallback_sampler is None:
                cur.execute(
                    f"SELECT {cols_sql} FROM questions "
                    "WHERE section IN ('解答题', '综合题') AND difficulty = '压轴' "
                    "ORDER BY uid ASC"
                )
                all_hard = [r for r in cur.fetchall() if not _is_obsolete_elective(r)]
                fallback_sampler = _PoolSampler(all_hard, rng)
                fallback_sampler.used_uids.update(strict_sampler.used_uids)
                fallback_sampler.used_fps.update(strict_sampler.used_fps)
            picked = fallback_sampler.pick_one(
                difficulty="压轴",
                category=topic,
                allow_relax_difficulty=False,
            )
            if picked:
                strict_sampler.used_uids.add(picked["uid"])
                fp = normalize_body_fingerprint(picked["body"])
                if fp:
                    strict_sampler.used_fps.add(fp)
        if picked:
            rows.append(picked)

    if not rows:
        raise NotFoundError("No matching questions found for high-order focus")

    title = _parse_optional_str(params, "paper_title", default="高考数学压轴大题专题突破卷")
    hydrated = _hydrate_selected_rows(conn, rows, schema_info)
    return _finalize_composed_paper(hydrated, preset="high_order_focus", paper_title=title)


def _compose_full_paper(
    conn: sqlite3.Connection,
    params: Dict[str, Any],
    schema_info: Dict[str, Any],
) -> Dict[str, Any]:
    """Load an exact authentic historical exam paper with deterministic lookup and actual paper_name."""
    raw_paper_id = _parse_optional_str(params, "paper_id")
    target_year = _parse_optional_int(params, "year", default=None)
    paper_name = _parse_optional_str(params, "paper_name")
    province = _parse_optional_str(params, "province")

    resolved_id = find_paper_id(
        conn,
        paper_id=raw_paper_id,
        year=target_year,
        province=province,
        paper_name=paper_name,
    )
    if not resolved_id:
        raise NotFoundError("Paper not found")

    cur = conn.cursor()
    cur.execute(
        "SELECT paper_id, paper_name, year, province, track FROM papers WHERE paper_id = ?",
        (resolved_id,),
    )
    paper_meta = cur.fetchone()
    if not paper_meta:
        raise NotFoundError("Paper not found")

    cols_sql = question_select_sql(schema_info)
    cur.execute(
        f"SELECT {cols_sql} FROM questions WHERE paper_id = ? ORDER BY question_number ASC, uid ASC",
        (resolved_id,),
    )
    rows = cur.fetchall()

    title = _parse_optional_str(params, "paper_title", default=paper_meta["paper_name"])
    result = _finalize_composed_paper(rows, preset="full_paper", paper_title=title)
    result["paper_id"] = paper_meta["paper_id"]
    return result


def _compose_topic_drill(
    conn: sqlite3.Connection,
    params: Dict[str, Any],
    rng: random.Random,
    schema_info: Dict[str, Any],
) -> Dict[str, Any]:
    """Compose a focused topic drill (4..15 questions, default 8) for a knowledge category."""
    category = _parse_optional_str(params, "category")
    if category == "全部":
        category = ""
    difficulty = _parse_optional_str(params, "difficulty")
    if difficulty == "全部":
        difficulty = ""
    if difficulty and difficulty not in VALID_DIFFICULTIES:
        raise BadRequestError(f"Invalid difficulty parameter: {difficulty}")

    raw_count = _parse_optional_int(params, "count", default=8)
    count = max(4, min(int(raw_count if raw_count is not None else 8), 15))
    allow_old = _parse_bool(params, "allow_old_syllabus", default=False)

    cols_sql = _screening_select_sql(schema_info)
    conds = ["section IN ('单选题', '多选题', '填空题', '解答题')"]
    q_params: List[Any] = []
    if category:
        conds.append("primary_category = ?")
        q_params.append(category)
    if difficulty:
        conds.append("difficulty = ?")
        q_params.append(difficulty)
    if not allow_old:
        conds.append("track != '春考'")

    cur = conn.cursor()
    # Query 1: recent pool (year >= 2016)
    cur.execute(
        f"SELECT {cols_sql} FROM questions WHERE year >= 2016 AND {' AND '.join(conds)} ORDER BY uid ASC",
        q_params,
    )
    recent_rows = [r for r in cur.fetchall() if not _is_obsolete_elective(r)]

    # Expand to full history only if recent pool is too small
    if len(recent_rows) < count:
        cur.execute(
            f"SELECT {cols_sql} FROM questions WHERE {' AND '.join(conds)} ORDER BY uid ASC",
            q_params,
        )
        pool_rows = [r for r in cur.fetchall() if not _is_obsolete_elective(r)]
    else:
        pool_rows = recent_rows

    if not pool_rows:
        raise NotFoundError("No matching questions found for topic drill")

    sampler = _PoolSampler(pool_rows, rng)
    selected: List[sqlite3.Row] = []

    # Target a realistic mix of objective & subjective questions (~60% objective, ~40% subjective)
    target_subj = max(1, round(count * 0.35))
    target_obj = count - target_subj

    # Sample objective items across sections
    obj_cycle = ["单选题", "填空题", "多选题", "单选题"]
    for idx in range(target_obj):
        sec_pref = obj_cycle[idx % len(obj_cycle)]
        picked = sampler.pick_one(
            section=sec_pref,
            difficulty=difficulty or None,
            allow_relax_difficulty=(not bool(difficulty)),
        )
        if not picked:
            # Any remaining objective section
            for alt_sec in ("单选题", "填空题", "多选题"):
                picked = sampler.pick_one(
                    section=alt_sec,
                    difficulty=difficulty or None,
                    allow_relax_difficulty=(not bool(difficulty)),
                )
                if picked:
                    break
        if picked:
            selected.append(picked)

    # Sample subjective items
    for _ in range(target_subj):
        picked = sampler.pick_one(
            section="解答题",
            difficulty=difficulty or None,
            allow_relax_difficulty=(not bool(difficulty)),
        )
        if picked:
            selected.append(picked)

    # Top up to `count` from any remaining section if needed
    while len(selected) < count:
        picked = sampler.pick_one(
            difficulty=difficulty or None,
            allow_relax_difficulty=(not bool(difficulty)),
        )
        if not picked:
            break
        selected.append(picked)

    # Sort neatly in exam section order then difficulty order
    selected.sort(
        key=lambda r: (
            _SECTION_SORT_ORDER.get(infer_question_type(r["section"]), 9),
            _DIFF_SORT_ORDER.get(r["difficulty"] or "", 9),
            -(r["year"] or 0),
            r["uid"],
        )
    )

    if category and difficulty:
        default_title = f"高考数学「{category}·{difficulty}」微专题突破卷"
    elif category:
        default_title = f"高考数学「{category}」微专题突破卷"
    elif difficulty:
        default_title = f"高考数学「{difficulty}」微专题突破卷"
    else:
        default_title = "高考数学核心微专题突破卷"

    title = _parse_optional_str(params, "paper_title", default=default_title)
    hydrated = _hydrate_selected_rows(conn, selected, schema_info)
    return _finalize_composed_paper(hydrated, preset="topic_drill", paper_title=title)


def _finalize_composed_paper(
    rows: Sequence[sqlite3.Row],
    *,
    preset: str,
    paper_title: str,
    override_scores: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Serialize composed rows and compute accurate total_score & difficulty distribution."""
    composed: List[Dict[str, Any]] = []
    for idx, r in enumerate(rows, 1):
        ov_score = override_scores[idx - 1] if (override_scores and idx <= len(override_scores)) else None
        composed.append(serialize_question(r, exam_index=idx, override_score=ov_score))

    total_score, diff_counts = summarize_serialized_questions(composed)

    return {
        "paper_title": paper_title,
        "preset": preset,
        "total_questions": len(composed),
        "total_score": total_score,
        "difficulty_distribution": diff_counts,
        "questions": composed,
    }


def compose_paper(
    conn: sqlite3.Connection,
    params: Optional[Dict[str, Any]] = None,
    *,
    schema_info: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Compose an exam paper according to the requested preset and parameters.
    Raises BadRequestError for invalid parameters, NotFoundError when no matching data exists.
    """
    payload = params if params is not None else {}
    if not isinstance(payload, dict):
        raise BadRequestError("Compose parameters must be a JSON object")

    preset = _parse_optional_str(payload, "preset", default="new_gaokao_standard")
    if preset not in VALID_PRESETS:
        raise BadRequestError(f"Unsupported preset: {preset}")

    seed = _parse_optional_int(payload, "seed", default=None)
    rng = random.Random(seed) if seed is not None else random.Random()
    schema = schema_info if schema_info is not None else get_schema_info(conn)

    if preset == "new_gaokao_standard":
        return _compose_new_gaokao_standard(conn, payload, rng, schema)
    if preset == "timed_objective":
        return _compose_timed_objective(conn, payload, rng, schema)
    if preset == "high_order_focus":
        return _compose_high_order_focus(conn, payload, rng, schema)
    if preset == "full_paper":
        return _compose_full_paper(conn, payload, schema)
    return _compose_topic_drill(conn, payload, rng, schema)

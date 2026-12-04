#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
scripts/pipeline/sqlite_analytics.py
Stage 3 ETL: Atomic SQLite database builder (journal_mode=DELETE, 5 indexes,
FTS5 unicode61) and single-pass deterministic catalog/analytics JSON builder.
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
WORKSPACE = ROOT_DIR

from gaokao_core.repository import CANONICAL_QUESTION_TYPES

from .overrides import load_json_override

BASE_OVERRIDES_DIR = WORKSPACE / "data_overrides" / "base"
BUILD_DATE_DETERMINISTIC = "2026-12-03"


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.stem}_", suffix=".tmp", dir=str(target.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_f:
            tmp_f.write(content)
        os.chmod(tmp_path, 0o644)
        os.replace(str(tmp_path), str(target))
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise


def stage3_write_sqlite(db_path: Path, papers: list[dict[str, Any]], questions: list[dict[str, Any]]) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # Build atomically in sibling temp file then replace
    tmp_fd, tmp_name = tempfile.mkstemp(prefix=".gaokao_build_", suffix=".db", dir=str(db_path.parent))
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)

    conn: sqlite3.Connection | None = None
    try:
        try:
            conn = sqlite3.connect(str(tmp_path))
            conn.execute("PRAGMA journal_mode = DELETE")
            conn.execute("PRAGMA synchronous = NORMAL")
            conn.execute("PRAGMA foreign_keys = ON")

            conn.executescript(
                """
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
                    question_type TEXT NOT NULL,
                    section_tag TEXT NOT NULL,
                    has_solution_image INTEGER NOT NULL,
                    FOREIGN KEY (paper_id) REFERENCES papers (paper_id)
                );
                """
            )

            # Deterministic insert order
            papers_sorted = sorted(papers, key=lambda p: (p["year"], p["paper_id"]))
            conn.executemany(
                """
                INSERT INTO papers (
                    paper_id, year, province, paper_name, track, paper_type,
                    file_path, total_questions, total_score
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        p["paper_id"], p["year"], p["province"], p["paper_name"],
                        p["track"], p["paper_type"], p["file_path"],
                        p["total_questions"], p["total_score"],
                    )
                    for p in papers_sorted
                ],
            )

            questions_sorted = sorted(questions, key=lambda q: (q["year"], q["paper_id"], q["question_number"]))
            conn.executemany(
                """
                INSERT INTO questions (
                    uid, paper_id, year, province, paper_name, track, paper_type,
                    section, question_number, body, options_json, answer, solution,
                    images_json, has_image, primary_category, subtags_json,
                    methods_json, difficulty, score, adaptation_json,
                    question_type, section_tag, has_solution_image
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        q["uid"], q["paper_id"], q["year"], q["province"], q["paper_name"],
                        q["track"], q["paper_type"], q["section"], q["question_number"],
                        q["body"], json.dumps(q["options"], ensure_ascii=False),
                        q["answer"], q["solution"],
                        json.dumps(q["images"], ensure_ascii=False), q["has_image"],
                        q["primary_category"], json.dumps(q["subtags"], ensure_ascii=False),
                        json.dumps(q["methods"], ensure_ascii=False), q["difficulty"],
                        q["score"], json.dumps(q["adaptation"], ensure_ascii=False),
                        q["question_type"], q["section_tag"], q["has_solution_image"],
                    )
                    for q in questions_sorted
                ],
            )

            # Required indexes + FTS5
            conn.executescript(
                """
                CREATE INDEX idx_questions_paper_num ON questions(paper_id, question_number);
                CREATE INDEX idx_questions_filter ON questions(year, track, primary_category, difficulty);
                CREATE INDEX idx_questions_section ON questions(section, question_type);
                CREATE INDEX idx_questions_province ON questions(province);
                CREATE INDEX idx_papers_year_prov ON papers(year DESC, province);

                CREATE VIRTUAL TABLE questions_fts USING fts5(
                    uid UNINDEXED,
                    paper_name,
                    body,
                    answer,
                    solution,
                    subtags_json,
                    content='questions',
                    content_rowid='rowid',
                    tokenize='unicode61'
                );

                INSERT INTO questions_fts(questions_fts) VALUES('rebuild');
                """
            )

            conn.commit()
            conn.execute("PRAGMA optimize")
            conn.execute("VACUUM")
            conn.execute("PRAGMA journal_mode = DELETE")
        finally:
            if conn is not None:
                conn.close()
                conn = None

        os.chmod(tmp_path, 0o644)
        os.replace(str(tmp_path), str(db_path))
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def generate_analytics_and_catalog_from_db(
    db_path: Path,
    catalog_path: Path,
    analysis_path: Path,
    *,
    base_overrides_dir: Path | None = None,
    build_date: str = BUILD_DATE_DETERMINISTIC,
) -> None:
    """
    Generate both question_bank/catalog.json and analysis/gaokao_analysis_data.json
    100% deterministically from SQLite DB + data_overrides/base/analysis_editorial.json.

    Uses a single scan over `papers` and a single streaming scan over lightweight
    metadata columns of `questions` to avoid redundant full-table scans.
    """
    base_dir = base_overrides_dir if base_overrides_dir is not None else BASE_OVERRIDES_DIR

    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        cur = conn.cursor()

        # Check whether question_type column exists (for backward compat if run via wrapper on older DB)
        q_cols = {r[1] for r in cur.execute("PRAGMA table_info(questions)").fetchall()}
        has_qtype = "question_type" in q_cols

        # Single scan over papers (ordered deterministically for catalog.json)
        papers_rows = cur.execute(
            """
            SELECT paper_id, year, province, paper_name, track, paper_type, file_path, total_questions, total_score
            FROM papers
            ORDER BY year ASC, paper_id ASC
            """
        ).fetchall()

        total_papers = len(papers_rows)
        prov_paper_cnt: Counter[str] = Counter()
        track_cnt: Counter[str] = Counter()
        all_paper_ids: list[str] = []
        new_gaokao_ids: list[str] = []
        recent_all_ids: list[str] = []
        papers_summary: list[dict[str, Any]] = []

        for pid, yr, prov, pname, trk, ptype, fpath, tq, ts in papers_rows:
            prov_paper_cnt[prov] += 1
            track_cnt[trk] += 1
            all_paper_ids.append(pid)
            if yr >= 2020:
                recent_all_ids.append(pid)
                if trk == "新高考":
                    new_gaokao_ids.append(pid)
            papers_summary.append({
                "paper_id": pid,
                "year": yr,
                "province": prov,
                "paper_name": pname,
                "track": trk,
                "paper_type": ptype,
                "rel_path": fpath,
                "total_questions": tq,
                "total_score": ts,
            })

        provinces = [k for k, _ in sorted(prov_paper_cnt.items(), key=lambda kv: (-kv[1], kv[0]))]
        tracks = [k for k, _ in sorted(track_cnt.items(), key=lambda kv: (-kv[1], kv[0]))]

        # Single streaming scan over lightweight metadata columns of questions
        total_questions = 0
        years_set: set[int] = set()
        cat_cnt: Counter[str] = Counter()
        sec_cnt: Counter[str] = Counter()
        diff_cnt: Counter[str] = Counter()
        qtype_cnt: Counter[str] = Counter()

        yr_totals: Counter[int] = Counter()
        yr_cats: defaultdict[int, Counter[str]] = defaultdict(Counter)
        yr_secs: defaultdict[int, Counter[str]] = defaultdict(Counter)
        yr_diffs: defaultdict[int, Counter[str]] = defaultdict(Counter)

        cat_diffs_all: defaultdict[str, Counter[str]] = defaultdict(Counter)
        cat_yrs_all: defaultdict[str, Counter[int]] = defaultdict(Counter)
        cat_subtags_all: defaultdict[str, Counter[str]] = defaultdict(Counter)

        prov_q_cnt: Counter[str] = Counter()
        prov_min_year: dict[str, int] = {}
        prov_max_year: dict[str, int] = {}
        prov_cats_cnt: defaultdict[str, Counter[str]] = defaultdict(Counter)

        paper_cat_scores: defaultdict[str, Counter[str]] = defaultdict(Counter)
        subtags_cache: dict[str, tuple[str, ...]] = {}

        q_sql = (
            "SELECT paper_id, year, province, section, primary_category, "
            "difficulty, score, subtags_json"
            + (", question_type" if has_qtype else "")
            + " FROM questions"
        )
        for row in cur.execute(q_sql):
            pid, yr, prov, sec, cat, diff, sc, st_json = row[:8]
            total_questions += 1
            years_set.add(yr)
            cat_cnt[cat] += 1
            sec_cnt[sec] += 1
            diff_cnt[diff] += 1
            if has_qtype:
                qtype_cnt[row[8]] += 1

            yr_totals[yr] += 1
            yr_cats[yr][cat] += 1
            yr_secs[yr][sec] += 1
            yr_diffs[yr][diff] += 1

            cat_diffs_all[cat][diff] += 1
            cat_yrs_all[cat][yr] += 1

            if st_json:
                tags = subtags_cache.get(st_json)
                if tags is None:
                    try:
                        tags = tuple(json.loads(st_json))
                    except (json.JSONDecodeError, TypeError):
                        tags = ()
                    subtags_cache[st_json] = tags
                for tag in tags:
                    cat_subtags_all[cat][tag] += 1

            prov_q_cnt[prov] += 1
            if prov not in prov_min_year or yr < prov_min_year[prov]:
                prov_min_year[prov] = yr
            if prov not in prov_max_year or yr > prov_max_year[prov]:
                prov_max_year[prov] = yr
            prov_cats_cnt[prov][cat] += 1

            paper_cat_scores[pid][cat] += (sc or 0)

    years = sorted(years_set)
    min_year = years[0] if years else 1952
    max_year = years[-1] if years else 2026

    categories_ranked = [k for k, _ in sorted(cat_cnt.items(), key=lambda kv: (-kv[1], kv[0]))]
    sections_ranked = [k for k, _ in sorted(sec_cnt.items(), key=lambda kv: (-kv[1], kv[0]))]
    if has_qtype:
        qtypes_ranked = [k for k, _ in sorted(qtype_cnt.items(), key=lambda kv: (-kv[1], kv[0]))]
    else:
        qtypes_ranked = list(CANONICAL_QUESTION_TYPES)

    # -------------------------------------------------------------------------
    # 1. question_bank/catalog.json
    # -------------------------------------------------------------------------
    catalog_doc = {
        "metadata": {
            "total_papers": total_papers,
            "total_questions": total_questions,
            "years_range": [min_year, max_year],
            "year_count": len(years),
            "years": years,
            "provinces": provinces,
            "tracks": tracks,
            "categories": categories_ranked,
            "sections": sections_ranked,
            "question_types": qtypes_ranked,
        },
        "papers": papers_summary,
    }
    _atomic_write_text(catalog_path, json.dumps(catalog_doc, ensure_ascii=False, indent=2) + "\n")

    # -------------------------------------------------------------------------
    # 2. analysis/gaokao_analysis_data.json
    # -------------------------------------------------------------------------
    editorial_path = base_dir / "analysis_editorial.json"
    editorial = load_json_override(editorial_path, dict) if editorial_path.is_file() else {}

    overview_sections = {k: sec_cnt[k] for k in sections_ranked}
    overview_difficulties = dict(sorted(diff_cnt.items(), key=lambda kv: (-kv[1], kv[0])))
    overview_categories = {k: cat_cnt[k] for k in categories_ranked}

    year_trends = [
        {
            "year": y,
            "total": yr_totals[y],
            "categories": dict(sorted(yr_cats[y].items())),
            "sections": dict(sorted(yr_secs[y].items())),
            "difficulties": dict(sorted(yr_diffs[y].items())),
        }
        for y in years
    ]

    category_deep_dive = []
    for cat in categories_ranked:
        sc = cat_subtags_all[cat]
        # Deterministic sort: count DESC, tag name ASC
        top_st = [[k, v] for k, v in sorted(sc.items(), key=lambda kv: (-kv[1], kv[0]))[:6]]
        category_deep_dive.append({
            "category": cat,
            "total": overview_categories[cat],
            "top_subtags": top_st,
            "difficulties": dict(sorted(cat_diffs_all[cat].items())),
            "year_distribution": {str(y): cnt for y, cnt in sorted(cat_yrs_all[cat].items())},
        })

    province_distribution = [
        {
            "province": prov,
            "total_questions": p_total,
            "paper_count": prov_paper_cnt.get(prov, 0),
            "year_span": f"{prov_min_year[prov]}-{prov_max_year[prov]}",
            "top_categories": [
                c for c, _ in sorted(prov_cats_cnt[prov].items(), key=lambda kv: (-kv[1], kv[0]))[:3]
            ],
        }
        for prov, p_total in sorted(prov_q_cnt.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    def _avg_for(pids: list[str], cat: str) -> float:
        if not pids:
            return 0.0
        return round(sum(paper_cat_scores[pid][cat] for pid in pids) / len(pids), 1)

    freq_templates = {
        "函数与导数": "年年必考 (1~2客观题 + 1大题压轴，新高考均分 {ng}分)",
        "平面解析几何": "年年必考 (1~2客观题 + 1大题压轴，新高考均分 {ng}分)",
        "三角函数与解三角形": "年年必考 (1~2客观题 + 1解答题，新高考均分 {ng}分，全库历史 {hist}分)",
        "立体几何与空间向量": "年年必考 (1~2客观题 + 1解答题，新高考均分 {ng}分)",
        "概率与统计": "年年必考 (1客观题 + 1大题必考，新高考均分 {ng}分)",
        "数列": "常考主干 (客观题或解答题，新高考均分 {ng}分)",
    }

    raw_pillars = editorial.get("core_pillars")
    if raw_pillars is None:
        raw_pillars = []
    elif not isinstance(raw_pillars, list):
        raise ValueError(f"Invalid 'core_pillars' in {editorial_path}: expected list")
    core_pillars = json.loads(json.dumps(raw_pillars))
    for pillar in core_pillars:
        if not isinstance(pillar, dict):
            continue
        cat = pillar.get("category", "")
        if cat:
            ng_avg = _avg_for(new_gaokao_ids, cat)
            all_2020_avg = _avg_for(recent_all_ids, cat)
            hist_avg = _avg_for(all_paper_ids, cat)
            pillar["avg_score"] = ng_avg
            pillar["all_2020_2026_avg_score"] = all_2020_avg
            pillar["historical_avg"] = hist_avg
            if cat in freq_templates:
                pillar["frequency"] = freq_templates[cat].format(ng=ng_avg, hist=hist_avg)
    # Sort core_pillars by New Gaokao avg_score descending for honest ranking
    core_pillars.sort(key=lambda x: (-float(x.get("avg_score", 0)), x.get("category", "")))

    core_pillars_meta = {
        "source": f"基于 2020-2026 年新高考卷（track='新高考'，共 {len(new_gaokao_ids)} 套）、2020-2026 全部试卷（共 {len(recent_all_ids)} 套）及全库（共 {len(all_paper_ids)} 套）实测统计",
        "description": "avg_score 为 track='新高考' 试卷实测均分，all_2020_2026_avg_score 为 2020-2026 年全部试卷均分，historical_avg 为 1952-2026 全库历年总均分",
    }

    analysis_doc = {
        "meta": {
            "generated_at": build_date,
            "total_questions": total_questions,
            "total_papers": total_papers,
            "year_span": f"{min_year} - {max_year} ({max_year - min_year + 1} Years)",
            "year_count": len(years),
        },
        "overview": {
            "sections": overview_sections,
            "difficulties": overview_difficulties,
            "categories": overview_categories,
        },
        "year_trends": year_trends,
        "category_deep_dive": category_deep_dive,
        "province_distribution": province_distribution,
        "historical_eras": editorial.get("historical_eras", []),
        "score_architecture": editorial.get("score_architecture", {}),
        "new_gaokao_structure": editorial.get("new_gaokao_structure", {}),
        "core_pillars": core_pillars,
        "provincial_profiles": editorial.get("provincial_profiles", {}),
        "audience_guides": editorial.get("audience_guides", {}),
        "future_trends": editorial.get("future_trends", []),
        "core_pillars_meta": core_pillars_meta,
        "provincial_radar_meta": editorial.get("provincial_radar_meta", {}),
    }

    _atomic_write_text(analysis_path, json.dumps(analysis_doc, ensure_ascii=False, indent=2) + "\n")

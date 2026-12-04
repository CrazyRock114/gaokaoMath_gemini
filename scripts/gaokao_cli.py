#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Gaokao Math CLI Tool (1952-2026)
Command-line interface to search, inspect, compose, and export Gaokao math problems.
Built directly on the shared stdlib-only gaokao_core engine (strictly read-only DB).
"""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
from typing import Optional

WORKSPACE = Path(__file__).resolve().parent.parent
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from gaokao_core.composer import VALID_PRESETS, compose_paper
from gaokao_core.db import DB_PATH, get_db, get_schema_info
from gaokao_core.repository import (
    BadRequestError,
    NotFoundError,
    VALID_SORTS,
    find_paper_id,
    get_db_stats,
    get_paper_detail,
    get_question_by_uid,
    list_papers,
    parse_bool_filter,
    search_questions,
)
from gaokao_core.serializer import clean_text_for_markdown, render_paper_markdown


def _positive_int(min_val: int = 1, max_val: Optional[int] = None):
    def _validator(raw: str) -> int:
        try:
            val = int(raw)
        except ValueError as exc:
            raise argparse.ArgumentTypeError(f"Expected integer, got {raw!r}") from exc
        if val < min_val:
            raise argparse.ArgumentTypeError(f"Value must be >= {min_val}, got {val}")
        if max_val is not None and val > max_val:
            raise argparse.ArgumentTypeError(f"Value must be <= {max_val}, got {val}")
        return val

    return _validator


def _write_output_safely(output_path: str, content: str) -> Path:
    """Write text atomically to output_path, rejecting directories and ensuring parent dirs exist."""
    target = Path(output_path).expanduser().resolve()
    if target.exists() and target.is_dir():
        raise BadRequestError(f"Output path is a directory: {target}")
    target.parent.mkdir(parents=True, exist_ok=True)

    fd, tmp_name = tempfile.mkstemp(prefix=".gaokao_out_", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp_f:
            tmp_f.write(content)
        os.chmod(tmp_name, 0o644)
        os.replace(tmp_name, str(target))
    except (OSError, UnicodeError, ValueError):
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target


def _open_cli_db():
    try:
        return closing(get_db())
    except FileNotFoundError as exc:
        raise FileNotFoundError(
            f"Database not found at {DB_PATH}. Please run scripts/build_question_bank.py first."
        ) from exc


def cmd_search(args: argparse.Namespace) -> None:
    if args.year_min > args.year_max:
        raise BadRequestError(
            f"Invalid year range: --year-min ({args.year_min}) cannot be greater than --year-max ({args.year_max})"
        )
    has_image = parse_bool_filter(args.has_image, param_name="--has-image")
    with _open_cli_db() as conn:
        schema = get_schema_info(conn)
        res = search_questions(
            conn,
            year=args.year if args.year else None,
            year_min=args.year_min,
            year_max=args.year_max,
            province=args.province,
            track=args.track,
            section=args.section,
            category=args.category,
            difficulty=args.difficulty,
            has_image=has_image,
            keyword=args.keyword,
            sort=args.sort,
            limit=args.limit,
            offset=args.offset,
            schema_info=schema,
        )

    if args.format == "json":
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    rows = res["questions"]
    print(f"\nFound {res['total']} questions matching criteria (showing {len(rows)}, offset {res['offset']}):")
    print("-" * 75)
    for q in rows:
        body_clean = clean_text_for_markdown(q["body"]).replace("\n", " ")
        snippet = body_clean[:68] + ("..." if len(body_clean) > 68 else "")
        print(
            f"[{q['uid']}] ({q['year']}·{q['province']}·{q['section']}·{q['difficulty']}) [{q['category']}]"
        )
        print(f"  题干: {snippet}")
        if q["answer"]:
            print(f"  答案: {q['answer']}")
        print("-" * 75)


def cmd_info(args: argparse.Namespace) -> None:
    with _open_cli_db() as conn:
        schema = get_schema_info(conn)
        q = get_question_by_uid(conn, args.uid, schema_info=schema)

    if args.format == "json":
        print(json.dumps(q, ensure_ascii=False, indent=2))
        return

    print("=" * 75)
    print(f"试题编号: {q['uid']}")
    print(f"来源试卷: {q['paper_name']} ({q['year']}年 · {q['province']} · {q['track']})")
    print(
        f"题型题号: {q['section']} ({q['question_type']}) 第 {q['question_number']} 题 | "
        f"分值: {q['score']}分 | 难度: {q['difficulty']}"
    )
    print(f"知识模块: {q['category']}")
    print(f"二级标签: {', '.join(q['subtags']) if q['subtags'] else '无'}")
    print(f"思想方法: {', '.join(q['methods']) if q['methods'] else '无'}")
    print("-" * 75)
    print("【题干】:")
    print(clean_text_for_markdown(q["body"]))
    if q["options"]:
        print("\n【选项】:")
        for idx, opt in enumerate(q["options"]):
            print(f"  {chr(65 + idx)}. {clean_text_for_markdown(str(opt))}")
    print("-" * 75)
    if q["answer"]:
        print(f"【参考答案】: {q['answer']}\n")
    if q["solution"]:
        print("【详细推导与解答】:")
        print(clean_text_for_markdown(q["solution"]))
    print("=" * 75)


def cmd_compose(args: argparse.Namespace) -> None:
    params = {
        "preset": args.preset,
        "seed": args.seed,
        "year": args.year,
        "paper_id": args.paper_id,
        "paper_name": args.paper_name,
        "category": args.category,
        "difficulty": args.difficulty,
        "count": args.count,
        "paper_title": args.paper_title,
        "allow_old_syllabus": args.allow_old_syllabus,
    }
    with _open_cli_db() as conn:
        schema = get_schema_info(conn)
        paper_data = compose_paper(conn, params, schema_info=schema)

    if args.format == "json":
        rendered = json.dumps(paper_data, ensure_ascii=False, indent=2) + "\n"
    else:
        rendered = render_paper_markdown(paper_data, with_answers=args.with_answers)

    if args.output:
        written = _write_output_safely(args.output, rendered)
        print(
            f"组卷成功！模式={paper_data['preset']}，共 {paper_data['total_questions']} 题，"
            f"总分 {paper_data['total_score']} 分 -> 已导出到: {written}",
            file=sys.stderr,
        )
    else:
        sys.stdout.write(rendered)


def cmd_stats(args: argparse.Namespace) -> None:
    with _open_cli_db() as conn:
        stats = get_db_stats(conn)

    if args.format == "json":
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return

    print("=" * 64)
    print(f"  高考数学 {stats['min_year']}-{stats['max_year']} 年真题数据库概要")
    print("=" * 64)
    print(
        f"年份范围: {stats['min_year']} 年 ～ {stats['max_year']} 年 "
        f"(历史跨度 {stats['year_span']} 年，含 {stats['active_years']} 个真题年份)"
    )
    print(f"完整试卷: {stats['total_papers']} 套")
    print(f"真题总数: {stats['total_questions']} 道")
    print("\n【知识域题量统计】:")
    for item in stats["categories"]:
        bar = "█" * max(1, int(item["count"] / 150))
        print(f"  {item['category']:<15} : {item['count']:>5} 题  {bar}")
    print("=" * 64)


def cmd_papers(args: argparse.Namespace) -> None:
    with _open_cli_db() as conn:
        res = list_papers(
            conn,
            year=args.year if args.year else None,
            province=args.province,
            track=args.track,
            keyword=args.keyword,
            limit=args.limit,
            offset=args.offset,
            max_limit=1000,
        )

    if args.format == "json":
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    rows = res["papers"]
    print(f"\n找到 {res['total']} 套试卷 (当前显示 {len(rows)} 套，偏移 {args.offset}):")
    print("-" * 75)
    for r in rows:
        print(
            f"[{r['paper_id']}] {r['paper_name']} ({r['year']}年 · {r['province']} · {r['track']}) "
            f"- 共 {r['total_questions']} 题 / {r['total_score']} 分"
        )
    print("-" * 75)
    print("使用 `python3 scripts/gaokao_cli.py paper <paper_id>` 查看整套试卷。")


def cmd_paper(args: argparse.Namespace) -> None:
    with _open_cli_db() as conn:
        schema = get_schema_info(conn)
        paper_id = args.paper_id.strip() if args.paper_id else ""
        if not paper_id:
            if not (args.year or args.province or args.paper_name):
                raise BadRequestError(
                    "请提供试卷编号 paper_id，或提供 --year / --province / --paper-name。"
                    "例如: python3 scripts/gaokao_cli.py paper P-2026-national_paper_1"
                )
            resolved = find_paper_id(
                conn,
                year=args.year if args.year else None,
                province=args.province,
                paper_name=args.paper_name,
            )
            if not resolved:
                raise NotFoundError("找不到匹配的试卷")
            paper_id = resolved

        detail = get_paper_detail(conn, paper_id, schema_info=schema)

    if args.format == "json":
        rendered = json.dumps(detail, ensure_ascii=False, indent=2) + "\n"
        if args.output:
            written = _write_output_safely(args.output, rendered)
            print(f"整套试卷 JSON 已成功导出到: {written}", file=sys.stderr)
        else:
            sys.stdout.write(rendered)
        return

    if args.format == "md" or args.output:
        rendered = render_paper_markdown(detail, with_answers=args.with_answers)
        if args.output:
            written = _write_output_safely(args.output, rendered)
            print(f"整套试卷已成功导出到: {written}", file=sys.stderr)
        else:
            sys.stdout.write(rendered)
        return

    p = detail["paper"]
    questions = detail["questions"]
    print("=" * 75)
    print(f"【试卷】: {p['paper_name']}")
    print(
        f"【年份与省份】: {p['year']}年 · {p['province']} · {p['track']} | "
        f"题量: {detail['total_questions']} 题 | 总分: {detail['total_score']} 分"
    )
    print("=" * 75)

    for idx, q in enumerate(questions, 1):
        print(f"\n【第 {idx} 题】 ({q['score']}分 · {q['section']} · 考查: {q['category']})")
        print(clean_text_for_markdown(q["body"]))
        if q["options"]:
            print("选项:")
            for o_idx, opt in enumerate(q["options"]):
                print(f"  {chr(65 + o_idx)}. {clean_text_for_markdown(str(opt))}")
        if args.with_answers:
            if q["answer"]:
                print(f"答案: {q['answer']}")
            if q["solution"]:
                print(f"解析: {clean_text_for_markdown(q['solution'])}")
        print("-" * 50)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Gaokao Math Question Bank CLI (1952-2026)")
    subparsers = parser.add_subparsers(dest="command", help="Commands")

    # papers list
    p_papers = subparsers.add_parser("papers", help="List exam papers by year/province/track")
    p_papers.add_argument("--year", type=_positive_int(0), default=0, help="Filter by year")
    p_papers.add_argument("--province", type=str, default="", help="Filter by province")
    p_papers.add_argument("--track", type=str, default="", help="Filter by track")
    p_papers.add_argument("--keyword", type=str, default="", help="Filter by paper name keyword")
    p_papers.add_argument("--limit", type=_positive_int(1, 1000), default=20, help="Max results (1..1000)")
    p_papers.add_argument("--offset", type=_positive_int(0), default=0, help="Result offset (>= 0)")
    p_papers.add_argument("--format", choices=("text", "json"), default="text", help="Output format")

    # full paper view / export
    p_paper = subparsers.add_parser("paper", help="View or export a complete exam paper")
    p_paper.add_argument("paper_id", type=str, nargs="?", default="", help="Paper ID e.g. P-2026-national_paper_1")
    p_paper.add_argument("--year", type=_positive_int(0), default=0, help="Year of paper")
    p_paper.add_argument("--province", type=str, default="", help="Province of paper")
    p_paper.add_argument("--paper-name", type=str, default="", help="Paper name keyword")
    p_paper.add_argument("--with-answers", action="store_true", help="Include solutions and answers")
    p_paper.add_argument("--format", choices=("text", "md", "json"), default="text", help="Output format")
    p_paper.add_argument("--output", type=str, default="", help="Export paper to file path")

    # search
    p_search = subparsers.add_parser("search", help="Search questions with filters")
    p_search.add_argument("--year", type=_positive_int(0), default=0, help="Exact year filter")
    p_search.add_argument("--year-min", type=_positive_int(1), default=1952, help="Minimum year")
    p_search.add_argument("--year-max", type=_positive_int(1), default=2026, help="Maximum year")
    p_search.add_argument("--province", type=str, default="", help="Province filter")
    p_search.add_argument("--track", type=str, default="", help="Track filter")
    p_search.add_argument("--category", type=str, default="", help="Primary category filter")
    p_search.add_argument("--difficulty", type=str, default="", help="Difficulty filter (基础/中档/压轴)")
    p_search.add_argument("--section", type=str, default="", help="Section filter (单选题/多选题/填空题/解答题/选考/附加)")
    p_search.add_argument("--keyword", type=str, default="", help="Keyword filter")
    p_search.add_argument("--has-image", type=str, default="", help="Filter by image presence (1/0/true/false)")
    p_search.add_argument("--sort", choices=tuple(VALID_SORTS.keys()), default="year_desc", help="Sort order")
    p_search.add_argument("--limit", type=_positive_int(1, 100), default=10, help="Max results (1..100)")
    p_search.add_argument("--offset", type=_positive_int(0), default=0, help="Result offset (>= 0)")
    p_search.add_argument("--format", choices=("text", "json"), default="text", help="Output format")

    # info
    p_info = subparsers.add_parser("info", help="Inspect a question by UID")
    p_info.add_argument("uid", type=str, help="Question UID, e.g. GK-2026-national_paper_1-01")
    p_info.add_argument("--format", choices=("text", "json"), default="text", help="Output format")

    # compose
    p_comp = subparsers.add_parser("compose", help="Smart compose an exam paper")
    p_comp.add_argument(
        "--preset",
        type=str,
        default="new_gaokao_standard",
        choices=sorted(VALID_PRESETS),
        help="Paper composition preset",
    )
    p_comp.add_argument("--seed", type=int, default=None, help="Random seed for reproducible composition")
    p_comp.add_argument("--year", type=_positive_int(1), default=None, help="Target year (for full_paper or title)")
    p_comp.add_argument("--paper-id", type=str, default="", help="Paper ID for full_paper preset")
    p_comp.add_argument("--paper-name", type=str, default="", help="Paper name for full_paper preset")
    p_comp.add_argument("--category", type=str, default="", help="Knowledge category for topic_drill preset")
    p_comp.add_argument("--difficulty", type=str, default="", help="Difficulty filter for topic_drill preset")
    p_comp.add_argument("--count", type=_positive_int(4, 15), default=8, help="Question count for topic_drill (4..15)")
    p_comp.add_argument("--paper-title", type=str, default="", help="Custom paper title override")
    p_comp.add_argument("--allow-old-syllabus", action="store_true", help="Allow 文科/理科 tracks in modern presets")
    p_comp.add_argument("--with-answers", action="store_true", help="Include answers and full solutions in export")
    p_comp.add_argument("--format", choices=("md", "json"), default="md", help="Output format")
    p_comp.add_argument("--output", type=str, default="", help="Optional output file path (defaults to stdout)")

    # stats
    p_stats = subparsers.add_parser("stats", help="Show database overview statistics")
    p_stats.add_argument("--format", choices=("text", "json"), default="text", help="Output format")

    return parser


def _silence_broken_pipe() -> None:
    """Redirect stdout to /dev/null so Python shutdown flush does not print BrokenPipeError."""
    try:
        devnull_fd = os.open(os.devnull, os.O_WRONLY)
        try:
            os.dup2(devnull_fd, sys.stdout.fileno())
        finally:
            os.close(devnull_fd)
    except (OSError, ValueError, AttributeError):
        pass


def main(argv=None) -> None:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        try:
            parser.print_help()
        except BrokenPipeError:
            _silence_broken_pipe()
        return

    try:
        if args.command == "papers":
            cmd_papers(args)
        elif args.command == "paper":
            cmd_paper(args)
        elif args.command == "search":
            cmd_search(args)
        elif args.command == "info":
            cmd_info(args)
        elif args.command == "compose":
            cmd_compose(args)
        elif args.command == "stats":
            cmd_stats(args)
        else:
            parser.print_help()
    except BrokenPipeError:
        _silence_broken_pipe()
        sys.exit(0)
    except (BadRequestError, NotFoundError, OSError, sqlite3.Error) as exc:
        if getattr(args, "format", None) == "json":
            print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        else:
            print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

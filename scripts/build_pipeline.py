#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
scripts/build_pipeline.py
Authoritative 3-Stage Deterministic ETL Pipeline Orchestrator for GaokaoMath (1952 - 2026).

Decomposed into `scripts/pipeline/`:
- `scripts/pipeline/latex_cleaner.py`: Stage 1 LaTeX parser, KaTeX normalizer, taxonomy & scoring
- `scripts/pipeline/overrides.py`: Stage 2 declarative JSON overlays & subtag invariants
- `scripts/pipeline/sqlite_analytics.py`: Stage 3 atomic SQLite DB & catalog/analysis JSON builder

All public functions and constants remain re-exported on `scripts.build_pipeline`
for 100% backward compatibility with CLI entrypoints and tests.
Supports `--out-dir <dir>` so CI and tests can rebuild into isolated temp dirs
without mutating tracked repository files.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
WORKSPACE = ROOT_DIR

from scripts.pipeline.latex_cleaner import (  # noqa: E402
    CANONICAL_CATEGORIES,
    CANONICAL_QUESTION_TYPES,
    DEFAULT_ALLOWED_SUBTAGS,
    IMG_DIR,
    IMG_REPAINT_DIR,
    KNOWLEDGE_RULES,
    LATEX_CONTENT_DIR,
    LATEX_SOURCE_DIR,
    METHOD_PATTERNS,
    PRIVATE_LATEX_MACROS,
    PROVINCE_KEYWORDS,
    RE_CIRCLED,
    RE_HTML_TAG,
    RE_IMG_PATH,
    RE_IMG_SRC,
    RE_ONLY_CIRCLED,
    _expand_private_latex_macros,
    _parse_multicol_or_multirow,
    _split_unescaped_amp,
    _tokenize_math_segments,
    _wrap_circled_in_math,
    analyze_problem_category,
    build_image_case_map as _build_image_case_map,
    clean_answer_hygiene,
    clean_latex,
    clean_math_segment,
    clean_outer_tabular,
    compute_paper_scores,
    convert_enumerate_depth_aware,
    derive_subtags_for_category,
    determine_paper_type,
    determine_province,
    determine_track,
    evaluate_section_relative_difficulty,
    extract_balanced_env,
    extract_braced_command,
    extract_choices,
    extract_stem_images,
    generate_adaptation_guide,
    infer_question_type,
    infer_section_tag,
    is_escaped,
    normalize_image_paths_in_text,
    normalize_math_and_images,
    parse_balanced_braces,
    parse_single_tex,
    resolve_image_path,
    split_math_segments,
    stage1_parse_corpus as _stage1_parse_corpus,
    strip_html_for_taxonomy,
    strip_tex_comments,
    unwrap_macro_arity,
)
from scripts.pipeline.overrides import (  # noqa: E402
    AUDIT_LABELS_DIR,
    BASE_OVERRIDES_DIR,
    ENRICHMENT_DIR,
    _dedup_trailing_answer_line,
    _extract_overrides_mapping,
    _load_allowed_subtags_schema,
    load_json_override,
    stage2_apply_overlays as _stage2_apply_overlays,
)
from scripts.pipeline.sqlite_analytics import (  # noqa: E402
    BUILD_DATE_DETERMINISTIC,
    _atomic_write_text,
    generate_analytics_and_catalog_from_db as _generate_analytics_and_catalog_from_db,
    stage3_write_sqlite,
)


def build_image_case_map() -> dict[str, str]:
    """Map lowercase relative paths under latex_source/ to exact on-disk canonical paths."""
    return _build_image_case_map(
        img_dir=IMG_DIR,
        img_repaint_dir=IMG_REPAINT_DIR,
        latex_source_dir=LATEX_SOURCE_DIR,
    )


def stage1_parse_corpus(img_case_map: dict[str, str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run Stage 1 corpus parsing using module-configured LATEX_CONTENT_DIR."""
    return _stage1_parse_corpus(img_case_map, latex_content_dir=LATEX_CONTENT_DIR)


def stage2_apply_overlays(
    papers: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    img_case_map: dict[str, str],
    skip_enrichment: bool = False,
) -> dict[str, int]:
    """Run Stage 2 declarative overlays using module-configured override directories."""
    return _stage2_apply_overlays(
        papers,
        questions,
        img_case_map,
        skip_enrichment=skip_enrichment,
        base_overrides_dir=BASE_OVERRIDES_DIR,
        audit_labels_dir=AUDIT_LABELS_DIR,
        enrichment_dir=ENRICHMENT_DIR,
    )


def generate_analytics_and_catalog_from_db(db_path: Path, catalog_path: Path, analysis_path: Path) -> None:
    """Regenerate catalog.json and gaokao_analysis_data.json using module-configured directories."""
    _generate_analytics_and_catalog_from_db(
        db_path,
        catalog_path,
        analysis_path,
        base_overrides_dir=BASE_OVERRIDES_DIR,
        build_date=BUILD_DATE_DETERMINISTIC,
    )


def run_pipeline(out_dir: Path, skip_enrichment: bool = False, analytics_only: bool = False) -> dict[str, Any]:
    out_dir = out_dir.resolve()
    db_path = out_dir / "question_bank" / "gaokao_math.db"
    catalog_path = out_dir / "question_bank" / "catalog.json"
    analysis_path = out_dir / "analysis" / "gaokao_analysis_data.json"

    if analytics_only:
        if not db_path.is_file():
            raise FileNotFoundError(f"Database not found for --analytics-only: {db_path}")
        generate_analytics_and_catalog_from_db(db_path, catalog_path, analysis_path)
        print(f"[Stage 3] Regenerated {catalog_path} and {analysis_path} from {db_path}.")
        return {"mode": "analytics_only", "db_path": str(db_path)}

    print("=" * 72)
    print("GaokaoMath Authoritative 3-Stage Deterministic ETL Pipeline")
    print(f"Source:  {LATEX_CONTENT_DIR}")
    print(f"Out dir: {out_dir}")
    print("=" * 72)

    img_case_map = build_image_case_map()
    print(f"[Stage 1] Indexed {len(img_case_map)} disk image assets (case-insensitive map).")

    papers, questions = stage1_parse_corpus(img_case_map)
    print(f"[Stage 1] Parsed {len(papers)} papers, {len(questions)} questions from LaTeX.")

    overlay_stats = stage2_apply_overlays(papers, questions, img_case_map, skip_enrichment=skip_enrichment)
    print(f"[Stage 2] Applied declarative overlays: {overlay_stats}")

    stage3_write_sqlite(db_path, papers, questions)
    print(f"[Stage 3] Built SQLite DB (journal_mode=DELETE + indexes + FTS5): {db_path}")

    generate_analytics_and_catalog_from_db(db_path, catalog_path, analysis_path)
    print(f"[Stage 3] Built catalog JSON:  {catalog_path}")
    print(f"[Stage 3] Built analysis JSON: {analysis_path}")

    with_sol = sum(1 for q in questions if q["solution"].strip())
    with_img = sum(1 for q in questions if q["has_image"])
    with_sol_img = sum(1 for q in questions if q["has_solution_image"])
    diffs = Counter(q["difficulty"] for q in questions)
    print("-" * 72)
    pct = (with_sol / len(questions) * 100) if questions else 0.0
    print(f"Summary: {len(papers)} papers | {len(questions)} questions | solutions={with_sol} ({pct:.2f}%)")
    print(f"Images:  stem/option has_image={with_img} | solution_images={with_sol_img}")
    print(f"Diffs:   {dict(diffs)}")
    print("=" * 72)

    return {
        "papers": len(papers),
        "questions": len(questions),
        "with_solution": with_sol,
        "with_image": with_img,
        "with_solution_image": with_sol_img,
        "overlay_stats": overlay_stats,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Authoritative 3-stage deterministic ETL pipeline for GaokaoMath."
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=WORKSPACE,
        help="Target output root directory (default: repo root). Writes question_bank/ and analysis/ inside it.",
    )
    parser.add_argument(
        "--skip-enrichment",
        action="store_true",
        help="Skip data_overrides/enrichment/*.json (base overrides only).",
    )
    parser.add_argument(
        "--analytics-only",
        action="store_true",
        help="Skip Stage 1-2 and regenerate analysis JSON + catalog JSON from existing SQLite DB in --out-dir.",
    )
    args = parser.parse_args(argv)
    try:
        run_pipeline(args.out_dir, skip_enrichment=args.skip_enrichment, analytics_only=args.analytics_only)
    except (FileNotFoundError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


__all__ = [
    "AUDIT_LABELS_DIR",
    "BASE_OVERRIDES_DIR",
    "BUILD_DATE_DETERMINISTIC",
    "CANONICAL_CATEGORIES",
    "CANONICAL_QUESTION_TYPES",
    "DEFAULT_ALLOWED_SUBTAGS",
    "ENRICHMENT_DIR",
    "IMG_DIR",
    "IMG_REPAINT_DIR",
    "KNOWLEDGE_RULES",
    "LATEX_CONTENT_DIR",
    "LATEX_SOURCE_DIR",
    "METHOD_PATTERNS",
    "PRIVATE_LATEX_MACROS",
    "PROVINCE_KEYWORDS",
    "RE_CIRCLED",
    "RE_HTML_TAG",
    "RE_IMG_PATH",
    "RE_IMG_SRC",
    "RE_ONLY_CIRCLED",
    "ROOT_DIR",
    "WORKSPACE",
    "analyze_problem_category",
    "build_image_case_map",
    "clean_answer_hygiene",
    "clean_latex",
    "clean_math_segment",
    "clean_outer_tabular",
    "compute_paper_scores",
    "convert_enumerate_depth_aware",
    "derive_subtags_for_category",
    "determine_paper_type",
    "determine_province",
    "determine_track",
    "evaluate_section_relative_difficulty",
    "extract_balanced_env",
    "extract_braced_command",
    "extract_choices",
    "extract_stem_images",
    "generate_adaptation_guide",
    "generate_analytics_and_catalog_from_db",
    "infer_question_type",
    "infer_section_tag",
    "is_escaped",
    "load_json_override",
    "main",
    "normalize_image_paths_in_text",
    "normalize_math_and_images",
    "parse_balanced_braces",
    "parse_single_tex",
    "resolve_image_path",
    "run_pipeline",
    "split_math_segments",
    "stage1_parse_corpus",
    "stage2_apply_overlays",
    "stage3_write_sqlite",
    "strip_html_for_taxonomy",
    "strip_tex_comments",
    "unwrap_macro_arity",
]


if __name__ == "__main__":
    raise SystemExit(main())

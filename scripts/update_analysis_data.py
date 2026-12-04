#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
scripts/update_analysis_data.py
Thin compatibility wrapper invoking scripts/build_pipeline.py --analytics-only
to regenerate analysis/gaokao_analysis_data.json and question_bank/catalog.json
directly from question_bank/gaokao_math.db.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

try:
    from scripts.build_pipeline import WORKSPACE, run_pipeline
except ImportError:
    SCRIPTS_DIR = Path(__file__).resolve().parent
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    from build_pipeline import WORKSPACE, run_pipeline  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Regenerate analysis/gaokao_analysis_data.json and question_bank/catalog.json "
            "directly from question_bank/gaokao_math.db."
        )
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=WORKSPACE,
        help="Target root directory containing question_bank/gaokao_math.db (default: repo root).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    out_dir = args.out_dir.resolve()
    db_path = out_dir / "question_bank" / "gaokao_math.db"
    if not db_path.is_file():
        print(f"Error: Database not found at {db_path}", file=sys.stderr)
        return 1
    try:
        run_pipeline(out_dir, analytics_only=True)
    except (FileNotFoundError, ValueError, OSError, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

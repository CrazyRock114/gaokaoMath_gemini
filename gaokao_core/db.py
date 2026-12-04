#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Read-only SQLite connection management and schema introspection for GaokaoMath.
Uses URI mode (?mode=ro&immutable=1) with zero read-write fallback.
"""

from contextlib import closing
from pathlib import Path
import sqlite3
import threading
from typing import Any, Dict, Optional, Union

WORKSPACE = Path(__file__).resolve().parent.parent
DB_PATH = WORKSPACE / "question_bank" / "gaokao_math.db"
PUBLIC_DIR = WORKSPACE / "public"
ANALYSIS_JSON = WORKSPACE / "analysis" / "gaokao_analysis_data.json"
CATALOG_JSON = WORKSPACE / "question_bank" / "catalog.json"
IMG_DIR = WORKSPACE / "latex_source" / "img"
IMG_REPAINT_DIR = WORKSPACE / "latex_source" / "img_repaint"

_SCHEMA_LOCK = threading.Lock()
_SCHEMA_CACHE: Dict[tuple, Dict[str, Any]] = {}


def resolve_db_path(db_path: Optional[Union[str, Path]] = None) -> Path:
    """Resolve and validate the database file path."""
    target = Path(db_path) if db_path is not None else DB_PATH
    return target.resolve()


def get_db(db_path: Optional[Union[str, Path]] = None) -> sqlite3.Connection:
    """
    Open the SQLite database strictly read-only in immutable mode.
    Callers MUST close connections via contextlib.closing(get_db()).
    Never falls back to read-write mode (prevents empty DB creation or RO-FS errors).
    """
    resolved = resolve_db_path(db_path)
    if not resolved.is_file():
        raise FileNotFoundError("Question bank database not found")

    uri = resolved.as_uri() + "?mode=ro&immutable=1"
    conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    conn.row_factory = sqlite3.Row
    return conn


def _detect_main_db_file(conn: sqlite3.Connection) -> Optional[Path]:
    """Inspect PRAGMA database_list to determine the actual file path attached to 'main'."""
    with closing(conn.cursor()) as cur:
        cur.execute("PRAGMA database_list")
        for row in cur.fetchall():
            if isinstance(row, sqlite3.Row):
                name = row["name"]
                db_file = row["file"]
            else:
                name = row[1]
                db_file = row[2]
            if name == "main":
                if db_file:
                    return Path(db_file).resolve()
                return None
    return None


def _compute_schema_info(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Introspect SQLite schema capabilities from an open connection."""
    with closing(conn.cursor()) as cur:
        cur.execute(
            "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name IN ('questions_fts', 'questions', 'papers')"
        )
        table_sql = {row[0]: (row[1] or "") for row in cur.fetchall()}

        fts_sql = table_sql.get("questions_fts", "")
        has_fts = "questions_fts" in table_sql
        fts_tokenizer = "none"
        if has_fts:
            lower_sql = fts_sql.lower()
            if "trigram" in lower_sql:
                fts_tokenizer = "trigram"
            elif "unicode61" in lower_sql:
                fts_tokenizer = "unicode61"
            else:
                fts_tokenizer = "default"

        cur.execute("PRAGMA table_info(questions)")
        question_columns = frozenset(
            (row["name"] if isinstance(row, sqlite3.Row) else row[1])
            for row in cur.fetchall()
        )

    return {
        "has_fts": has_fts,
        "fts_tokenizer": fts_tokenizer,
        "question_columns": question_columns,
        "has_question_type": "question_type" in question_columns,
        "has_section_tag": "section_tag" in question_columns,
    }


def get_schema_info(
    conn: sqlite3.Connection,
    db_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Inspect and cache database schema capabilities (e.g., questions_fts virtual table,
    optional question_type / section_tag columns) keyed by file mtime_ns and size.
    Skips file-stat caching for :memory:, empty-file, or unbacked databases.
    """
    resolved = resolve_db_path(db_path) if db_path is not None else _detect_main_db_file(conn)

    cache_key: Optional[tuple] = None
    if resolved is not None:
        try:
            st = resolved.stat()
            if st.st_size > 0:
                cache_key = (str(resolved), st.st_mtime_ns, st.st_size)
        except OSError:
            cache_key = None

    if cache_key is not None:
        with _SCHEMA_LOCK:
            cached = _SCHEMA_CACHE.get(cache_key)
            if cached is not None:
                return cached

    info = _compute_schema_info(conn)

    if cache_key is not None:
        with _SCHEMA_LOCK:
            existing = _SCHEMA_CACHE.get(cache_key)
            if existing is not None:
                return existing
            while len(_SCHEMA_CACHE) >= 16:
                _SCHEMA_CACHE.pop(next(iter(_SCHEMA_CACHE)))
            _SCHEMA_CACHE[cache_key] = info

    return info

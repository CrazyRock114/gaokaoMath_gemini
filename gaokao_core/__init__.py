#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Shared core library for GaokaoMath (1952-2026).
Stdlib-only database access, serialization, repository queries, and paper composition
shared between server.py, api/index.py, and scripts/gaokao_cli.py.
"""

from gaokao_core.db import (
    WORKSPACE,
    DB_PATH,
    PUBLIC_DIR,
    ANALYSIS_JSON,
    CATALOG_JSON,
    IMG_DIR,
    IMG_REPAINT_DIR,
    get_db,
    get_schema_info,
)
from gaokao_core.serializer import (
    infer_question_type,
    infer_section_tag,
    normalize_body_fingerprint,
    serialize_question,
    serialize_paper,
    format_blockquote,
    clean_text_for_markdown,
    render_paper_markdown,
)
from gaokao_core.repository import (
    BadRequestError,
    NotFoundError,
    VALID_SORTS,
    get_health,
    get_db_stats,
    get_catalog_metadata_from_db,
    list_papers,
    find_paper_id,
    get_paper_detail,
    search_questions,
    get_question_by_uid,
    get_similar_question,
)
from gaokao_core.composer import (
    VALID_PRESETS,
    compose_paper,
)

__all__ = [
    "WORKSPACE",
    "DB_PATH",
    "PUBLIC_DIR",
    "ANALYSIS_JSON",
    "CATALOG_JSON",
    "IMG_DIR",
    "IMG_REPAINT_DIR",
    "get_db",
    "get_schema_info",
    "infer_question_type",
    "infer_section_tag",
    "normalize_body_fingerprint",
    "serialize_question",
    "serialize_paper",
    "format_blockquote",
    "clean_text_for_markdown",
    "render_paper_markdown",
    "BadRequestError",
    "NotFoundError",
    "VALID_SORTS",
    "get_health",
    "get_db_stats",
    "get_catalog_metadata_from_db",
    "list_papers",
    "find_paper_id",
    "get_paper_detail",
    "search_questions",
    "get_question_by_uid",
    "get_similar_question",
    "VALID_PRESETS",
    "compose_paper",
]

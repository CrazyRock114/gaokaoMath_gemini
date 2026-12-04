#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Hardened Gaokao Math Question Bank Server (1952-2026)
Provides RESTful APIs for question search, smart paper composition, similar-question
replacement, analytics queries, and hardened local static asset serving from public/.
"""

import argparse
from contextlib import closing
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import socket
import sys
import threading
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

WORKSPACE = Path(__file__).resolve().parent
if str(WORKSPACE) not in sys.path:
    sys.path.insert(0, str(WORKSPACE))

from gaokao_core.composer import compose_paper
from gaokao_core.db import (
    ANALYSIS_JSON,
    CATALOG_JSON,
    DB_PATH,
    IMG_DIR,
    IMG_REPAINT_DIR,
    PUBLIC_DIR,
    get_db,
    get_schema_info,
)
from gaokao_core.repository import (
    BadRequestError,
    NotFoundError,
    get_catalog_metadata_from_db,
    get_health,
    get_paper_detail,
    get_question_by_uid,
    get_similar_question,
    list_papers,
    parse_bool_filter,
    parse_optional_int,
    search_questions,
)

# Register reliable MIME types across platforms
mimetypes.init()
for _ext, _ctype in (
    (".js", "application/javascript"),
    (".mjs", "application/javascript"),
    (".css", "text/css"),
    (".svg", "image/svg+xml"),
    (".webp", "image/webp"),
    (".ico", "image/x-icon"),
    (".woff2", "font/woff2"),
    (".woff", "font/woff"),
    (".json", "application/json"),
    (".tex", "text/plain"),
    (".md", "text/markdown"),
):
    mimetypes.add_type(_ctype, _ext)

MAX_POST_BODY_BYTES = 65536
FILE_STREAM_CHUNK_BYTES = 65536
DEFAULT_SOCKET_TIMEOUT = 15
CDN_BASE_URL = "https://cdn.jsdelivr.net/gh/CrazyRock114/gaokaoMath_gemini@main/latex_source"

# Single authoritative API route registry:
# route_key -> (allowed_methods, handler_method_name, accepts_query_dict)
_API_ROUTE_SPECS: Dict[str, Tuple[frozenset, str, bool]] = {
    "health": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_health", False),
    "stats": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_stats", False),
    "analysis": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_stats", False),
    "catalog": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_catalog", False),
    "papers": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_papers", True),
    "paper": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_paper_detail", True),
    "paper_detail": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_paper_detail", True),
    "questions": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_questions", True),
    "question": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_single_question", True),
    "question/similar": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_similar_question", True),
    "similar": (frozenset({"GET", "HEAD", "OPTIONS"}), "handle_api_similar_question", True),
    "compose": (frozenset({"POST", "OPTIONS"}), "handle_api_compose", False),
}

ALLOWED_API_ROUTES = frozenset(_API_ROUTE_SPECS.keys())

_VERCEL_ENTRYPOINT_PATHS = frozenset({"/api/index.py", "/api/index", "/api"})


def _build_case_map(base_dir: Path) -> Dict[str, str]:
    """Build case-insensitive lookup table (lowercase POSIX relpath -> canonical relpath)."""
    case_map: Dict[str, str] = {}
    if not base_dir.is_dir():
        return case_map
    base_str = str(base_dir)
    for root, _dirs, files in os.walk(base_str):
        for fname in files:
            full_p = os.path.join(root, fname)
            rel = os.path.relpath(full_p, base_str).replace(os.sep, "/")
            case_map[rel.lower()] = rel
    return case_map


_IMAGE_CASE_MAP_LOCK = threading.Lock()
_image_case_map: Optional[Dict[str, str]] = None
_image_repaint_case_map: Optional[Dict[str, str]] = None


def get_image_case_map() -> Dict[str, str]:
    """Lazily build and cache the case-insensitive lookup map for IMG_DIR."""
    global _image_case_map
    cached = _image_case_map
    if cached is not None:
        return cached
    with _IMAGE_CASE_MAP_LOCK:
        if _image_case_map is None:
            _image_case_map = _build_case_map(IMG_DIR)
        return _image_case_map


def get_image_repaint_case_map() -> Dict[str, str]:
    """Lazily build and cache the case-insensitive lookup map for IMG_REPAINT_DIR."""
    global _image_repaint_case_map
    cached = _image_repaint_case_map
    if cached is not None:
        return cached
    with _IMAGE_CASE_MAP_LOCK:
        if _image_repaint_case_map is None:
            _image_repaint_case_map = _build_case_map(IMG_REPAINT_DIR)
        return _image_repaint_case_map


def __getattr__(name: str) -> Any:
    if name == "IMAGE_CASE_MAP":
        return get_image_case_map()
    if name == "IMAGE_REPAINT_CASE_MAP":
        return get_image_repaint_case_map()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# Thread-safe in-memory JSON payload caches keyed by file mtime_ns + size
_JSON_CACHE_LOCK = threading.Lock()
_JSON_CACHE: Dict[str, Tuple[tuple, bytes, str]] = {}


def _stat_key(path: Path) -> Tuple[int, int]:
    st = path.stat()
    return (st.st_mtime_ns, st.st_size)


def _compute_etag(payload: bytes) -> str:
    return f'"{hashlib.sha256(payload).hexdigest()[:16]}"'


def _etag_matches(if_none_match: Optional[str], current_etag: str) -> bool:
    """RFC 9110 weak-comparison check for If-None-Match header."""
    if not if_none_match:
        return False
    norm_current = current_etag.strip()
    if norm_current.startswith("W/"):
        norm_current = norm_current[2:].strip()

    for raw_tag in if_none_match.split(","):
        tag = raw_tag.strip()
        if tag == "*":
            return True
        if tag.startswith("W/"):
            tag = tag[2:].strip()
        if tag == norm_current:
            return True
    return False


def _load_cached_analysis_json() -> Tuple[bytes, str]:
    """Load and cache analysis/gaokao_analysis_data.json keyed by mtime_ns."""
    if not ANALYSIS_JSON.is_file():
        raise NotFoundError("Analysis data not found")
    key = _stat_key(ANALYSIS_JSON)
    with _JSON_CACHE_LOCK:
        cached = _JSON_CACHE.get("analysis")
        if cached and cached[0] == key:
            return cached[1], cached[2]

    with open(ANALYSIS_JSON, "r", encoding="utf-8") as f:
        data = json.load(f)
    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    etag = _compute_etag(body)

    with _JSON_CACHE_LOCK:
        _JSON_CACHE["analysis"] = (key, body, etag)
    return body, etag


def _load_cached_catalog_json() -> Tuple[bytes, str]:
    """
    Load and cache question_bank/catalog.json keyed by (catalog_mtime_ns, db_mtime_ns).
    Dynamically enriches metadata from SQLite if tracks/sections/question_types/years
    or any DB provinces/categories are missing.
    """
    cat_key = _stat_key(CATALOG_JSON) if CATALOG_JSON.is_file() else (0, 0)
    db_key = _stat_key(DB_PATH) if DB_PATH.is_file() else (0, 0)
    cache_key = (cat_key, db_key)

    with _JSON_CACHE_LOCK:
        cached = _JSON_CACHE.get("catalog")
        if cached and cached[0] == cache_key:
            return cached[1], cached[2]

    if CATALOG_JSON.is_file():
        with open(CATALOG_JSON, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            data = {}
    else:
        data = {}

    existing_meta = data.get("metadata") if isinstance(data.get("metadata"), dict) else {}
    with closing(get_db()) as conn:
        enriched_meta = get_catalog_metadata_from_db(conn, existing_meta)
        data["metadata"] = enriched_meta
        if "papers" not in data or not isinstance(data["papers"], list):
            data["papers"] = list_papers(conn)["papers"]

    body = json.dumps(data, ensure_ascii=False).encode("utf-8")
    etag = _compute_etag(body)

    with _JSON_CACHE_LOCK:
        _JSON_CACHE["catalog"] = (cache_key, body, etag)
    return body, etag


def _validate_decoded_rel_segments(decoded_rel: str, *, allow_leading_slash: bool = False) -> Optional[str]:
    """
    Validate and normalize an already-decoded relative path for static/image routes.
    Rejects null bytes, backslashes, control chars, traversal ('..'), scheme injection,
    and disallowed leading slashes. Returns clean POSIX relative path or None.
    """
    if not decoded_rel or "\x00" in decoded_rel or "\\" in decoded_rel:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in decoded_rel):
        return None
    if not allow_leading_slash and decoded_rel.startswith("/"):
        return None

    cleaned = decoded_rel.lstrip("/") if allow_leading_slash else decoded_rel
    if not cleaned:
        return None

    segments = cleaned.split("/")
    safe_segments: List[str] = []
    for seg in segments:
        if seg in ("", ".", ".."):
            return None
        if ":" in seg:
            return None
        safe_segments.append(seg)
    return "/".join(safe_segments)


def _validate_clean_rel_segments(raw_rel: str, *, allow_leading_slash: bool = False) -> Optional[str]:
    """
    Unquote a URL-encoded relative path ONCE and validate/normalize its segments.
    Rejects null bytes, backslashes, control chars, traversal ('..'), scheme injection,
    and disallowed leading slashes. Returns clean POSIX relative path or None.
    """
    if not raw_rel or "\x00" in raw_rel or "\\" in raw_rel:
        return None
    if not allow_leading_slash and raw_rel.startswith("/"):
        return None

    # Unquote safely once and validate decoded segments
    unquoted = urllib.parse.unquote(raw_rel)
    return _validate_decoded_rel_segments(unquoted, allow_leading_slash=allow_leading_slash)


def resolve_safe_path(
    base_dir: Path,
    raw_rel: str,
    *,
    case_map: Optional[Dict[str, str]] = None,
    allow_leading_slash: bool = False,
) -> Tuple[Optional[Path], bool, Optional[str]]:
    """
    Safely resolve a relative path inside base_dir using os.path.realpath() and
    os.path.commonpath() containment verification.

    Returns: (resolved_file_path, is_directory, canonical_clean_rel)
      - resolved_file_path is a Path iff the target is an existing regular file strictly inside base_dir.
      - is_directory is True if target exists inside base_dir as a directory (must return 404, not redirect).
      - canonical_clean_rel is non-None only when raw_rel passed all path validation checks.
    """
    clean_rel = _validate_clean_rel_segments(raw_rel, allow_leading_slash=allow_leading_slash)
    if clean_rel is None:
        return (None, False, None)

    canonical_rel = case_map.get(clean_rel.lower(), clean_rel) if case_map is not None else clean_rel
    # Re-verify canonical_rel without unquoting a second time
    if _validate_decoded_rel_segments(canonical_rel, allow_leading_slash=False) is None:
        return (None, False, None)

    base_real = os.path.realpath(str(base_dir))
    candidate = os.path.join(base_real, *canonical_rel.split("/"))
    target_real = os.path.realpath(candidate)

    try:
        common = os.path.commonpath([base_real, target_real])
    except ValueError:
        return (None, False, None)

    if common != base_real or target_real == base_real:
        return (None, False, None)

    if os.path.isdir(target_real):
        return (None, True, canonical_rel)
    if os.path.isfile(target_real):
        return (Path(target_real), False, canonical_rel)
    return (None, False, canonical_rel)


def build_safe_cdn_redirect_url(subdir: str, clean_rel: str) -> Optional[str]:
    """
    Construct a validated jsDelivr redirect URL for missing local images.
    Expects an already-decoded clean_rel (never double-unquotes) and rejects
    any traversal, '@', scheme injection, query/fragment injection, '%', or control chars.
    """
    validated = _validate_decoded_rel_segments(clean_rel, allow_leading_slash=False)
    if not validated:
        return None
    segments = validated.split("/")
    quoted_segments: List[str] = []
    for seg in segments:
        if any(bad in seg for bad in ("@", "?", "#", "\\", "\x00", "%")):
            return None
        quoted_segments.append(urllib.parse.quote(seg, safe="-_.~"))
    return f"{CDN_BASE_URL}/{subdir}/{'/'.join(quoted_segments)}"


def _guess_content_type(file_path: Path) -> str:
    ctype, _enc = mimetypes.guess_type(str(file_path))
    if not ctype:
        ctype = "application/octet-stream"
    if ctype.startswith("text/") or ctype in ("application/javascript", "application/json"):
        if "charset=" not in ctype:
            ctype = f"{ctype}; charset=utf-8"
    return ctype


def _parse_int_param(
    query: Dict[str, List[str]],
    name: str,
    *,
    default: Optional[int] = None,
    ignore_tokens: Tuple[str, ...] = (),
) -> Optional[int]:
    """Parse an integer query parameter strictly via shared repository bounds validator."""
    values = query.get(name)
    if not values:
        return default
    return parse_optional_int(str(values[0]), name, default=default, ignore_tokens=ignore_tokens)


class GaokaoAPIHandler(BaseHTTPRequestHandler):
    """
    API-only HTTP request handler (used directly by Vercel api/index.py and subclassed
    by GaokaoMathHandler for local static serving).
    Exposes ZERO static file routes and ignores client-spoofable routing headers.
    """

    timeout = DEFAULT_SOCKET_TIMEOUT
    protocol_version = "HTTP/1.1"
    _allow_root_route_param = True

    def _resolve_request(self) -> Tuple[str, Dict[str, List[str]], bool]:
        """
        Parse ONLY self.path (never trusting X-Matched-Path / X-Forwarded-Uri).
        Honors ?__route__= ONLY via explicit allowlist on Vercel API entrypoints,
        merging all query parameters cleanly without dropping any.

        Returns: (resolved_path, merged_query, route_rejected)
        """
        parsed = urllib.parse.urlsplit(self.path)
        raw_path = parsed.path or "/"
        query = urllib.parse.parse_qs(parsed.query, keep_blank_values=False)

        is_entrypoint = raw_path in _VERCEL_ENTRYPOINT_PATHS or (
            self._allow_root_route_param and raw_path == "/" and ("__route__" in query or "route" in query)
        )
        if is_entrypoint:
            route_raw = ""
            if "__route__" in query and query["__route__"]:
                route_raw = query["__route__"][0]
            elif "route" in query and query["route"]:
                route_raw = query["route"][0]

            if not route_raw:
                return (raw_path, query, True)

            # Merge any embedded query params if proxy concatenated ? inside __route__
            if "?" in route_raw:
                route_part, extra_qs = route_raw.split("?", 1)
                extra_params = urllib.parse.parse_qs(extra_qs, keep_blank_values=False)
                for k, vals in extra_params.items():
                    if k not in query:
                        query[k] = vals
                    else:
                        query[k].extend(vals)
            else:
                route_part = route_raw

            route_clean = urllib.parse.unquote(route_part).strip().strip("/")
            if route_clean not in ALLOWED_API_ROUTES:
                return (f"/api/{route_clean}", query, True)
            return (f"/api/{route_clean}", query, False)

        # Normalize trailing slash on /api/* paths
        if raw_path.startswith("/api/") and len(raw_path) > 5 and raw_path.endswith("/"):
            raw_path = raw_path.rstrip("/")

        return (raw_path, query, False)

    def _send_security_headers(self, *, is_api: bool) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        if is_api:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, HEAD, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, If-None-Match")

    def _write_body_if_allowed(self, body: bytes) -> None:
        """Obey RFC 9110: HEAD responses MUST transmit 0 body bytes."""
        if self.command != "HEAD" and body:
            self.wfile.write(body)

    def send_json(
        self,
        data: Any,
        status: int = 200,
        *,
        extra_headers: Optional[Dict[str, str]] = None,
        is_api: bool = True,
    ) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(status)
            self._send_security_headers(is_api=is_api)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            self._write_body_if_allowed(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def send_cached_json(self, body: bytes, etag: str, *, max_age: int = 300) -> None:
        try:
            if _etag_matches(self.headers.get("If-None-Match"), etag):
                self.send_response(304)
                self._send_security_headers(is_api=True)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", f"public, max-age={max_age}")
                self.end_headers()
                return

            self.send_response(200)
            self._send_security_headers(is_api=True)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("ETag", etag)
            self.send_header("Cache-Control", f"public, max-age={max_age}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self._write_body_if_allowed(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def send_plain_error(self, status: int, message: str, *, is_api: bool = False) -> None:
        if is_api:
            self.send_json({"error": message}, status=status, is_api=True)
            return
        body = (message + "\n").encode("utf-8")
        try:
            self.send_response(status)
            self._send_security_headers(is_api=False)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self._write_body_if_allowed(body)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def do_OPTIONS(self) -> None:
        path, _query, route_rejected = self._resolve_request()
        route_key = path[5:] if path.startswith("/api/") else ""
        spec = _API_ROUTE_SPECS.get(route_key)
        if not route_rejected and spec is not None and "OPTIONS" in spec[0]:
            try:
                self.send_response(200)
                self._send_security_headers(is_api=True)
                self.send_header("Content-Length", "0")
                self.end_headers()
            except (BrokenPipeError, ConnectionResetError):
                self.close_connection = True
            return
        self.send_plain_error(405, "Method not allowed", is_api=False)

    def do_HEAD(self) -> None:
        self._handle_get_or_head()

    def do_GET(self) -> None:
        self._handle_get_or_head()

    def _handle_get_or_head(self) -> None:
        path, query, route_rejected = self._resolve_request()
        if route_rejected:
            self.send_json({"error": "Not found"}, status=404, is_api=True)
            return

        if path.startswith("/api/"):
            self._dispatch_api_get(path, query)
            return

        self._handle_non_api_get(path)

    def _handle_non_api_get(self, path: str) -> None:
        """API-only handler rejects all non-API paths cleanly with 404."""
        self.send_json({"error": "Not found"}, status=404, is_api=False)

    def _run_api_endpoint(self, path: str, action: Any) -> None:
        """Execute an API endpoint handler with uniform error-to-JSON translation."""
        try:
            action()
        except _PayloadTooLargeError as exc:
            self.close_connection = True
            self.send_json({"error": str(exc)}, status=413)
        except BadRequestError as exc:
            self.send_json({"error": str(exc)}, status=400)
        except NotFoundError as exc:
            self.send_json({"error": str(exc)}, status=404)
        except FileNotFoundError:
            self.send_json({"error": "Service data unavailable"}, status=503)
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except Exception as exc:
            self.log_error("API %s error on %s: %s", self.command, path, type(exc).__name__)
            self.send_json({"error": "Internal server error"}, status=500)

    def _dispatch_api_get(self, path: str, query: Dict[str, List[str]]) -> None:
        route_key = path[5:] if path.startswith("/api/") else ""
        spec = _API_ROUTE_SPECS.get(route_key)
        if spec is None or "GET" not in spec[0]:
            self.send_json({"error": "API route not found"}, status=404)
            return
        handler_fn = getattr(self, spec[1])
        if spec[2]:
            self._run_api_endpoint(path, lambda: handler_fn(query))
        else:
            self._run_api_endpoint(path, handler_fn)

    def do_POST(self) -> None:
        path, _query, route_rejected = self._resolve_request()
        route_key = path[5:] if path.startswith("/api/") else ""
        spec = _API_ROUTE_SPECS.get(route_key)
        if route_rejected or spec is None or "POST" not in spec[0]:
            self.close_connection = True
            is_api = path.startswith("/api/")
            self.send_plain_error(404, "Not found", is_api=is_api)
            return

        handler_fn = getattr(self, spec[1])
        self._run_api_endpoint(path, handler_fn)

    def handle_api_compose(self) -> None:
        payload = self._read_json_body()
        with closing(get_db()) as conn:
            schema = get_schema_info(conn)
            result = compose_paper(conn, payload, schema_info=schema)
        self.send_json(result, status=200)

    def _read_json_body(self) -> Dict[str, Any]:
        """Strictly validate Content-Length (0 < n <= 65536), detect short reads, and parse JSON object body."""
        cl_headers = self.headers.get_all("Content-Length", [])
        if not cl_headers:
            self.close_connection = True
            raise BadRequestError("Missing Content-Length header")
        if len(cl_headers) > 1:
            self.close_connection = True
            raise BadRequestError("Duplicate Content-Length header")
        raw_len = cl_headers[0]
        try:
            content_length = int(raw_len.strip())
        except ValueError as exc:
            self.close_connection = True
            raise BadRequestError("Invalid Content-Length header") from exc

        if content_length < 0:
            self.close_connection = True
            raise BadRequestError("Invalid Content-Length header")
        if content_length > MAX_POST_BODY_BYTES:
            self.close_connection = True
            raise _PayloadTooLargeError(f"Request body exceeds maximum size of {MAX_POST_BODY_BYTES} bytes")
        if content_length == 0:
            raise BadRequestError("Request body must be a non-empty JSON object")

        post_data = self.rfile.read(content_length)
        if len(post_data) != content_length:
            self.close_connection = True
            raise BadRequestError("Incomplete request body")
        try:
            decoded = post_data.decode("utf-8")
            parsed = json.loads(decoded)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BadRequestError("Malformed JSON request body") from exc

        if not isinstance(parsed, dict):
            raise BadRequestError("Request body must be a JSON object")
        return parsed

    def handle_api_health(self) -> None:
        try:
            with closing(get_db()) as conn:
                data = get_health(conn)
            self.send_json(data, status=200)
        except FileNotFoundError:
            self.send_json({"status": "error", "error": "Database unavailable"}, status=503)

    def handle_api_stats(self) -> None:
        body, etag = _load_cached_analysis_json()
        self.send_cached_json(body, etag)

    def handle_api_catalog(self) -> None:
        body, etag = _load_cached_catalog_json()
        self.send_cached_json(body, etag)

    def handle_api_papers(self, query: Dict[str, List[str]]) -> None:
        year = _parse_int_param(query, "year", default=None, ignore_tokens=("全部", "0"))
        province = query.get("province", [""])[0].strip()
        track = query.get("track", [""])[0].strip()
        keyword = query.get("keyword", [""])[0].strip()
        limit = _parse_int_param(query, "limit", default=None)
        offset = _parse_int_param(query, "offset", default=None)

        with closing(get_db()) as conn:
            data = list_papers(
                conn,
                year=year,
                province=province,
                track=track,
                keyword=keyword,
                limit=limit,
                offset=offset,
            )
        self.send_json(data, status=200)

    def handle_api_paper_detail(self, query: Dict[str, List[str]]) -> None:
        paper_id = (query.get("paper_id", [""])[0] or query.get("id", [""])[0]).strip()
        if not paper_id:
            raise BadRequestError("Missing paper_id")

        with closing(get_db()) as conn:
            schema = get_schema_info(conn)
            data = get_paper_detail(conn, paper_id, schema_info=schema)
        self.send_json(data, status=200)

    def handle_api_questions(self, query: Dict[str, List[str]]) -> None:
        year = _parse_int_param(query, "year", default=None, ignore_tokens=("全部", "0"))
        year_min = _parse_int_param(query, "year_min", default=1952)
        year_max = _parse_int_param(query, "year_max", default=2026)
        limit = _parse_int_param(query, "limit", default=20)
        offset = _parse_int_param(query, "offset", default=0)

        has_image_raw = query.get("has_image", [None])[0]
        has_image = parse_bool_filter(has_image_raw, param_name="has_image")

        with closing(get_db()) as conn:
            schema = get_schema_info(conn)
            data = search_questions(
                conn,
                year=year,
                year_min=int(year_min if year_min is not None else 1952),
                year_max=int(year_max if year_max is not None else 2026),
                province=query.get("province", [""])[0].strip(),
                track=query.get("track", [""])[0].strip(),
                section=query.get("section", [""])[0].strip(),
                section_group=query.get("section_group", [""])[0].strip(),
                question_type=query.get("question_type", [""])[0].strip(),
                category=query.get("category", [""])[0].strip(),
                difficulty=query.get("difficulty", [""])[0].strip(),
                has_image=has_image,
                keyword=query.get("keyword", [""])[0].strip(),
                paper_id=query.get("paper_id", [""])[0].strip(),
                uid=query.get("uid", [""])[0].strip(),
                sort=query.get("sort", ["year_desc"])[0].strip(),
                limit=int(limit if limit is not None else 20),
                offset=int(offset if offset is not None else 0),
                schema_info=schema,
            )
        self.send_json(data, status=200)

    def handle_api_single_question(self, query: Dict[str, List[str]]) -> None:
        uid = query.get("uid", [""])[0].strip()
        if not uid:
            raise BadRequestError("Missing uid")
        with closing(get_db()) as conn:
            schema = get_schema_info(conn)
            data = get_question_by_uid(conn, uid, schema_info=schema)
        self.send_json(data, status=200)

    def handle_api_similar_question(self, query: Dict[str, List[str]]) -> None:
        uid = query.get("uid", [""])[0].strip()
        if not uid:
            raise BadRequestError("Missing uid")

        exclude_items: List[str] = []
        for raw_exc in query.get("exclude", []):
            for part in raw_exc.split(","):
                cleaned = part.strip()
                if cleaned:
                    exclude_items.append(cleaned)
        seed = _parse_int_param(query, "seed", default=None)

        with closing(get_db()) as conn:
            schema = get_schema_info(conn)
            data = get_similar_question(
                conn,
                uid,
                exclude=exclude_items,
                seed=seed,
                schema_info=schema,
            )
        self.send_json(data, status=200)


class _PayloadTooLargeError(Exception):
    """Internal sentinel for HTTP 413 Payload Too Large."""


class GaokaoMathHandler(GaokaoAPIHandler):
    """
    Local development server handler extending GaokaoAPIHandler with hardened static
    file serving strictly scoped to public/, latex_source/img/, and latex_source/img_repaint/.
    Never falls back to web_system/ and never attaches CORS headers to static assets.
    """

    _allow_root_route_param = False

    def _handle_non_api_get(self, path: str) -> None:
        # 1. Image routes: /img/... and /img_repaint/...
        if path.startswith("/img/"):
            self._handle_image_route(
                raw_rel=path[5:],
                base_dir=IMG_DIR,
                case_map=None,
                cdn_subdir="img",
            )
            return

        if path.startswith("/img_repaint/"):
            self._handle_image_route(
                raw_rel=path[13:],
                base_dir=IMG_REPAINT_DIR,
                case_map=None,
                cdn_subdir="img_repaint",
            )
            return

        # 2. Static web files strictly from PUBLIC_DIR (no web_system/ fallback)
        if path in ("/", "/index.html"):
            rel_target = "index.html"
        else:
            # Preserve raw path after single leading '/' so traversal like /../server.py is rejected
            rel_target = path[1:] if path.startswith("/") else path

        resolved, _is_dir, _clean_rel = resolve_safe_path(
            PUBLIC_DIR,
            rel_target,
            case_map=None,
            allow_leading_slash=False,
        )
        if resolved is None:
            self.send_plain_error(404, "Resource not found", is_api=False)
            return

        self.serve_file(resolved, max_age=300)

    def _handle_image_route(
        self,
        *,
        raw_rel: str,
        base_dir: Path,
        case_map: Optional[Dict[str, str]] = None,
        cdn_subdir: str,
    ) -> None:
        if case_map is None:
            if cdn_subdir == "img" or base_dir == IMG_DIR:
                case_map = get_image_case_map()
            elif cdn_subdir == "img_repaint" or base_dir == IMG_REPAINT_DIR:
                case_map = get_image_repaint_case_map()
        resolved, is_dir, canonical_rel = resolve_safe_path(
            base_dir,
            raw_rel,
            case_map=case_map,
            allow_leading_slash=False,
        )
        if resolved is not None:
            self.serve_file(resolved, max_age=3600)
            return

        # Reject invalid/traversal paths and existing directories with clean 404 (no redirect!)
        if is_dir or canonical_rel is None:
            self.send_plain_error(404, "Resource not found", is_api=False)
            return

        cdn_url = build_safe_cdn_redirect_url(cdn_subdir, canonical_rel)
        if not cdn_url:
            self.send_plain_error(404, "Resource not found", is_api=False)
            return

        try:
            self.send_response(307)
            self._send_security_headers(is_api=False)
            self.send_header("Location", cdn_url)
            self.send_header("Cache-Control", "public, max-age=3600")
            self.send_header("Content-Length", "0")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True

    def serve_file(self, file_path: Path, *, max_age: int = 300) -> None:
        """Stream a verified static file safely with MIME type, ETag, and HEAD support."""
        headers_sent = False
        try:
            st = file_path.stat()
            if not file_path.is_file():
                self.send_plain_error(404, "Resource not found", is_api=False)
                return

            etag = f'W/"{st.st_mtime_ns:x}-{st.st_size:x}"'
            if _etag_matches(self.headers.get("If-None-Match"), etag):
                headers_sent = True
                self.send_response(304)
                self._send_security_headers(is_api=False)
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", f"public, max-age={max_age}")
                self.end_headers()
                return

            ctype = _guess_content_type(file_path)
            if self.command != "HEAD":
                with open(file_path, "rb") as f:
                    headers_sent = True
                    self.send_response(200)
                    self._send_security_headers(is_api=False)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(st.st_size))
                    self.send_header("ETag", etag)
                    self.send_header("Cache-Control", f"public, max-age={max_age}")
                    self.end_headers()
                    while True:
                        chunk = f.read(FILE_STREAM_CHUNK_BYTES)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
            else:
                headers_sent = True
                self.send_response(200)
                self._send_security_headers(is_api=False)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(st.st_size))
                self.send_header("ETag", etag)
                self.send_header("Cache-Control", f"public, max-age={max_age}")
                self.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            self.close_connection = True
        except OSError:
            if not headers_sent:
                self.send_plain_error(404, "Resource not found", is_api=False)
            else:
                self.close_connection = True


class GaokaoThreadingServer(ThreadingHTTPServer):
    """Multi-threaded HTTP server with address reuse and daemon worker threads."""

    allow_reuse_address = True
    daemon_threads = True


def find_available_port(
    start_port: int = 8080,
    host: str = "127.0.0.1",
    max_port: int = 9000,
) -> int:
    """Find an available TCP port by attempting bind(), falling back to OS ephemeral port."""
    for port in range(start_port, max_port):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind((host, port))
                return port
            except OSError:
                continue

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind((host, 0))
        return int(sock.getsockname()[1])


def run_server(port: Optional[int] = None, host: str = "127.0.0.1") -> None:
    """Start the threaded GaokaoMath server bound to host (default 127.0.0.1)."""
    if port is None:
        port = find_available_port(start_port=8080, host=host)

    httpd = GaokaoThreadingServer((host, port), GaokaoMathHandler)
    actual_port = httpd.server_address[1]
    display_host = "127.0.0.1" if host in ("", "0.0.0.0") else host
    print("==================================================================")
    print("  Gaokao Math Question Bank Server Started!")
    print(f"  Bind: {host}:{actual_port}")
    print(f"  URL: http://{display_host}:{actual_port}")
    print(f"  Database: {DB_PATH}")
    print(f"  Web root: {PUBLIC_DIR}")
    print("==================================================================")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nServer stopped.")
    finally:
        httpd.server_close()


def _parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Gaokao Math Question Bank Server (1952-2026)"
    )
    parser.add_argument(
        "positional_port",
        nargs="?",
        type=int,
        default=None,
        help="Optional port number (backward-compatible positional argument)",
    )
    parser.add_argument(
        "-p",
        "--port",
        type=int,
        default=None,
        help="TCP port to bind (default: first available port from 8080)",
    )
    parser.add_argument(
        "--host",
        type=str,
        default="127.0.0.1",
        help="Interface to bind (default: 127.0.0.1; use 0.0.0.0 to expose on LAN)",
    )
    args = parser.parse_args(argv)
    eff_port = args.port if args.port is not None else args.positional_port
    if eff_port is not None and not (0 <= eff_port <= 65535):
        parser.error("Port must be between 0 and 65535")
    args.effective_port = eff_port
    return args


if __name__ == "__main__":
    cli_args = _parse_args()
    run_server(port=cli_args.effective_port, host=cli_args.host)

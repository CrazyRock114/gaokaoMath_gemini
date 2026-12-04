#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
Unified serialization, body fingerprinting, and Markdown rendering for GaokaoMath.
Shared across API responses and CLI exports.
"""

import hashlib
import json
import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

QUESTION_BASE_COLUMNS = (
    "uid",
    "paper_id",
    "year",
    "province",
    "paper_name",
    "track",
    "paper_type",
    "section",
    "question_number",
    "body",
    "options_json",
    "answer",
    "solution",
    "images_json",
    "has_image",
    "primary_category",
    "subtags_json",
    "methods_json",
    "difficulty",
    "score",
    "adaptation_json",
)

PAPER_PUBLIC_COLUMNS = (
    "paper_id",
    "year",
    "province",
    "paper_name",
    "track",
    "paper_type",
    "total_questions",
    "total_score",
)

_CN_SECTION_NUMS = ("一", "二", "三", "四", "五", "六", "七", "八", "九", "十")

OBJECTIVE_SECTIONS = frozenset({"单选题", "多选题", "填空题", "选择题"})
CANONICAL_DIFFICULTIES = ("基础", "中档", "压轴")
VALID_DIFFICULTIES = frozenset(CANONICAL_DIFFICULTIES)

# Canonical obsolete-syllabus elective/extra question markers shared by SQL & Python filters
OBSOLETE_SECTION_MARKERS = ("选考", "选做", "选作", "附加")
OBSOLETE_BODY_MARKERS = ("选修", "选考", "坐标系与参数方程", "不等式选讲")
OBSOLETE_QUESTION_FILTER_SQL = " AND ".join(
    [f"section NOT LIKE '%{m}%'" for m in OBSOLETE_SECTION_MARKERS]
    + [f"body NOT LIKE '%{m}%'" for m in OBSOLETE_BODY_MARKERS]
)

_MATH_TOKEN_RE = re.compile(
    r"((?<!\\)(?:\\\\)*\$\$[\s\S]*?(?<!\\)(?:\\\\)*\$\$"
    r"|(?<!\\)(?:\\\\)*\\\[[\s\S]*?(?<!\\)(?:\\\\)*\\\]"
    r"|(?<!\\)(?:\\\\)*\\\([\s\S]*?(?<!\\)(?:\\\\)*\\\)"
    r"|(?<!\\)(?:\\\\)*\$(?!\$)(?:\\.|[^$\\])+(?<!\\)(?:\\\\)*\$)"
)
_HTML_IMG_RE = re.compile(
    r"""<img\b[^>]*\bsrc\s*=\s*["']([^"']+)["'][^>]*>""",
    re.IGNORECASE,
)
_HTML_BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_HTML_BLOCK_CLOSE_RE = re.compile(r"</(?:p|div|tr|li|h[1-6])>", re.IGNORECASE)
_HTML_TAG_STRIP_RE = re.compile(
    r"</?(?:p|div|span|b|strong|i|em|u|sup|sub|mark|table|thead|tbody|tr|th|td|ul|ol|li|center|font|a)\b[^>]*>",
    re.IGNORECASE,
)
_FINGERPRINT_STRIP_RE = re.compile(
    r"[\s，。、；：！？（）()【】\[\]{}.,;:!?\"'“”‘’·\-—_]+"
)
_LATEX_CMD_RE = re.compile(r"(\\+)([A-Za-z]+)")
_PRIVATE_LATEX_MACROS: Dict[str, str] = {
    "R": r"\mathbb{R}",
    "C": r"\mathbb{C}",
    "N": r"\mathbb{N}",
    "Z": r"\mathbb{Z}",
    "e": r"\mathrm{e}",
    "i": r"\mathrm{i}",
    "bs": r"\boldsymbol",
}


def safe_json_loads(raw: Any, default: Any) -> Any:
    """Safely parse a JSON column value, returning a fresh default on error."""
    if raw is None or raw == "":
        return list(default) if isinstance(default, list) else (dict(default) if isinstance(default, dict) else default)
    if isinstance(raw, (list, dict)):
        return raw
    try:
        parsed = json.loads(raw)
        if isinstance(default, list) and not isinstance(parsed, list):
            return []
        if isinstance(default, dict) and not isinstance(parsed, dict):
            return {}
        return parsed
    except (TypeError, ValueError, json.JSONDecodeError):
        return list(default) if isinstance(default, list) else (dict(default) if isinstance(default, dict) else default)


def infer_question_type(section: Optional[str]) -> str:
    """Map any historical or specialized section label to a canonical question_type."""
    s = (section or "").strip()
    if "多选" in s:
        return "多选题"
    if "单选" in s or "选择" in s:
        return "单选题"
    if "填空" in s:
        return "填空题"
    return "解答题"


def infer_section_tag(section: Optional[str]) -> str:
    """Classify a section into 必考 / 选考 / 附加 / 其他."""
    s = (section or "").strip()
    if any(k in s for k in ("选考", "选做", "选作")):
        return "选考"
    if "附加" in s:
        return "附加"
    if s in ("单选题", "多选题", "填空题", "解答题", "选择题", "综合题"):
        return "必考"
    return "其他"


def question_select_sql(schema_info: Optional[Dict[str, Any]] = None, table_alias: str = "") -> str:
    """Return SELECT column list for questions table, adapting to optional schema columns."""
    cols = list(QUESTION_BASE_COLUMNS)
    if schema_info:
        if schema_info.get("has_question_type"):
            cols.append("question_type")
        if schema_info.get("has_section_tag"):
            cols.append("section_tag")
    prefix = f"{table_alias}." if table_alias else ""
    return ", ".join(f"{prefix}{c}" for c in cols)


def _row_get(row: Any, key: str, default: Any = None) -> Any:
    """Fetch field from sqlite3.Row or dict without raising KeyError/IndexError."""
    if isinstance(row, Mapping):
        return row.get(key, default)
    try:
        return row[key]
    except (KeyError, IndexError):
        return default


def _safe_int(val: Any, default: int = 0) -> int:
    """Safely convert a score or integer field, returning default on non-numeric values."""
    if isinstance(val, bool):
        return default
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def is_obsolete_question(row: Any) -> bool:
    """Detect old-syllabus elective or extra questions that must not leak into modern papers."""
    sec = (_row_get(row, "section") or "").strip()
    if any(m in sec for m in OBSOLETE_SECTION_MARKERS):
        return True
    body = _row_get(row, "body") or ""
    if any(m in body for m in OBSOLETE_BODY_MARKERS):
        return True
    return False


def is_complete_question(row: Any, *, require_non_stub: bool = True) -> bool:
    """Require non-empty solution (and non-empty answer for objective questions)."""
    sol = (_row_get(row, "solution") or "").strip()
    if not sol:
        return False
    if require_non_stub and "短答案" in sol:
        return False
    sec = (_row_get(row, "section") or "").strip()
    if (sec in OBJECTIVE_SECTIONS or infer_question_type(sec) != "解答题") and not (_row_get(row, "answer") or "").strip():
        return False
    return True


def summarize_serialized_questions(questions: Sequence[Dict[str, Any]]) -> Tuple[int, Dict[str, int]]:
    """Compute total_score and canonical difficulty_distribution over serialized question dicts."""
    total_score = 0
    diff_counts: Dict[str, int] = {d: 0 for d in CANONICAL_DIFFICULTIES}
    for q in questions:
        total_score += _safe_int(q.get("score"), 0)
        diff = q.get("difficulty")
        if diff:
            diff_counts[diff] = diff_counts.get(diff, 0) + 1
    return total_score, diff_counts


def serialize_question(
    row: Any,
    *,
    exam_index: Optional[int] = None,
    override_score: Optional[int] = None,
) -> Dict[str, Any]:
    """Serialize a question DB row into the canonical API/CLI dictionary."""
    raw_score = _row_get(row, "score")
    if override_score is not None:
        score = _safe_int(override_score, 0)
    else:
        parsed_score = _safe_int(raw_score, 0)
        score = parsed_score if parsed_score > 0 else 5

    section = _row_get(row, "section") or ""
    q_type = _row_get(row, "question_type") or infer_question_type(section)
    s_tag = _row_get(row, "section_tag") or infer_section_tag(section)

    data: Dict[str, Any] = {
        "uid": _row_get(row, "uid"),
        "paper_id": _row_get(row, "paper_id"),
        "year": _row_get(row, "year"),
        "province": _row_get(row, "province") or "",
        "paper_name": _row_get(row, "paper_name") or "",
        "track": _row_get(row, "track") or "",
        "paper_type": _row_get(row, "paper_type") or "",
        "section": section,
        "question_type": q_type,
        "section_tag": s_tag,
        "question_number": _row_get(row, "question_number"),
        "body": _row_get(row, "body") or "",
        "options": safe_json_loads(_row_get(row, "options_json"), []),
        "answer": _row_get(row, "answer") or "",
        "solution": _row_get(row, "solution") or "",
        "images": safe_json_loads(_row_get(row, "images_json"), []),
        "has_image": bool(_row_get(row, "has_image")),
        "category": _row_get(row, "primary_category") or "",
        "subtags": safe_json_loads(_row_get(row, "subtags_json"), []),
        "methods": safe_json_loads(_row_get(row, "methods_json"), []),
        "difficulty": _row_get(row, "difficulty") or "",
        "score": score,
        "adaptation": safe_json_loads(_row_get(row, "adaptation_json"), {}),
    }

    if exam_index is not None:
        data["exam_index"] = int(exam_index)
        data["original_qnum"] = data["question_number"]

    return data


def serialize_paper(row: Any) -> Dict[str, Any]:
    """Serialize a paper DB row, strictly omitting internal filesystem file_path."""
    return {
        "paper_id": _row_get(row, "paper_id"),
        "year": _row_get(row, "year"),
        "province": _row_get(row, "province") or "",
        "paper_name": _row_get(row, "paper_name") or "",
        "track": _row_get(row, "track") or "",
        "paper_type": _row_get(row, "paper_type") or "",
        "total_questions": _row_get(row, "total_questions") or 0,
        "total_score": _row_get(row, "total_score") or 0,
    }


def normalize_body_fingerprint(body: Optional[str]) -> str:
    """
    Compute a normalized SHA-256 fingerprint of a question stem to detect
    identical or near-identical 文/理 twin questions during paper composition.
    """
    text = (body or "").strip()
    if not text:
        return ""
    # Strip HTML tags outside math & normalize whitespace/punctuation
    text = _HTML_IMG_RE.sub("<img>", text)
    text = _HTML_TAG_STRIP_RE.sub("", text)
    text = text.replace("\\,", "").replace("\\;", "").replace("\\ ", "")
    text = _FINGERPRINT_STRIP_RE.sub("", text).lower()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _rewrite_image_url(src: str, image_prefix: str = "latex_source") -> str:
    """Rewrite site-root /img/ and /img_repaint/ paths to repo-relative paths for Markdown exports."""
    cleaned = src.strip()
    if not image_prefix:
        return cleaned
    prefix = image_prefix.rstrip("/")
    if cleaned.startswith("/img/") or cleaned.startswith("/img_repaint/"):
        return f"{prefix}{cleaned}"
    if cleaned.startswith("img/") or cleaned.startswith("img_repaint/"):
        return f"{prefix}/{cleaned}"
    return cleaned


def _expand_myarc_macro(math_text: str) -> str:
    """Expand \\myarc{...} -> \\overset{\\frown}{...} respecting backslash parity and nested braces."""
    if "\\myarc" not in math_text:
        return math_text
    out: List[str] = []
    i = 0
    n = len(math_text)
    while i < n:
        if math_text[i] == "\\":
            j = i
            while j < n and math_text[j] == "\\":
                j += 1
            bs_count = j - i
            if bs_count % 2 == 1 and math_text.startswith("myarc", j):
                after = j + 5
                if after == n or not math_text[after].isalpha():
                    out.append("\\" * (bs_count - 1))
                    k = after
                    while k < n and math_text[k].isspace():
                        k += 1
                    if k < n and math_text[k] == "{":
                        depth = 0
                        m = k
                        while m < n:
                            ch = math_text[m]
                            if ch == "\\":
                                m += 2
                                continue
                            if ch == "{":
                                depth += 1
                            elif ch == "}":
                                depth -= 1
                                if depth == 0:
                                    break
                            m += 1
                        if m < n and depth == 0:
                            inner = _expand_myarc_macro(math_text[k + 1 : m])
                            out.append(r"\overset{\frown}{" + inner + "}")
                            i = m + 1
                            continue
                    out.append(r"\overset{\frown}")
                    i = after
                    continue
            out.append(math_text[i:j])
            i = j
        else:
            out.append(math_text[i])
            i += 1
    return "".join(out)


def _expand_private_latex_macros(math_segment: str) -> str:
    """
    Expand GaokaoMath private LaTeX macros (\\R, \\N, \\Z, \\e, \\i, \\bs, \\myarc)
    inside math delimiters into standard MathJax/KaTeX LaTeX, preserving escaped
    linebreaks (\\\\R) and longer commands (\\Right, \\in, \\varepsilon).
    """
    expanded = _expand_myarc_macro(math_segment)

    def _replace_cmd(match: re.Match) -> str:
        slashes = match.group(1)
        name = match.group(2)
        if len(slashes) % 2 == 1 and name in _PRIVATE_LATEX_MACROS:
            return slashes[:-1] + _PRIVATE_LATEX_MACROS[name]
        return match.group(0)

    return _LATEX_CMD_RE.sub(_replace_cmd, expanded)


def _clean_non_math_html(segment: str, *, image_prefix: str = "latex_source") -> str:
    """Convert known HTML markup in non-math text segments to clean Markdown."""
    def _img_to_md(match: re.Match) -> str:
        src = _rewrite_image_url(match.group(1), image_prefix=image_prefix)
        return f"\n![配图]({src})\n"

    out = _HTML_IMG_RE.sub(_img_to_md, segment)
    out = _HTML_BR_RE.sub("\n", out)
    out = _HTML_BLOCK_CLOSE_RE.sub("\n", out)
    out = _HTML_TAG_STRIP_RE.sub("", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out


def _is_escaped_at(text: str, idx: int) -> bool:
    """Return True if text[idx] is preceded by an odd number of backslashes."""
    bs = 0
    k = idx - 1
    while k >= 0 and text[k] == "\\":
        bs += 1
        k -= 1
    return (bs % 2) == 1


def _tokenize_math_segments(text: str) -> List[tuple]:
    """
    Linear math delimiter tokenizer respecting backslash parity.
    Recognizes $$...$$, \\[...\\], \\(...\\), and $...$ matching app.js:tokenizeMathSegments.
    Returns list of (is_math: bool, segment: str).
    """
    tokens: List[tuple] = []
    n = len(text)
    i = 0
    text_start = 0

    def flush_text(end_idx: int) -> None:
        if end_idx > text_start:
            tokens.append((False, text[text_start:end_idx]))

    while i < n:
        ch = text[i]

        # 1. Display $$...$$
        if ch == "$" and i + 1 < n and text[i + 1] == "$" and not _is_escaped_at(text, i):
            j = i + 2
            found = -1
            while j < n - 1:
                if text[j] == "$" and text[j + 1] == "$" and not _is_escaped_at(text, j):
                    found = j
                    break
                j += 1
            if found != -1:
                flush_text(i)
                tokens.append((True, text[i : found + 2]))
                i = found + 2
                text_start = i
                continue

        # 2. Display \[...\]
        if ch == "\\" and i + 1 < n and text[i + 1] == "[" and not _is_escaped_at(text, i):
            j = i + 2
            found = -1
            while j < n - 1:
                if text[j] == "\\" and text[j + 1] == "]" and not _is_escaped_at(text, j):
                    found = j
                    break
                j += 1
            if found != -1:
                flush_text(i)
                tokens.append((True, text[i : found + 2]))
                i = found + 2
                text_start = i
                continue

        # 3. Inline \(...\)
        if ch == "\\" and i + 1 < n and text[i + 1] == "(" and not _is_escaped_at(text, i):
            j = i + 2
            found = -1
            while j < n - 1:
                if text[j] == "\\" and text[j + 1] == ")" and not _is_escaped_at(text, j):
                    found = j
                    break
                j += 1
            if found != -1:
                flush_text(i)
                tokens.append((True, text[i : found + 2]))
                i = found + 2
                text_start = i
                continue

        # 4. Inline $...$ (single dollar, non-empty, not crossing double newline)
        if ch == "$" and (i + 1 >= n or text[i + 1] != "$") and not _is_escaped_at(text, i):
            j = i + 1
            found = -1
            while j < n:
                if text[j] == "\n" and j + 1 < n and text[j + 1] == "\n":
                    break
                if text[j] == "$" and not _is_escaped_at(text, j):
                    if j + 1 < n and text[j + 1] == "$":
                        break
                    if j > i + 1:
                        found = j
                    break
                j += 1
            if found != -1:
                flush_text(i)
                tokens.append((True, text[i : found + 1]))
                i = found + 1
                text_start = i
                continue

        i += 1

    flush_text(n)
    return tokens


def clean_text_for_markdown(text: Optional[str], *, image_prefix: str = "latex_source") -> str:
    """
    Clean question body/options/solution for Markdown export:
    - Rewrites /img/ and /img_repaint/ image paths using image_prefix (default 'latex_source')
    - Expands private LaTeX macros (\\R, \\C, \\N, \\Z, \\e, \\i, \\bs, \\myarc) inside math mode
    - Preserves all standard LaTeX math segments verbatim (never corrupting <b/<p/<i inequalities)
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw:
        return ""
    tokens = _tokenize_math_segments(raw)
    cleaned: List[str] = []
    for is_math, part in tokens:
        if is_math:
            # Inside LaTeX math delimiter: expand private macros into standard LaTeX
            cleaned.append(_expand_private_latex_macros(part))
        else:
            cleaned.append(_clean_non_math_html(part, image_prefix=image_prefix))
    result = "".join(cleaned).strip()
    return re.sub(r"\n{3,}", "\n\n", result)


def format_blockquote(text: str, label: str = "", *, image_prefix: str = "latex_source") -> str:
    """
    Format potentially multi-line text as a valid Markdown blockquote where
    EVERY line is prefixed with '>' so multi-line solutions never break out.
    """
    cleaned = clean_text_for_markdown(text, image_prefix=image_prefix)
    if not cleaned:
        return ""
    lines = cleaned.split("\n")
    out: List[str] = []
    if label:
        first = lines[0].strip()
        if first:
            out.append(f"> **{label}** {first}")
        else:
            out.append(f"> **{label}**")
        rest = lines[1:]
    else:
        rest = lines

    for line in rest:
        stripped = line.rstrip()
        if stripped:
            out.append(f"> {stripped}")
        else:
            out.append(">")
    return "\n".join(out)


def _canonical_img_key(path: str) -> str:
    """Normalize an image path for case-insensitive inline-vs-extra deduplication."""
    norm = path.strip().replace("\\", "/").lower().lstrip("/")
    if norm.startswith("latex_source/"):
        norm = norm[len("latex_source/") :]
    return norm


def _format_extra_images_md(
    body: str,
    images: Sequence[Any],
    *,
    image_prefix: str = "latex_source",
) -> str:
    """Render any question images not already referenced inline inside body."""
    if not images:
        return ""
    body_lower = (body or "").lower()
    extra_lines: List[str] = []
    seen = set()
    for img in images:
        if isinstance(img, dict):
            path = str(img.get("path") or img.get("url") or img.get("src") or "").strip()
            location = str(img.get("location") or "").lower()
            if location == "solution":
                continue
        else:
            path = str(img).strip()
        if not path:
            continue
        key = _canonical_img_key(path)
        if key in seen or key in body_lower or path.lower() in body_lower:
            continue
        seen.add(key)
        rewritten = _rewrite_image_url(path, image_prefix=image_prefix)
        extra_lines.append(f"![配图]({rewritten})")
    return "\n\n".join(extra_lines)


def render_paper_markdown(
    paper_data: Dict[str, Any],
    *,
    with_answers: bool = False,
    image_prefix: str = "latex_source",
) -> str:
    """
    Render a composed paper or full historical paper dictionary to clean Markdown
    with section headers, exact total score, standard LaTeX, repo-relative image links,
    and multi-line blockquotes.
    """
    title = paper_data.get("paper_title") or (paper_data.get("paper") or {}).get("paper_name") or "高考数学试卷"
    preset = paper_data.get("preset", "")
    questions = paper_data.get("questions") or []
    total_questions = paper_data.get("total_questions", len(questions))
    total_score = paper_data.get(
        "total_score",
        sum(_safe_int(q.get("score") if q.get("score") not in (None, 0, "") else 5, 0) for q in questions),
    )

    meta_parts: List[str] = []
    paper_meta = paper_data.get("paper")
    if isinstance(paper_meta, dict):
        if paper_meta.get("year"):
            meta_parts.append(f"年份：{paper_meta['year']}年")
        if paper_meta.get("province"):
            meta_parts.append(f"省份：{paper_meta['province']}")
        if paper_meta.get("track"):
            meta_parts.append(f"科类：{paper_meta['track']}")
    elif preset == "new_gaokao_standard":
        meta_parts.append("考试时间：120分钟")
    elif preset == "timed_objective":
        meta_parts.append("建议用时：40分钟")

    meta_parts.append(f"题量：{total_questions}题")
    meta_parts.append(f"满分：{total_score}分")

    lines: List[str] = [
        f"# {title}",
        "",
        "  |  ".join(meta_parts),
        "",
        "---",
        "",
    ]

    # Pre-compute contiguous section group summaries for headers
    groups: List[Dict[str, Any]] = []
    for q in questions:
        sec_name = q.get("section") or q.get("question_type") or "试题"
        if not groups or groups[-1]["section"] != sec_name:
            groups.append({"section": sec_name, "items": [q]})
        else:
            groups[-1]["items"].append(q)

    q_index = 0
    for g_idx, group in enumerate(groups):
        sec_name = group["section"]
        items = group["items"]
        sec_score = sum(_safe_int(item.get("score") if item.get("score") not in (None, 0, "") else 5, 0) for item in items)
        cn_num = _CN_SECTION_NUMS[g_idx] if g_idx < len(_CN_SECTION_NUMS) else str(g_idx + 1)
        unique_scores = {_safe_int(item.get("score") if item.get("score") not in (None, 0, "") else 5, 0) for item in items}
        if len(unique_scores) == 1:
            per_score = next(iter(unique_scores))
            sec_header = f"## {cn_num}、{sec_name}（共{len(items)}小题，每小题{per_score}分，共{sec_score}分）"
        else:
            sec_header = f"## {cn_num}、{sec_name}（共{len(items)}小题，共{sec_score}分）"
        lines.append(sec_header)
        lines.append("")

        for q in items:
            q_index += 1
            score = _safe_int(q.get("score") if q.get("score") not in (None, 0, "") else 5, 0)
            diff = q.get("difficulty") or ""
            cat = q.get("category") or ""
            source = q.get("paper_name") or ""
            header_bits = [f"{score}分"]
            if diff:
                header_bits.append(diff)
            if cat:
                header_bits.append(cat)
            if source and not isinstance(paper_meta, dict):
                header_bits.append(f"来源：{source}")

            lines.append(f"### 第 {q_index} 题（{' · '.join(header_bits)}）")
            lines.append("")

            body_raw = q.get("body") or ""
            body_md = clean_text_for_markdown(body_raw, image_prefix=image_prefix)
            if body_md:
                lines.append(body_md)
                lines.append("")

            extra_imgs = _format_extra_images_md(body_raw, q.get("images") or [], image_prefix=image_prefix)
            if extra_imgs:
                lines.append(extra_imgs)
                lines.append("")

            options = q.get("options") or []
            if options:
                for o_idx, opt in enumerate(options):
                    letter = chr(65 + o_idx)
                    opt_md = clean_text_for_markdown(str(opt), image_prefix=image_prefix).replace("\n", " ")
                    lines.append(f"- **{letter}.** {opt_md}")
                lines.append("")

            if with_answers:
                ans = (q.get("answer") or "").strip()
                sol = (q.get("solution") or "").strip()
                blocks: List[str] = []
                if ans:
                    blocks.append(format_blockquote(ans, label="【参考答案】", image_prefix=image_prefix))
                if sol:
                    blocks.append(format_blockquote(sol, label="【详细解析】", image_prefix=image_prefix))
                if blocks:
                    lines.append("\n>\n".join(blocks))
                    lines.append("")

            lines.append("---")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"

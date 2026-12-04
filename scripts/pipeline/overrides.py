#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
scripts/pipeline/overrides.py
Stage 2 ETL: Declarative JSON overlay loaders, multi-layer override precedence
(base papers -> base questions -> audit_labels -> enrichment), and strict
post-overlay taxonomy/subtag/image/math invariants.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
WORKSPACE = ROOT_DIR

from gaokao_core.serializer import infer_question_type, infer_section_tag

from .latex_cleaner import (
    DEFAULT_ALLOWED_SUBTAGS,
    KNOWLEDGE_RULES,
    RE_IMG_SRC,
    clean_answer_hygiene,
    derive_subtags_for_category,
    normalize_math_and_images,
    resolve_image_path,
    strip_html_for_taxonomy,
)

BASE_OVERRIDES_DIR = WORKSPACE / "data_overrides" / "base"
ENRICHMENT_DIR = WORKSPACE / "data_overrides" / "enrichment"
AUDIT_LABELS_DIR = WORKSPACE / "question_bank" / "audit_labels"


def load_json_override(path: Path, expected_type: type | tuple[type, ...] = dict) -> Any:
    """Read and parse a JSON override file with clear contextual errors and root type check."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise OSError(f"Failed to read JSON file {path}: {exc}") from exc
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Invalid JSON in {path}: {exc}") from exc
    if not isinstance(data, expected_type):
        exp_name = (
            " or ".join(t.__name__ for t in expected_type)
            if isinstance(expected_type, tuple)
            else expected_type.__name__
        )
        raise ValueError(f"Invalid JSON root type in {path}: expected {exp_name}, got {type(data).__name__}")
    return data


def _extract_overrides_mapping(data: dict[str, Any], path: Path) -> dict[str, Any]:
    if "overrides" in data:
        nested = data["overrides"]
        if nested is None:
            return {}
        if not isinstance(nested, dict):
            raise ValueError(f"Invalid 'overrides' in {path}: expected dict, got {type(nested).__name__}")
        return nested
    return data


def _load_allowed_subtags_schema(enrichment_dir: Path | None = None) -> dict[str, set[str]]:
    """Load CATEGORY_ALLOWED_SUBTAGS from enrichment_manifest.json if present, else defaults."""
    enrich_root = enrichment_dir if enrichment_dir is not None else ENRICHMENT_DIR
    manifest_path = enrich_root / "enrichment_manifest.json"
    if manifest_path.is_file():
        manifest = load_json_override(manifest_path, dict)
        for key in ("CATEGORY_ALLOWED_SUBTAGS", "category_allowed_subtags", "allowed_subtags", "schema"):
            if isinstance(manifest.get(key), dict):
                return {k: set(v) for k, v in manifest[key].items() if isinstance(v, list)}
    # Fallback when taxonomy_fixes.json exists before manifest is written:
    # accept subtags uniquely owned by a single category in taxonomy_fixes.json union defaults
    tax_path = enrich_root / "taxonomy_fixes.json"
    if tax_path.is_file():
        tax_data = _extract_overrides_mapping(load_json_override(tax_path, dict), tax_path)
        owners: defaultdict[str, set[str]] = defaultdict(set)
        for uid, fix in tax_data.items():
            if uid.startswith("_") or not isinstance(fix, dict):
                continue
            cat = fix.get("primary_category")
            if cat in KNOWLEDGE_RULES:
                for st in fix.get("subtags") or []:
                    if str(st).strip():
                        owners[str(st).strip()].add(cat)
        merged = {k: set(v) for k, v in DEFAULT_ALLOWED_SUBTAGS.items()}
        for st, cats in owners.items():
            if len(cats) == 1:
                only_cat = next(iter(cats))
                merged[only_cat].add(st)
        return merged
    return {k: set(v) for k, v in DEFAULT_ALLOWED_SUBTAGS.items()}


def _dedup_trailing_answer_line(sol: str) -> str:
    if not sol:
        return sol
    return re.sub(r"(故答案为：[^\n]+)(?:\n+\1)+$", r"\1", sol.strip())


def stage2_apply_overlays(
    papers: list[dict[str, Any]],
    questions: list[dict[str, Any]],
    img_case_map: dict[str, str],
    skip_enrichment: bool = False,
    *,
    base_overrides_dir: Path | None = None,
    audit_labels_dir: Path | None = None,
    enrichment_dir: Path | None = None,
) -> dict[str, int]:
    base_dir = base_overrides_dir if base_overrides_dir is not None else BASE_OVERRIDES_DIR
    audit_dir = audit_labels_dir if audit_labels_dir is not None else AUDIT_LABELS_DIR
    enrich_dir = enrichment_dir if enrichment_dir is not None else ENRICHMENT_DIR

    stats: dict[str, int] = Counter()
    papers_by_id = {p["paper_id"]: p for p in papers}
    qs_by_uid = {q["uid"]: q for q in questions}
    qs_by_paper: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for q in questions:
        qs_by_paper[q["paper_id"]].append(q)

    # 1. Base paper overrides (data_overrides/base/papers.json)
    base_papers_path = base_dir / "papers.json"
    if base_papers_path.is_file():
        p_doc = load_json_override(base_papers_path, dict)
        p_overrides = p_doc.get("paper_overrides")
        if p_overrides is None:
            p_overrides = {}
        elif not isinstance(p_overrides, dict):
            raise ValueError(f"Invalid 'paper_overrides' in {base_papers_path}: expected dict")
        for pid, ov in sorted(p_overrides.items()):
            if not isinstance(ov, dict):
                raise ValueError(f"Invalid override entry for {pid!r} in {base_papers_path}: expected dict")
            p = papers_by_id.get(pid)
            if not p:
                continue
            for field in ("paper_name", "paper_type", "province", "track"):
                if field in ov:
                    p[field] = ov[field]
                    for q in qs_by_paper[pid]:
                        q[field] = ov[field]
            stats["base_paper_overrides"] += 1

    # 2. Base question overrides (data_overrides/base/questions.json)
    base_qs_path = base_dir / "questions.json"
    if base_qs_path.is_file():
        q_doc = load_json_override(base_qs_path, dict)
        q_overrides = q_doc.get("overrides")
        if q_overrides is None:
            q_overrides = {}
        elif not isinstance(q_overrides, dict):
            raise ValueError(f"Invalid 'overrides' in {base_qs_path}: expected dict")
        for uid, ov in sorted(q_overrides.items()):
            if not isinstance(ov, dict):
                raise ValueError(f"Invalid override entry for {uid!r} in {base_qs_path}: expected dict")
            q = qs_by_uid.get(uid)
            if not q:
                continue
            if "body" in ov:
                q["body"] = ov["body"]
            if "body_replace" in ov:
                repl_list = ov["body_replace"]
                if not isinstance(repl_list, list):
                    raise ValueError(f"Invalid 'body_replace' for {uid!r} in {base_qs_path}: expected list")
                for pair in repl_list:
                    if not isinstance(pair, (list, tuple)) or len(pair) != 2 or not all(isinstance(s, str) for s in pair):
                        raise ValueError(f"Invalid 'body_replace' pair for {uid!r} in {base_qs_path}: expected [old, new] strings")
                    old_s, new_s = pair
                    q["body"] = q["body"].replace(old_s, new_s)
            if "options" in ov:
                if not isinstance(ov["options"], list):
                    raise ValueError(f"Invalid 'options' for {uid!r} in {base_qs_path}: expected list")
                q["options"] = list(ov["options"])
            if "answer" in ov:
                q["answer"] = ov["answer"]
            if "solution" in ov:
                q["solution"] = ov["solution"]
            if "solution_prefix" in ov:
                pref = ov["solution_prefix"]
                if not q["solution"].startswith(pref):
                    q["solution"] = pref + q["solution"]
            if "solution_suffix" in ov:
                suf = ov["solution_suffix"]
                if not q["solution"].rstrip().endswith(suf.strip()):
                    q["solution"] = q["solution"].rstrip() + suf
            if "section" in ov:
                q["section"] = ov["section"]
                q["question_type"] = infer_question_type(q["section"])
                q["section_tag"] = infer_section_tag(q["section"])
            if "primary_category" in ov:
                q["primary_category"] = ov["primary_category"]
            if "subtags" in ov:
                if not isinstance(ov["subtags"], list):
                    raise ValueError(f"Invalid 'subtags' for {uid!r} in {base_qs_path}: expected list")
                q["subtags"] = list(ov["subtags"])
            if "difficulty" in ov:
                q["difficulty"] = ov["difficulty"]
            stats["base_question_overrides"] += 1

    # 3. Audit labels (question_bank/audit_labels/*.json) — applied cleanly BEFORE enrichment
    if audit_dir.is_dir():
        cat_norm = {
            "函数与导数/立体几何": "函数与导数",
            "算法与程序框图": "初等代数与传统几何",
            "GAP-算法": "初等代数与传统几何",
            "GAP-行列式": "初等代数与传统几何",
            "GAP-矩阵": "初等代数与传统几何",
        }
        jcat_path = audit_dir / "judge_category.json"
        if jcat_path.is_file():
            jcat = load_json_override(jcat_path, dict)
            for uid, info in sorted(jcat.items()):
                if not isinstance(info, list) or len(info) < 2:
                    continue
                code, suggest = info[0], info[1]
                if code != 0 and uid in qs_by_uid:
                    target = cat_norm.get(suggest, suggest)
                    if target in KNOWLEDGE_RULES:
                        q = qs_by_uid[uid]
                        if q["primary_category"] != target:
                            q["primary_category"] = target
                            # Recompute subtags for new category immediately to prevent cross-category orphans!
                            clean_txt = strip_html_for_taxonomy(q["body"] + " " + q["solution"])
                            q["subtags"] = derive_subtags_for_category(target, clean_txt)
                            stats["audit_category_fixes"] += 1

        jzonghe_path = audit_dir / "judge_zonghe.json"
        if jzonghe_path.is_file():
            jz = load_json_override(jzonghe_path, dict)
            for uid, suggest in sorted(jz.items()):
                if uid in qs_by_uid:
                    target = cat_norm.get(suggest, suggest)
                    if target in KNOWLEDGE_RULES:
                        q = qs_by_uid[uid]
                        if q["primary_category"] != target:
                            q["primary_category"] = target
                            clean_txt = strip_html_for_taxonomy(q["body"] + " " + q["solution"])
                            q["subtags"] = derive_subtags_for_category(target, clean_txt)
                            stats["audit_zonghe_fixes"] += 1

    # 4. Enrichment overlays (data_overrides/enrichment/*.json)
    allowed_subtags = (
        _load_allowed_subtags_schema(enrich_dir)
        if not skip_enrichment
        else {k: set(v) for k, v in DEFAULT_ALLOWED_SUBTAGS.items()}
    )

    if not skip_enrichment and enrich_dir.is_dir():
        tax_path = enrich_dir / "taxonomy_fixes.json"
        if tax_path.is_file():
            tax_data = _extract_overrides_mapping(load_json_override(tax_path, dict), tax_path)
            for uid, fix in sorted(tax_data.items()):
                if uid.startswith("_") or uid not in qs_by_uid or not isinstance(fix, dict):
                    continue
                q = qs_by_uid[uid]
                if "primary_category" in fix and fix["primary_category"]:
                    q["primary_category"] = fix["primary_category"]
                if "subtags" in fix and isinstance(fix["subtags"], list):
                    q["subtags"] = [str(s).strip() for s in fix["subtags"] if str(s).strip()]
                if "methods" in fix and isinstance(fix["methods"], list) and fix["methods"]:
                    q["methods"] = [str(m).strip() for m in fix["methods"] if str(m).strip()]
                if "adaptation" in fix and isinstance(fix["adaptation"], dict):
                    q["adaptation"] = fix["adaptation"]
                stats["enrichment_taxonomy_fixes"] += 1

        sol_path = enrich_dir / "solutions_backfill.json"
        if sol_path.is_file():
            sol_data = _extract_overrides_mapping(load_json_override(sol_path, dict), sol_path)
            for uid, fix in sorted(sol_data.items()):
                if uid.startswith("_") or uid not in qs_by_uid or not isinstance(fix, dict):
                    continue
                q = qs_by_uid[uid]
                if "solution" in fix and fix["solution"]:
                    q["solution"] = str(fix["solution"]).strip()
                if "answer" in fix and fix["answer"] is not None and str(fix["answer"]).strip():
                    q["answer"] = str(fix["answer"]).strip()
                stats["enrichment_solutions_backfill"] += 1

        qfix_path = enrich_dir / "question_fixes.json"
        if qfix_path.is_file():
            qfix_data = _extract_overrides_mapping(load_json_override(qfix_path, dict), qfix_path)
            for uid, fix in sorted(qfix_data.items()):
                if uid.startswith("_") or uid not in qs_by_uid or not isinstance(fix, dict):
                    continue
                q = qs_by_uid[uid]
                for field in ("body", "answer", "solution", "section", "primary_category", "difficulty"):
                    if field in fix and fix[field] is not None:
                        q[field] = fix[field]
                if "options" in fix and isinstance(fix["options"], list):
                    q["options"] = fix["options"]
                if "subtags" in fix and isinstance(fix["subtags"], list):
                    q["subtags"] = fix["subtags"]
                if "section" in fix:
                    q["question_type"] = infer_question_type(q["section"])
                    q["section_tag"] = infer_section_tag(q["section"])
                stats["enrichment_question_fixes"] += 1

    # 5. Post-Overlay Strict Invariants (applied across ALL questions!)
    for q in questions:
        # Normalize math & image paths across all fields (catches any override/backfill edge cases)
        q["body"] = normalize_math_and_images(q["body"], img_case_map)
        q["options"] = [normalize_math_and_images(str(o), img_case_map) for o in q["options"]]
        q["answer"] = clean_answer_hygiene(normalize_math_and_images(q["answer"], img_case_map), q["section"])
        q["solution"] = _dedup_trailing_answer_line(normalize_math_and_images(q["solution"], img_case_map))

        # Re-normalize images_json paths strictly against disk
        norm_imgs: list[dict[str, str]] = []
        seen_img: set[str] = set()
        for item in q["images"]:
            p = resolve_image_path(item.get("path", ""), img_case_map)
            if p and p.lower() not in seen_img:
                seen_img.add(p.lower())
                norm_imgs.append({"type": item.get("type", "bitmap"), "path": p})
        # Also include any stem/option <img> added by overrides
        for src in RE_IMG_SRC.findall(q["body"]):
            p = resolve_image_path(src, img_case_map)
            if p and p.lower() not in seen_img:
                seen_img.add(p.lower())
                norm_imgs.append({"type": "bitmap", "path": p})
        for opt in q["options"]:
            for src in RE_IMG_SRC.findall(opt):
                p = resolve_image_path(src, img_case_map)
                if p and p.lower() not in seen_img:
                    seen_img.add(p.lower())
                    norm_imgs.append({"type": "bitmap", "path": p})

        q["images"] = norm_imgs
        q["has_image"] = 1 if norm_imgs else 0
        q["has_solution_image"] = 1 if RE_IMG_SRC.search(q["solution"]) else 0

        # Enforce strict primary_category -> allowed_subtags invariant!
        cat = q["primary_category"]
        if cat in allowed_subtags:
            allowed = allowed_subtags[cat]
            valid_st: list[str] = []
            for st in q["subtags"]:
                if st in allowed and st not in valid_st:
                    valid_st.append(st)
            if not valid_st:
                clean_txt = strip_html_for_taxonomy(q["body"] + " " + q["solution"])
                valid_st = derive_subtags_for_category(cat, clean_txt, allowed_subtags)
                stats["subtag_repaired"] += 1
            if valid_st != q["subtags"]:
                q["subtags"] = valid_st
        else:
            # If still 综合题 (only when enrichment not yet present), keep empty list
            q["subtags"] = []

    return dict(stats)

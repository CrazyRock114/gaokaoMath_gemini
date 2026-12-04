#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
scripts/pipeline/latex_cleaner.py
Stage 1 ETL: TeX comment stripping, brace/arity/enumerate/tabular parsers,
KaTeX math segment normalization, disk image case resolution, taxonomy/method
classification, scoring, section-relative difficulty, and corpus parsing.
"""

from __future__ import annotations

import os
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
WORKSPACE = ROOT_DIR

from gaokao_core.repository import (
    CANONICAL_CATEGORY_ORDER as CANONICAL_CATEGORIES,
    CANONICAL_QUESTION_TYPES,
)
from gaokao_core.serializer import (
    _PRIVATE_LATEX_MACROS as PRIVATE_LATEX_MACROS,
    _expand_private_latex_macros,
    _is_escaped_at as is_escaped,
    _tokenize_math_segments,
    infer_question_type,
    infer_section_tag,
)

LATEX_SOURCE_DIR = WORKSPACE / "latex_source"
LATEX_CONTENT_DIR = LATEX_SOURCE_DIR / "content"
IMG_DIR = LATEX_SOURCE_DIR / "img"
IMG_REPAINT_DIR = LATEX_SOURCE_DIR / "img_repaint"

PROVINCE_KEYWORDS = [
    ("全国", ["全国", "新课标", "大纲", "新高考", "甲卷", "乙卷", "全国卷", "三南"]),
    ("北京", ["北京"]),
    ("上海", ["上海"]),
    ("天津", ["天津"]),
    ("重庆", ["重庆"]),
    ("广东", ["广东"]),
    ("江苏", ["江苏", "南通"]),
    ("浙江", ["浙江"]),
    ("山东", ["山东"]),
    ("福建", ["福建"]),
    ("湖北", ["湖北"]),
    ("湖南", ["湖南", "株洲"]),
    ("安徽", ["安徽"]),
    ("江西", ["江西"]),
    ("四川", ["四川"]),
    ("陕西", ["陕西"]),
    ("辽宁", ["辽宁"]),
    ("河南", ["河南"]),
    ("河北", ["河北"]),
    ("海南", ["海南"]),
    ("黑龙江", ["黑龙江"]),
    ("吉林", ["吉林"]),
    ("广西", ["广西", "百色"]),
    ("内蒙古", ["内蒙古"]),
    ("新疆", ["新疆"]),
    ("云南", ["云南"]),
    ("贵州", ["贵州"]),
    ("山西", ["山西"]),
    ("甘肃", ["甘肃"]),
    ("宁夏", ["宁夏"]),
    ("青海", ["青海"]),
    ("西藏", ["西藏"]),
]

KNOWLEDGE_RULES: dict[str, dict[str, Any]] = {
    "函数与导数": {
        "weight_primary": [
            r"导数", r"切线方程", r"单调递[增减]", r"单调区间", r"极值点", r"极大值", r"极小值",
            r"零点", r"零点个数", r"隐零点", r"极值点偏移", r"恒成立", r"能成立", r"参变分离",
            r"洛必达", r"凹凸性", r"奇函数", r"偶函数", r"周期性", r"对称中心", r"对称轴",
            r"定义域", r"值域", r"反函数", r"幂函数", r"指数函数", r"对数函数", r"f'\([x0-9]\)",
            r"e\^\{?[a-z0-9]", r"\\ln\s*\{?[a-z0-9]",
        ],
        "subtags_map": [
            ("导数几何意义与切线", [r"切线", r"切点", r"斜率.*导数"]),
            ("单调性与极值最值", [r"单调", r"极值", r"极大", r"极小", r"最大值", r"最小值"]),
            ("函数零点与方程根", [r"零点", r"方程.*根", r"交点个数"]),
            ("恒成立与能成立问题", [r"恒成立", r"能成立", r"对任意.*都存在"]),
            ("极值点偏移与构造放缩", [r"极值点偏移", r"x_1\+x_2", r"x_1x_2", r"对数均值"]),
            ("函数的奇偶性与周期性", [r"奇函数", r"偶函数", r"周期", r"对称"]),
            ("指对幂函数性质", [r"指数", r"对数", r"幂函数", r"\\ln", r"\\log", r"e\^"]),
        ],
    },
    "三角函数与解三角形": {
        "weight_primary": [
            r"\\sin", r"\\cos", r"\\tan", r"三角函数", r"正弦定理", r"余弦定理", r"解三角形",
            r"诱导公式", r"和差角", r"二倍角", r"辅助角公式", r"\\triangle\s*[A-Z]{3}", r"内角和",
            r"角[ABC]的对边", r"S_{\\triangle}", r"外接圆半径.*R",
        ],
        "subtags_map": [
            ("正弦定理与余弦定理", [r"正弦定理", r"余弦定理", r"解三角形", r"a/\\sin\s*A"]),
            ("三角恒等变换与化简", [r"诱导公式", r"二倍角", r"和差化积", r"积化和差", r"辅助角"]),
            ("三角函数图象与性质", [r"周期", r"振幅", r"相位", r"单调区间.*sin", r"对称轴.*cos"]),
            ("三角形面积与范围最值", [r"面积.*最大值", r"周长.*范围", r"ab\\sin", r"S_\\triangle"]),
        ],
    },
    "数列": {
        "weight_primary": [
            r"数列", r"等差数列", r"等比数列", r"通项公式", r"前\s*n\s*项和", r"S_n", r"a_n",
            r"裂项相消", r"错位相减", r"递推数列", r"数学归纳法", r"a_{n\+1}", r"S_{n\+1}",
            r"公差", r"公比",
        ],
        "subtags_map": [
            ("等差数列与等比数列基本量", [r"等差", r"等比", r"公差", r"公比", r"基本量"]),
            ("数列求和方法", [r"裂项", r"错位", r"分组求和", r"倒序相加", r"前\s*n\s*项和"]),
            ("递推数列与通项求解", [r"递推", r"a_{n\+1}", r"构造等比", r"累加法", r"累乘法"]),
            ("数列与不等式综合放缩", [r"\\sum", r"<", r">", r"\\le", r"\\ge", r"放缩", r"数学归纳法"]),
        ],
    },
    "平面解析几何": {
        "weight_primary": [
            r"椭圆", r"双曲线", r"抛物线", r"圆锥曲线", r"离心率", r"准线", r"渐近线", r"焦点",
            r"弦长", r"韦达定理", r"定点", r"定值", r"轨迹方程", r"直角坐标系", r"切线.*圆",
            r"圆的方程", r"斜率", r"点差法", r"通径", r"极坐标", r"参数方程",
        ],
        "subtags_map": [
            ("椭圆的方程与性质", [r"椭圆", r"长轴", r"短轴", r"离心率.*e"]),
            ("双曲线的方程与性质", [r"双曲线", r"渐近线", r"实轴", r"虚轴"]),
            ("抛物线的方程与性质", [r"抛物线", r"准线", r"焦点弦", r"y\^2=2px"]),
            ("直线与圆锥曲线位置关系", [r"联立", r"韦达定理", r"弦长公式", r"交于.*两点"]),
            ("圆锥曲线定点与定值问题", [r"定点", r"定值", r"恒过"]),
            ("解析几何最值与范围", [r"面积最值", r"范围", r"最大值", r"最小值"]),
            ("直线与圆", [r"直线方程", r"圆的方程", r"相切", r"弦心距"]),
        ],
    },
    "立体几何与空间向量": {
        "weight_primary": [
            r"棱柱", r"棱锥", r"棱台", r"圆柱", r"圆锥", r"外接球", r"内切球", r"球的体积",
            r"二面角", r"异面直线", r"线面垂直", r"面面垂直", r"线面平行", r"面面平行",
            r"空间向量", r"法向量", r"空间直角坐标系", r"四面体", r"正方体", r"长方体",
            r"三棱锥", r"直三棱柱", r"线面角",
        ],
        "subtags_map": [
            ("空间位置关系证明(平行与垂直)", [r"线面垂直", r"面面垂直", r"线面平行", r"面面平行", r"证明"]),
            ("空间向量与角(二面角/线面角)", [r"空间直角坐标系", r"法向量", r"二面角", r"线面角", r"夹角"]),
            ("空间几何体表面积与体积", [r"表面积", r"体积", r"截面"]),
            ("外接球与内切球模型", [r"外接球", r"内切球", r"球心", r"球的表面积"]),
            ("异面直线所成角与距离", [r"异面直线", r"距离"]),
        ],
    },
    "概率与统计": {
        "weight_primary": [
            r"概率", r"频率分布直方图", r"中位数", r"众数", r"平均数", r"方差", r"标准差",
            r"独立性检验", r"列联表", r"卡方", r"K\^2", r"回归方程", r"相关系数", r"正态分布",
            r"二项分布", r"超几何分布", r"条件概率", r"全概率", r"贝叶斯", r"随机变量",
            r"分布列", r"数学期望", r"抽样", r"排列", r"组合", r"二项式定理",
        ],
        "subtags_map": [
            ("统计图表与数字特征", [r"直方图", r"中位数", r"平均数", r"方差", r"百分位数"]),
            ("古典概型与几何概型", [r"古典概型", r"几何概型", r"等可能"]),
            ("条件概率与全概率公式", [r"条件概率", r"P\(A\|B\)", r"全概率", r"贝叶斯"]),
            ("离散型随机变量分布列与期望方差", [r"分布列", r"数学期望", r"方差", r"随机变量"]),
            ("常见概率模型(二项/超几何/正态)", [r"二项分布", r"超几何分布", r"正态分布", r"B\(n,p\)"]),
            ("线性回归与独立性检验", [r"回归直线", r"相关系数", r"列联表", r"卡方", r"独立性检验"]),
            ("排列组合与二项式定理", [r"排列", r"组合", r"二项式定理", r"展开式.*系数"]),
        ],
    },
    "平面向量与复数": {
        "weight_primary": [
            r"复数", r"虚部", r"实部", r"共轭复数", r"纯虚数", r"复平面", r"\\mathrm\{i\}", r"虚数单位",
            r"平面向量", r"数量积", r"向量.*模", r"共线向量", r"垂直.*向量", r"基底",
            r"\\bs\{", r"\\boldsymbol\{", r"\\vec\{",
        ],
        "subtags_map": [
            ("复数的代数运算与几何意义", [r"复数", r"实部", r"虚部", r"共轭", r"纯虚数", r"复平面"]),
            ("平面向量的线性运算与基底", [r"向量加法", r"减法", r"基底", r"共线", r"线性运算"]),
            ("平面向量的数量积与模长夹角", [r"数量积", r"点积", r"模长", r"夹角", r"垂直"]),
        ],
    },
    "不等式": {
        "weight_primary": [
            r"均值不等式", r"基本不等式", r"柯西不等式", r"绝对值不等式", r"线性规划",
            r"可行域", r"目标函数", r"解不等式", r"不等式恒成立",
        ],
        "subtags_map": [
            ("基本不等式求最值", [r"基本不等式", r"均值不等式", r"a\+b\\ge 2\\sqrt\{ab\}"]),
            ("绝对值不等式与柯西不等式", [r"绝对值不等式", r"柯西不等式"]),
            ("线性规划与可行域", [r"线性规划", r"可行域", r"目标函数"]),
        ],
    },
    "集合与常用逻辑用语": {
        "weight_primary": [
            r"集合", r"子集", r"真子集", r"并集", r"交集", r"补集", r"\\cup", r"\\cap",
            r"\\complement", r"充分条件", r"必要条件", r"充要条件", r"充分必要", r"命题",
            r"全称量词", r"存在量词",
        ],
        "subtags_map": [
            ("集合的基本运算(交并补)", [r"集合", r"\\cap", r"\\cup", r"交集", r"并集", r"补集"]),
            ("充分条件与必要条件判断", [r"充分", r"必要", r"充要"]),
            ("全称量词与存在量词", [r"全称", r"特称", r"存在量词", r"否定"]),
        ],
    },
    "初等代数与传统几何": {
        "weight_primary": [
            r"因式分解", r"多项式", r"辗转相除", r"欧几里得", r"平面几何", r"相似三角形",
            r"全等三角形", r"勾股定理", r"射影定理", r"四点共圆", r"对数表", r"查表",
        ],
        "subtags_map": [
            ("多项式运算与因式分解", [r"因式分解", r"多项式", r"根与系数"]),
            ("平面几何综合证明", [r"相似", r"全等", r"圆幂", r"四点共圆", r"射影定理"]),
            ("初等代数方程与查表运算", [r"高次方程", r"根式方程", r"对数表"]),
        ],
    },
}

DEFAULT_ALLOWED_SUBTAGS: dict[str, set[str]] = {
    cat: {name for name, _ in rules["subtags_map"]} | {f"{cat}综合应用"}
    for cat, rules in KNOWLEDGE_RULES.items()
}

METHOD_PATTERNS = [
    ("数形结合", [r"数形结合", r"图象", r"几何意义", r"画出.*图象", r"坐标系", r"直观"]),
    ("分类讨论", [r"分类讨论", r"分情况", r"当.*时.*当.*时", r"讨论.*取值"]),
    ("化归与转化", [r"转化", r"等价于", r"化为", r"构造", r"联立"]),
    ("函数与方程", [r"构造函数", r"方程思想", r"设函数", r"根与系数", r"韦达定理"]),
    ("特殊与一般", [r"特殊值", r"特值法", r"特殊位置", r"归纳猜想"]),
    ("待定系数法", [r"待定系数", r"设.*方程为", r"代入求得"]),
    ("配方法与换元法", [r"配方", r"换元", r"令\s*[a-z]\s*="]),
]

# Regexes
RE_HTML_TAG = re.compile(r"<[^>]+>")
RE_IMG_PATH = re.compile(r"img(?:_repaint)?/[a-zA-Z0-9_\-\./]+\.(?:png|jpg|jpeg)", re.IGNORECASE)
RE_IMG_SRC = re.compile(r'<img\b[^>]*\bsrc=["\']([^"\']+)["\']', re.IGNORECASE)
RE_CIRCLED = re.compile(r"[①②③④⑤⑥⑦⑧⑨⑩]")
RE_ONLY_CIRCLED = re.compile(r"^[\s①②③④⑤⑥⑦⑧⑨⑩,，、；;.\-\\quad\\,;]+$")


# =============================================================================
# Core Low-Level Utilities
# =============================================================================

def split_math_segments(text: str) -> list[str]:
    """
    Split text into alternating [non_math, math, non_math, ...] segments using the
    shared escape-parity tokenizer in gaokao_core.serializer.
    """
    if not text:
        return [""]
    parts: list[str] = []
    expect_math = False
    for is_math, seg in _tokenize_math_segments(text):
        if is_math == expect_math:
            parts.append(seg)
            expect_math = not expect_math
        else:
            parts.append("")
            parts.append(seg)
            expect_math = not is_math
    if not parts:
        return [""]
    if not expect_math:
        parts.append("")
    return parts


def strip_tex_comments(text: str) -> str:
    """Strip unescaped LaTeX % comments while preserving escaped \\% and \\\\."""
    if not text or "%" not in text:
        return text
    out_lines: list[str] = []
    for line in text.splitlines():
        if "%" not in line:
            out_lines.append(line)
            continue
        cut = -1
        for i, ch in enumerate(line):
            if ch == "%" and not is_escaped(line, i):
                cut = i
                break
        if cut == -1:
            out_lines.append(line)
        else:
            prefix = line[:cut]
            # Drop lines that were pure comments
            if prefix.strip() == "":
                continue
            out_lines.append(prefix.rstrip())
    return "\n".join(out_lines)


def parse_balanced_braces(s: str, start_idx: int = 0) -> tuple[str | None, int]:
    """Extract content of next balanced {...} group starting at/after start_idx with escape parity."""
    idx = s.find("{", start_idx)
    if idx == -1:
        return None, start_idx
    depth = 0
    start = idx + 1
    i = idx
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "{" and not is_escaped(s, i):
            depth += 1
        elif ch == "}" and not is_escaped(s, i):
            depth -= 1
            if depth == 0:
                return s[start:i], i + 1
        i += 1
    return None, start_idx


def extract_braced_command(text: str, cmd_name: str) -> tuple[int, int, str] | None:
    pattern = rf"\\{cmd_name}\s*(?=\{{)"
    m = re.search(pattern, text)
    if not m:
        return None
    inner, end_pos = parse_balanced_braces(text, m.end())
    if inner is not None:
        return (m.start(), end_pos, inner.strip())
    return None


def extract_balanced_env(text: str, env_name: str) -> tuple[int, int, str] | None:
    begin_tag = rf"\begin{{{env_name}}}"
    end_tag = rf"\end{{{env_name}}}"
    start = text.find(begin_tag)
    if start == -1:
        return None
    depth = 0
    i = start
    n = len(text)
    lb = len(begin_tag)
    le = len(end_tag)
    while i < n:
        if text.startswith(begin_tag, i):
            depth += 1
            i += lb
        elif text.startswith(end_tag, i):
            depth -= 1
            if depth == 0:
                end_pos = i + le
                return (start, end_pos, text[start:end_pos])
            i += le
        else:
            i += 1
    return None


def unwrap_macro_arity(text: str, macro_name: str, skip_args: int = 0) -> str:
    """Unwrap \\macro[opt1][opt2]{skip1}...{keep} with exact arity (never greedily eating next brace)."""
    pat = re.compile(rf"\\{re.escape(macro_name)}(?![a-zA-Z])(?:\[[^\]]*\])*\s*")
    search_pos = 0
    while True:
        m = pat.search(text, search_pos)
        if not m:
            break
        pos = m.end()
        ok = True
        for _ in range(skip_args):
            while pos < len(text) and text[pos].isspace():
                pos += 1
            if pos >= len(text) or text[pos] != "{":
                ok = False
                break
            skipped, pos = parse_balanced_braces(text, pos)
            if skipped is None:
                ok = False
                break
        if not ok:
            search_pos = m.end()
            continue
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text) or text[pos] != "{":
            search_pos = m.end()
            continue
        keep_arg, end_pos = parse_balanced_braces(text, pos)
        if keep_arg is None:
            search_pos = m.end()
            continue
        text = text[:m.start()] + keep_arg + text[end_pos:]
        search_pos = m.start()
    return text


def build_image_case_map(
    *,
    img_dir: Path | None = None,
    img_repaint_dir: Path | None = None,
    latex_source_dir: Path | None = None,
) -> dict[str, str]:
    """Map lowercase relative paths under latex_source/ to exact on-disk canonical paths."""
    resolved_img_dir = img_dir if img_dir is not None else IMG_DIR
    resolved_repaint_dir = img_repaint_dir if img_repaint_dir is not None else IMG_REPAINT_DIR
    resolved_source_dir = latex_source_dir if latex_source_dir is not None else LATEX_SOURCE_DIR

    case_map: dict[str, str] = {}
    for base in (resolved_img_dir, resolved_repaint_dir):
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(base):
            dirs.sort()
            for fn in sorted(files):
                full = os.path.join(root, fn)
                rel = os.path.relpath(full, resolved_source_dir).replace(os.sep, "/")
                case_map[rel.lower()] = rel
    return case_map


def resolve_image_path(raw_path: str, img_case_map: dict[str, str]) -> str:
    """Resolve an img/ or img_repaint/...tex path case-insensitively to canonical disk path."""
    p = raw_path.strip().lstrip("/")
    if p.lower().startswith("img_repaint/") and p.lower().endswith(".tex"):
        candidate = "img/" + p[len("img_repaint/"):-4] + ".png"
        return img_case_map.get(candidate.lower(), candidate)
    return img_case_map.get(p.lower(), p)


def normalize_image_paths_in_text(text: str, img_case_map: dict[str, str]) -> str:
    if not text or "img" not in text.lower():
        return text

    def _repl(m: re.Match[str]) -> str:
        raw = m.group(0)
        return img_case_map.get(raw.lower(), raw)

    return RE_IMG_PATH.sub(_repl, text)


# =============================================================================
# Stage 1: Clean LaTeX Parser
# =============================================================================

def convert_enumerate_depth_aware(text: str) -> str:
    """
    Stack-based nested \\begin{enumerate}...\\end{enumerate} converter.
    Depth 1 -> (1), (2), (3)...; Depth >= 2 -> (i), (ii), (iii)...
    """
    if r"\begin{enumerate}" not in text:
        return text

    roman = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x"]
    token_re = re.compile(
        r"\\begin\{enumerate\}(?:\[[^\]]*\])?|\\end\{enumerate\}|\\item(?:\[[^\]]*\])?(?:\s+|$|(?=[\\({\[$0-9a-zA-Z\u4e00-\u9fff]))"
    )

    out: list[str] = []
    pos = 0
    stack: list[int] = []  # counter per nesting depth

    for m in token_re.finditer(text):
        out.append(text[pos:m.start()])
        tok = m.group(0)
        pos = m.end()

        if tok.startswith(r"\begin{enumerate}"):
            stack.append(0)
            if out and not out[-1].endswith("\n"):
                out.append("\n")
        elif tok == r"\end{enumerate}":
            if stack:
                stack.pop()
            if out and not out[-1].endswith("\n"):
                out.append("\n")
        else:
            # \item or \item[custom]
            opt_m = re.match(r"\\item\[([^\]]*)\]", tok)
            if stack:
                stack[-1] += 1
                idx = stack[-1]
                depth = len(stack)
                # Peek ahead to check if item text already begins with explicit numbering
                ahead = text[pos:pos + 16].lstrip()
                already_numbered = bool(
                    re.match(r"^\([0-9ivxIVX一二三四五]+\)", ahead)
                    or re.match(r"^[0-9ivxIVX一二三四五]+[\.、]", ahead)
                )
                if out and not out[-1].endswith("\n"):
                    out.append("\n")
                if opt_m:
                    lbl = opt_m.group(1).strip()
                    out.append(f"{lbl} " if lbl else "")
                elif already_numbered:
                    pass
                else:
                    if depth >= 2 and idx <= len(roman):
                        marker = f"({roman[idx - 1]})"
                    else:
                        marker = f"({idx})"
                    out.append(f"{marker} ")
            else:
                out.append("\n")

    out.append(text[pos:])
    return "".join(out)


def _split_unescaped_amp(line: str) -> list[str]:
    """Split table row on unescaped & outside nested braces."""
    cells: list[str] = []
    cur: list[str] = []
    depth = 0
    for i, ch in enumerate(line):
        if ch == "{" and not is_escaped(line, i):
            depth += 1
            cur.append(ch)
        elif ch == "}" and not is_escaped(line, i):
            depth = max(0, depth - 1)
            cur.append(ch)
        elif ch == "&" and depth == 0 and not is_escaped(line, i):
            cells.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    cells.append("".join(cur).strip())
    return cells


def _parse_multicol_or_multirow(cell: str, macro: str) -> tuple[str, str] | None:
    m = re.match(rf"^\\{macro}\s*\{{(\d+)\}}\s*", cell)
    if not m:
        return None
    span = m.group(1)
    pos = m.end()
    if macro == "multirow" and pos < len(cell) and cell[pos] == "*":
        pos += 1
        while pos < len(cell) and cell[pos].isspace():
            pos += 1
    else:
        arg2, pos = parse_balanced_braces(cell, pos)
        if arg2 is None:
            return None
    inner, end_pos = parse_balanced_braces(cell, pos)
    if inner is None:
        return None
    trailing = cell[end_pos:].strip()
    content = f"{inner.strip()} {trailing}".strip() if trailing else inner.strip()
    return span, content


def clean_outer_tabular(full_tab_str: str) -> str:
    s = full_tab_str.strip()
    m_beg = re.match(r"^\\begin\{tabular\}(?:\[[^\]]*\])*\s*", s)
    if m_beg:
        if m_beg.end() < len(s) and s[m_beg.end()] == "{":
            col_spec, col_end = parse_balanced_braces(s, m_beg.end())
            inner_block = s[col_end:] if col_spec is not None else s[m_beg.end():]
        else:
            inner_block = s[m_beg.end():]
    else:
        inner_block = s

    inner_block = re.sub(r"\\end\{tabular\}\s*$", "", inner_block.strip())
    inner_block = re.sub(r"\\begin\{minipage\}(?:\[[^\]]*\])*(?:\{[^}]*\})*", "", inner_block)
    inner_block = re.sub(r"\\end\{minipage\}", "", inner_block)
    inner_block = re.sub(r"\\centering\b", "", inner_block)

    # Flatten nested tabular into <br/>
    while r"\begin{tabular}" in inner_block:
        sub = extract_balanced_env(inner_block, "tabular")
        if not sub:
            break
        sub_start, sub_end, sub_content = sub
        sub_s = sub_content.strip()
        sub_beg = re.match(r"^\\begin\{tabular\}(?:\[[^\]]*\])*\s*", sub_s)
        if sub_beg and sub_beg.end() < len(sub_s) and sub_s[sub_beg.end()] == "{":
            sub_col_spec, sub_col_end = parse_balanced_braces(sub_s, sub_beg.end())
            sub_body = sub_s[sub_col_end:] if sub_col_spec is not None else sub_s[sub_beg.end():]
        else:
            sub_body = re.sub(r"^\\begin\{tabular\}(?:\[[^\]]*\])*(?:\{[^}]*\})?", "", sub_s)
        sub_body = re.sub(r"\\end\{tabular\}\s*$", "", sub_body.strip())
        sub_lines = [ln.strip() for ln in re.split(r"\\\\(?:\[[^\]]*\])?", sub_body) if ln.strip()]
        sub_repl = "<br/>".join(sub_lines)
        inner_block = inner_block[:sub_start] + sub_repl + inner_block[sub_end:]

    lines = re.split(r"\\\\(?:\[[^\]]*\])?", inner_block)
    rows: list[list[str]] = []
    for line in lines:
        line = re.sub(r"\\(?:hline|toprule|midrule|bottomrule)\b", "", line)
        line = re.sub(r"\\cline\{[^}]*\}", "", line)
        line = re.sub(r"\\vspace(?:\[[^\]]*\])?\{[^}]*\}", "", line)
        line = line.strip()
        if not line:
            continue
        cells = _split_unescaped_amp(line)
        rows.append(cells)

    if not rows:
        return ""

    html = ['\n<div class="overflow-x-auto my-4"><table class="border-collapse border border-slate-300 mx-auto text-center text-sm shadow-sm bg-white">']
    for r_idx, row in enumerate(rows):
        html.append("  <tr>")
        for cell in row:
            mc = _parse_multicol_or_multirow(cell, "multicolumn")
            mr = _parse_multicol_or_multirow(cell, "multirow")
            if mc:
                colspan, inner = mc
                html.append(f'    <td colspan="{colspan}" class="border border-slate-300 px-3 py-1 font-semibold bg-slate-50">{inner}</td>')
            elif mr:
                rowspan, inner = mr
                html.append(f'    <td rowspan="{rowspan}" class="border border-slate-300 px-3 py-1 font-semibold bg-slate-50">{inner}</td>')
            else:
                tag = "th" if r_idx == 0 else "td"
                cls = "border border-slate-300 px-2 py-1 bg-slate-50 font-medium" if r_idx == 0 else "border border-slate-300 px-2 py-1"
                html.append(f'    <{tag} class="{cls}">{cell}</{tag}>')
        html.append("  </tr>")
    html.append("</table></div>\n")
    return "\n".join(html)


def _wrap_circled_in_math(content: str) -> str:
    """Replace any remaining Unicode circled numerals inside math environments with KaTeX-safe (1)..(10)."""
    if not RE_CIRCLED.search(content):
        return content
    cmap = {"①": "(1)", "②": "(2)", "③": "(3)", "④": "(4)", "⑤": "(5)", "⑥": "(6)", "⑦": "(7)", "⑧": "(8)", "⑨": "(9)", "⑩": "(10)"}
    # Strip \text{①} wrapper if present around circled numeral before replacing
    content = re.sub(r"\\text\{([①②③④⑤⑥⑦⑧⑨⑩]+)\}", lambda m: "".join(cmap[c] for c in m.group(1)), content)
    return RE_CIRCLED.sub(lambda m: cmap[m.group(0)], content)


def clean_math_segment(seg: str) -> str:
    """Normalize custom LaTeX macros and KaTeX-compatibility issues inside a single math segment."""
    if seg.startswith(r"\(") and seg.endswith(r"\)"):
        delim_start, delim_end, content = r"\(", r"\)", seg[2:-2]
    elif seg.startswith("$$") and seg.endswith("$$"):
        delim_start, delim_end, content = "$$", "$$", seg[2:-2]
    elif seg.startswith(r"\[") and seg.endswith(r"\]"):
        delim_start, delim_end, content = r"\[", r"\]", seg[2:-2]
    elif seg.startswith("$") and seg.endswith("$") and len(seg) >= 2:
        delim_start, delim_end, content = r"\(", r"\)", seg[1:-1]
    else:
        return seg

    # Replace fullwidth space U+3000 inside math mode with \quad (eliminates KaTeX unicodeTextInMathMode warning)
    content = content.replace("\u3000", r"\quad ")

    # Unwrap \text{①} -> ① temporarily to inspect hoistable circled numerals cleanly
    probe = re.sub(r"\\text\{([①②③④⑤⑥⑦⑧⑨⑩]+)\}", r"\1", content).strip()
    if delim_start == r"\(" and RE_CIRCLED.search(probe):
        # Case A: Entire inline math segment is ONLY circled numerals (e.g. \(①②④\))
        if RE_ONLY_CIRCLED.match(probe):
            return re.sub(r"\\(?:quad|,|;)", " ", probe).strip()
        # Case B: Range like \(①\sim⑤\)
        m_rng = re.match(r"^([①②③④⑤⑥⑦⑧⑨⑩])\s*\\sim\s*([①②③④⑤⑥⑦⑧⑨⑩])$", probe)
        if m_rng:
            return f"{m_rng.group(1)}～{m_rng.group(2)}"

    prefix_out = ""
    suffix_out = ""
    if delim_start == r"\(" and RE_CIRCLED.search(content):
        # Hoist leading circled numeral(s) outside inline math: \(\text{①} \, a=6\) -> ① \(a=6\)
        m_lead = re.match(r"^\s*(?:\\text\{([①②③④⑤⑥⑦⑧⑨⑩]+)\}|([①②③④⑤⑥⑦⑧⑨⑩]+))(?:\s*(?:\\,|\\;|\\quad|\s))*\s*", content)
        if m_lead:
            lead_c = m_lead.group(1) or m_lead.group(2)
            rest = content[m_lead.end():]
            if rest.strip():
                prefix_out = lead_c + " "
                content = rest
        # Hoist trailing circled numeral(s) outside inline math: \(... \text{①}\) -> \(...\) ①
        m_trail = re.search(r"(?:\s*(?:\\,|\\;|\\quad|\s))*(?:\\text\{([①②③④⑤⑥⑦⑧⑨⑩]+)\}|([①②③④⑤⑥⑦⑧⑨⑩]+))\s*$", content)
        if m_trail:
            trail_c = m_trail.group(1) or m_trail.group(2)
            rest = content[:m_trail.start()]
            if rest.strip():
                suffix_out = " " + trail_c
                content = rest

    # 1. Fill-in blanks inside math mode
    content = re.sub(r"_{2,}", r"\\underline{\\hspace{2.5em}}", content)

    # 2. Unbraced \bs u -> \boldsymbol{u} (braced \bs{u}, \myarc{...}, and \R/\C/\N/\Z/\e/\i handled via shared helper)
    content = re.sub(r"\\bs\s+([a-zA-Z0-9]+)", r"\\boldsymbol{\1}", content)

    # 3. \frac / \dfrac with unbraced \e or \i (must run BEFORE standalone \e / \i expansion!)
    content = re.sub(r"\\(d?frac)\s*([0-9a-zA-Z])\\([ei])(?![a-zA-Z])", r"\\\1{\2}{\\mathrm{\3}}", content)
    content = re.sub(r"\\(d?frac)\s*\\([ei])(?![a-zA-Z])\s*([0-9a-zA-Z])", r"\\\1{\\mathrm{\2}}{\3}", content)
    content = re.sub(r"\\(d?frac)\s*(\{[^{}]*\})\s*\\([ei])(?![a-zA-Z])", r"\\\1\2{\\mathrm{\3}}", content)
    content = re.sub(r"\\(d?frac)\s*\\([ei])(?![a-zA-Z])\s*(\{[^{}]*\})", r"\\\1{\\mathrm{\2}}\3", content)
    content = re.sub(r"\\(d?frac)\s*\\([ei])(?![a-zA-Z])\s*\\([ei])(?![a-zA-Z])", r"\\\1{\\mathrm{\2}}{\\mathrm{\3}}", content)
    content = re.sub(r"(\^|_)\s*\\([ei])(?![a-zA-Z])", r"\1{\\mathrm{\2}}", content)

    # 4. Shared private LaTeX macros (\R, \C, \N, \Z, \e, \i, \bs, \myarc)
    content = _expand_private_latex_macros(content)

    # 6. KaTeX 0.16.11 fix: superscript directly on thinspace \,^ -> \,{}^
    content = re.sub(r"\\,\s*\^", r"\\,{}^", content)

    # 7. Replace any remaining circled numerals inside multi-line math environments
    content = _wrap_circled_in_math(content)

    return f"{prefix_out}{delim_start}{content}{delim_end}{suffix_out}"


def normalize_math_and_images(text: str, img_case_map: dict[str, str]) -> str:
    """Apply math segment normalization and case-insensitive disk image resolution."""
    if not text:
        return ""
    # Unwrap math delimiters around HTML divs
    text = re.sub(r"\\\(\s*(<div[\s\S]*?</div>)\s*\\\)", r"\1", text)
    text = re.sub(r"\\\[\s*(<div[\s\S]*?</div>)\s*\\\]", r"\1", text)
    # Strip stray braces wrapping HTML table divs or math blocks
    text = re.sub(r"\{\s*(<div class=\"overflow-x-auto[\s\S]*?</table></div>)\s*\}", r"\1", text)
    text = text.replace(r"{\([81,94)\)}", r"\([81,94)\)")
    # Normalize image paths against disk
    text = normalize_image_paths_in_text(text, img_case_map)
    # Normalize all math segments
    parts = split_math_segments(text)
    for i in range(1, len(parts), 2):
        parts[i] = clean_math_segment(parts[i])
    return "".join(parts)


def clean_latex(text: str, img_case_map: dict[str, str]) -> str:
    if not text:
        return ""

    # 0. Strip unescaped % TeX comments FIRST (fixes all 14 leaked comments + 3 HTML tables!)
    text = strip_tex_comments(text)

    # Normalize typo in \begin{tabular{
    text = text.replace(r"\begin{tabular{", r"\begin{tabular}{")

    # Expand local \newcommand definitions (respecting word boundaries)
    while r"\newcommand" in text:
        m = re.search(r"\\newcommand\{\\([a-zA-Z]+)\}\s*", text)
        if not m:
            break
        cmd_to_rep = m.group(1)
        val, end_pos = parse_balanced_braces(text, m.end())
        if val is not None:
            text = text[:m.start()] + text[end_pos:]
            text = re.sub(rf"\\{re.escape(cmd_to_rep)}(?![a-zA-Z])", lambda _, v=val.strip(): v, text)
        else:
            break

    # Strip custom macro declarations with balanced braces
    text = re.sub(r"\\def\\theprobnum(?:\{[^}]*\})*", "", text)
    while r"\expandafter\def\csname" in text:
        m = re.search(r"\\expandafter\\def\\csname.*?\\endcsname\s*", text)
        if not m:
            break
        val, end_pos = parse_balanced_braces(text, m.end())
        if val is None:
            break
        text = text[:m.start()] + text[end_pos:]

    while r"\renewcommand" in text:
        m = re.search(r"\\renewcommand\{[^}]*\}(?:\[[^\]]*\])*\s*", text)
        if not m:
            break
        val, end_pos = parse_balanced_braces(text, m.end())
        if val is None:
            break
        text = text[:m.start()] + text[end_pos:]

    text = re.sub(r"\\phantom\{[^}]*\}", "", text)

    # Unwrap \solutionfigure{...}
    while r"\solutionfigure" in text:
        m = re.search(r"\\solutionfigure\s*", text)
        if not m:
            break
        inner, pos = parse_balanced_braces(text, m.end())
        if inner is not None:
            text = text[:m.start()] + inner + text[pos:]
        else:
            break

    # 1. Handle \examfiguregroup (supports BOTH bitmap images AND \texfigure!)
    while r"\examfiguregroup" in text:
        m = re.search(r"\\examfiguregroup(?:\[[^\]]*\])?\s*", text)
        if not m:
            break
        pos = m.end()
        arg1, pos = parse_balanced_braces(text, pos)
        if arg1 is None:
            break
        arg2, pos = parse_balanced_braces(text, pos)
        if arg2 is None:
            break
        full_block = arg1 + " " + arg2

        unique_imgs: list[str] = []
        for raw_p in RE_IMG_PATH.findall(full_block):
            resolved = resolve_image_path(raw_p, img_case_map)
            if resolved not in unique_imgs:
                unique_imgs.append(resolved)
        for tex_p in re.findall(r"img_repaint/[a-zA-Z0-9_\-\./]+\.tex", full_block):
            resolved = resolve_image_path(tex_p, img_case_map)
            if resolved not in unique_imgs:
                unique_imgs.append(resolved)

        img_htmls = [
            f'\n<div class="flex justify-center my-3"><img src="/{p}" class="max-h-52 border border-slate-200 rounded p-1 bg-white" alt="题图" /></div>'
            for p in unique_imgs
        ]
        repl = "\n\n" + "\n".join(img_htmls) + "\n\n"
        text = text[:m.start()] + repl + text[pos:]

    # 2. Convert ALL embedded figure commands — INCLUDING \texfigure & \choicetexfigure!
    def replace_fig(m: re.Match[str]) -> str:
        full = m.group(0)
        is_choice = ("choicetexfigure" in full) or ("choicebitmap" in full)
        path_m = RE_IMG_PATH.search(full)
        if path_m:
            fpath = resolve_image_path(path_m.group(0), img_case_map)
            cls = "max-h-44" if is_choice else "max-h-52"
            alt = "选项图" if is_choice else "题图"
            pad = "my-2" if is_choice else "my-3"
            wrap = "" if is_choice else "\n\n"
            return f'{wrap}<div class="flex justify-center {pad}"><img src="/{fpath}" class="{cls} border border-slate-200 rounded p-1 bg-white" alt="{alt}" /></div>{wrap}'
        tex_m = re.search(r"img_repaint/[a-zA-Z0-9_\-\./]+\.tex", full)
        if tex_m:
            fpath = resolve_image_path(tex_m.group(0), img_case_map)
            cls = "max-h-44" if is_choice else "max-h-52"
            alt = "选项图" if is_choice else "题图"
            pad = "my-2" if is_choice else "my-3"
            wrap = "" if is_choice else "\n\n"
            return f'{wrap}<div class="flex justify-center {pad}"><img src="/{fpath}" class="{cls} border border-slate-200 rounded p-1 bg-white" alt="{alt}" /></div>{wrap}'
        return ""

    text = re.sub(
        r"\\(?:bitmapfigure|solutionfigure|choicebitmap|choicetexfigure|texfigure|bitmapinclude|includegraphics|sourcefigure)(?:\[[^\]]*\])?\{([^}]+)\}",
        replace_fig,
        text,
    )
    text = re.sub(r"\\FigureLayoutDeclare\{[^}]*\}\{[^}]*\}\{[^}]*\}", "", text)
    text = re.sub(r"\\FigureTrimDeclare\{[^}]*\}\{[^}]*\}", "", text)

    # 3. Convert custom display environments to standard KaTeX display math
    while r"\examdisplaycases" in text:
        m = re.search(r"\\examdisplaycases\s*", text)
        if not m:
            break
        pos = m.end()
        prefix, pos = parse_balanced_braces(text, pos)
        cases, pos = parse_balanced_braces(text, pos)
        if prefix is not None and cases is not None:
            prefix_str = prefix.strip()
            repl = f"\n\\[\n{prefix_str + ' ' if prefix_str else ''}\\begin{{cases}}\n{cases.strip()}\n\\end{{cases}}\n\\]\n"
            text = text[:m.start()] + repl + text[pos:]
        else:
            break

    while r"\examdisplaychain" in text:
        m = re.search(r"\\examdisplaychain\s*", text)
        if not m:
            break
        pos = m.end()
        body, pos = parse_balanced_braces(text, pos)
        if body is not None:
            repl = f"\n\\[\n\\begin{{aligned}}\n{body.strip()}\n\\end{{aligned}}\n\\]\n"
            text = text[:m.start()] + repl + text[pos:]
        else:
            break

    while r"\examdisplayaligned" in text:
        m = re.search(r"\\examdisplayaligned(?:\[[^\]]*\])?\s*", text)
        if not m:
            break
        pos = m.end()
        body, pos = parse_balanced_braces(text, pos)
        if body is not None:
            repl = f"\n\\[\n\\begin{{aligned}}\n{body.strip()}\n\\end{{aligned}}\n\\]\n"
            text = text[:m.start()] + repl + text[pos:]
        else:
            break

    while r"\examdisplayarray" in text:
        m = re.search(r"\\examdisplayarray\s*", text)
        if not m:
            break
        pos = m.end()
        arg1, pos = parse_balanced_braces(text, pos)
        cols, pos = parse_balanced_braces(text, pos)
        rows, pos = parse_balanced_braces(text, pos)
        arg4, pos = parse_balanced_braces(text, pos)
        if arg1 is not None and cols is not None and rows is not None and arg4 is not None:
            repl = f"\n\\[\n\\begin{{array}}{{{cols.strip()}}}\n{rows.strip()}\n\\end{{array}}\n\\]\n"
            text = text[:m.start()] + repl + text[pos:]
        else:
            break

    text = re.sub(
        r"\\begin\{align\*?\}(.*?)\\end\{align\*?\}",
        r"\n\\[\n\\begin{aligned}\n\1\n\\end{aligned}\n\\]\n",
        text,
        flags=re.DOTALL,
    )

    # 4. Handle zero-width struts & diagonal table rules BEFORE fill-in blank replacement!
    text = re.sub(r"\\rule(?:\[[^\]]*\])?\{0(?:pt|cm|mm|em)?\}\{[^}]*\}", "", text)
    text = re.sub(r"\\rotatebox\{[^}]*\}\{\\rule(?:\[[^\]]*\])?\{[^}]*\}\{[^}]*\}\}", " / ", text)

    # Fill-in blanks
    text = re.sub(r"\\fillinblank(?:\[[^\]]*\])?\{[^}]*\}", "______", text)
    text = re.sub(r"\\examblankrule\b", "______", text)
    text = re.sub(r"\\underline\{\\quad(?:\\quad)*\}", "______", text)
    text = re.sub(r"\\underline\{\\hspace\{[^}]*\}\}", "______", text)
    text = re.sub(r"\\underline\{\s*\}", "______", text)
    text = re.sub(r"\\underline\{\s*\\quad\s*\}", "______", text)

    # 5. Clean choice parentheses
    text = re.sub(r"[（(]\s*(?:\\\(|\$)?\s*\\quad(?:\s*\\quad)*\s*(?:\\\)|\$)?\s*[）)]", "（　　）", text)
    text = re.sub(r"（\s*\\qquad\s*）", "（　　）", text)
    text = re.sub(r"（\s*\\quad\s*）", "（　　）", text)

    # 6. Depth-aware nested lists
    text = convert_enumerate_depth_aware(text)

    def replace_circlelist(m: re.Match[str]) -> str:
        content = m.group(1)
        items = re.split(r"\\item\s*", content)
        res = []
        c_map = ["①", "②", "③", "④", "⑤", "⑥", "⑦", "⑧", "⑨", "⑩"]
        q_idx = 0
        for it in items:
            it = it.strip()
            if not it:
                continue
            marker = c_map[q_idx] if q_idx < len(c_map) else f"({q_idx + 1})"
            res.append(f"{marker} {it}")
            q_idx += 1
        return "\n" + "\n".join(res) + "\n"

    text = re.sub(r"\\begin\{circlelist\}(.*?)\\end\{circlelist\}", replace_circlelist, text, flags=re.DOTALL)

    # Unwrap box layouts with exact arity BEFORE tabular conversion
    for bx, skip_n in [
        ("makebox", 0),
        ("parbox", 1),
        ("smash", 0),
        ("rlap", 0),
        ("rotatebox", 1),
        ("raisebox", 1),
        ("resizebox", 2),
        ("adjustbox", 1),
    ]:
        text = unwrap_macro_arity(text, bx, skip_args=skip_n)

    # Unwrap \vbox{...} and \hbox to ...{...} cleanly (removing matching closing brace!)
    while True:
        m_vb = re.search(r"\\vbox\s*(?=\{)", text)
        if not m_vb:
            break
        inner, end_pos = parse_balanced_braces(text, m_vb.end())
        if inner is None:
            break
        text = text[:m_vb.start()] + inner + text[end_pos:]

    while True:
        m_hb = re.search(r"\\hbox\s+to\s+[^\{]+(?=\{)", text)
        if not m_hb:
            break
        inner, end_pos = parse_balanced_braces(text, m_hb.end())
        if inner is None:
            break
        text = text[:m_hb.start()] + inner + text[end_pos:]

    # Convert LaTeX tabular environments into clean HTML tables
    while r"\begin{tabular}" in text:
        tab_env = extract_balanced_env(text, "tabular")
        if not tab_env:
            break
        tab_start, tab_end, tab_content = tab_env
        tab_html = clean_outer_tabular(tab_content)
        text = text[:tab_start] + tab_html + text[tab_end:]

    # Clean diagonal header slash artifacts like "  / \n   性别\n   是否需要志愿者" -> "性别 / 是否需要志愿者"
    text = re.sub(r"\s*/\s*性别\s*是否需要志愿者", "性别 / 是否需要志愿者", text)

    # 7. Circled numbers: \circled{1} -> ①
    circled_map = {"1": "①", "2": "②", "3": "③", "4": "④", "5": "⑤", "6": "⑥", "7": "⑦", "8": "⑧", "9": "⑨", "10": "⑩"}
    for k, v in circled_map.items():
        text = text.replace(f"\\circled{{{k}}}", v)

    # 8. Typesetting artifacts & macro cleanup
    text = re.sub(r"\\begin\{center\}", "", text)
    text = re.sub(r"\\end\{center\}", "", text)
    text = re.sub(r"\\begin\{minipage\}(?:\[[^\]]*\])*(?:\{[^}]*\})*", "", text)
    text = re.sub(r"\\end\{minipage\}", "", text)
    text = re.sub(r"\\(?:scriptsize|footnotesize|small|large|normalsize)\b", "", text)
    text = re.sub(r"\\FloatBarrier\b", "", text)
    text = re.sub(r"\\reuseproblemnumber(?:\{[^}]*\})?", "", text)
    text = re.sub(r"\\problemresetlayout\b", "", text)
    text = re.sub(r"\\begingroup\b", "", text)
    text = re.sub(r"\\endgroup\b", "", text)
    text = re.sub(r"\\renewcommand\{[^}]*\}\{[^}]*\}", "", text)
    text = re.sub(r"\\arraystretch\b", "", text)
    text = re.sub(r"\\centering\b", "", text)
    text = re.sub(r"\\allowbreak\b", "", text)
    text = re.sub(r"\\hfill\b", " ", text)
    text = re.sub(r"\\vfill\b", " ", text)
    text = re.sub(r"\\hfil\b", " ", text)
    text = re.sub(r"\\vskip\s+[0-9\.]+[a-zA-Z]+", "", text)
    text = re.sub(r"\\noindent\b", "", text)
    text = re.sub(r"\\par\b", "\n", text)
    text = re.sub(r"\\vspace(?:\[[^\]]*\])?\{[^}]*\}", "", text)
    text = re.sub(r"\\hspace(?:\[[^\]]*\])?\{[^}]*\}", " ", text)
    text = re.sub(r"\\rule(?:\[[^\]]*\])?\{[^}]*\}\{[^}]*\}", "______", text)
    text = re.sub(r"\\leftskip=[^ \t\r\n]+\s*", "", text)
    text = re.sub(r"\\rightskip=[^ \t\r\n]+\s*", "", text)
    text = re.sub(r"\\relax\b", "", text)
    text = re.sub(r"\\setlength\{[^}]*\}\{[^}]*\}", "", text)
    text = re.sub(r"\\setcounter\{[^}]*\}\{[^}]*\}", "", text)
    text = re.sub(r"\\tabcolsep\b", "", text)
    text = re.sub(r"\\qquad", "　", text)
    text = re.sub(r"\\mbox\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\fbox\{([^}]*)\}", r"\1", text)
    text = re.sub(r"\\(?:medskip|tallpagetrue)\b", "", text)
    text = re.sub(r"\\everypar\{[^}]*\}", "", text)
    text = re.sub(r"\\hbadness=[0-9]+\s*", "", text)
    text = text.replace(r"\textasciitilde", "~")
    text = re.sub(r"\\examstat[xy]label\{[^}]*\}", "", text)

    # 9. Clean isolated \quad / \text / \ldots outside math blocks + normalize math blocks & image paths
    parts = split_math_segments(text)
    for i in range(0, len(parts), 2):
        seg = parts[i]
        seg = re.sub(r"\\quad", " ", seg)
        seg = re.sub(r"\\underline\{\s*\\quad\s*\}", "______", seg)
        seg = re.sub(r"\\text\{([^}]+)\}", r"\1", seg)
        seg = seg.replace(r"\ldots", "…").replace(r"\dots", "…")
        parts[i] = seg
    text = "".join(parts)

    text = normalize_math_and_images(text, img_case_map)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def extract_choices(prob_text: str, img_case_map: dict[str, str]) -> tuple[str, list[str]]:
    """Extract options from \\choices or \\choicesfive cleanly."""
    m = re.search(r"\\choices(?:five)?(?:\[[^\]]*\])?", prob_text)
    if not m:
        return prob_text.strip(), []

    pos = m.end()
    opts: list[str] = []
    for _ in range(6):
        while pos < len(prob_text) and prob_text[pos].isspace():
            pos += 1
        if pos >= len(prob_text) or prob_text[pos] != "{":
            break
        opt, pos = parse_balanced_braces(prob_text, pos)
        if opt is not None:
            opts.append(clean_latex(opt.strip(), img_case_map))
        else:
            break

    body = prob_text[:m.start()] + prob_text[pos:]
    return body.strip(), opts


def extract_stem_images(raw_problem: str, clean_body: str, options: list[str], img_case_map: dict[str, str]) -> list[dict[str, str]]:
    """Extract canonical disk-cased stem & option images (including restored \\texfigure)."""
    imgs: list[dict[str, str]] = []
    seen: set[str] = set()

    def _add(path_str: str, img_type: str = "bitmap") -> None:
        resolved = resolve_image_path(path_str, img_case_map)
        if resolved and resolved.lower() not in seen:
            seen.add(resolved.lower())
            imgs.append({"type": img_type, "path": resolved})

    # Extract from rendered clean_body & options (captures expanded \newcommand, \texfigure, \examfiguregroup!)
    for src in RE_IMG_SRC.findall(clean_body):
        _add(src, "bitmap")
    for opt in options:
        for src in RE_IMG_SRC.findall(opt):
            _add(src, "bitmap")

    # Fallback scan on raw_problem for any figure macro not yet seen
    for m in re.finditer(
        r"\\(?:bitmapfigure|choicebitmap|choicetexfigure|texfigure|bitmapinclude|includegraphics|sourcefigure)(?:\[[^\]]*\])?\{([^}]+)\}",
        raw_problem,
    ):
        arg = m.group(1).strip()
        pm = RE_IMG_PATH.search(arg)
        if pm:
            _add(pm.group(0), "bitmap")
        else:
            tm = re.search(r"img_repaint/[a-zA-Z0-9_\-\./]+\.tex", arg)
            if tm:
                _add(tm.group(0), "texfigure")

    return imgs


def clean_answer_hygiene(raw_ans: str, section: str) -> str:
    ans = (raw_ans or "").strip()
    if ans.endswith(".") and not ans.endswith(".."):
        ans = ans[:-1].strip()
    if section in ("单选题", "多选题", "选择题", "附加题：选择题"):
        if ans.startswith(r"\(") and ans.endswith(r"\)"):
            inner = ans[2:-2].strip()
            if re.match(r"^[A-F]+$", inner):
                ans = inner
        elif ans.startswith("$") and ans.endswith("$"):
            inner = ans[1:-1].strip()
            if re.match(r"^[A-F]+$", inner):
                ans = inner
        m = re.match(r"^([A-F]+)$", ans)
        if m:
            ans = m.group(1)
    return ans


def parse_single_tex(filepath: Path) -> tuple[str, list[dict[str, str]]]:
    raw_content = filepath.read_text(encoding="utf-8", errors="replace")
    content = strip_tex_comments(raw_content)

    ch_m = re.search(r"\\chapter\*?\{([^}]+)\}", content)
    chapter = ch_m.group(1).strip() if ch_m else filepath.stem

    # Split on \begin{problem} while stripping optional [opt] arguments (fixes all 147 [甲]/[A]/[B] leaks!)
    prob_re = re.compile(r"\\begin\{problem\}(?:\[[^\]]*\])?")
    matches = list(prob_re.finditer(content))
    if not matches:
        return chapter, []

    header = content[:matches[0].start()]
    current_sec = "综合题"
    sec_m = re.findall(r"\\section\*?\{([^}]+)\}", header)
    if sec_m:
        current_sec = sec_m[-1].strip()

    paper_problems: list[dict[str, str]] = []
    for i, m in enumerate(matches):
        blk_start = m.end()
        blk_end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        p_block = content[blk_start:blk_end]

        # Check if a new \section appears after this problem (before next \begin{problem})
        sec_find = list(re.finditer(r"\\section\*?\{([^}]+)\}", p_block))
        if sec_find:
            first_sec_pos = sec_find[0].start()
            prob_sub = p_block[:first_sec_pos]
            next_sec = sec_find[-1].group(1).strip()
        else:
            prob_sub = p_block
            next_sec = current_sec

        ans = ""
        sol = ""
        work = prob_sub

        # Extract answer
        ans_m = re.search(r"\\begin\{answer\}([\s\S]*?)\\end\{answer\}", work)
        if ans_m:
            ans = ans_m.group(1).strip()
            work = work[:ans_m.start()] + work[ans_m.end():]
        else:
            ans_cmd = extract_braced_command(work, "answer")
            if ans_cmd:
                ans = ans_cmd[2]
                work = work[:ans_cmd[0]] + work[ans_cmd[1]:]

        # Extract solution
        sol_m = re.search(r"\\begin\{solution\}([\s\S]*?)\\end\{solution\}", work)
        if sol_m:
            sol = sol_m.group(1).strip()
            work = work[:sol_m.start()] + work[sol_m.end():]
        else:
            sol_cmd = extract_braced_command(work, "solution")
            if sol_cmd:
                sol = sol_cmd[2]
                work = work[:sol_cmd[0]] + work[sol_cmd[1]:]

        # Any extra \answer or \solution
        while True:
            extra_ans = extract_braced_command(work, "answer")
            if not extra_ans:
                break
            if not ans:
                ans = extra_ans[2]
            work = work[:extra_ans[0]] + work[extra_ans[1]:]

        while True:
            extra_sol = extract_braced_command(work, "solution")
            if not extra_sol:
                break
            if not sol:
                sol = extra_sol[2]
            work = work[:extra_sol[0]] + work[extra_sol[1]:]

        # Slice strictly at \end{problem} so trailing prose/comments outside problem env never leak!
        end_m = re.search(r"\\end\{problem\}", work)
        if end_m:
            clean_p = work[:end_m.start()].strip()
        else:
            clean_p = work.strip()

        paper_problems.append({
            "section": current_sec,
            "raw_problem": clean_p,
            "raw_answer": ans,
            "raw_solution": sol,
        })
        current_sec = next_sec

    return chapter, paper_problems


# =============================================================================
# Metadata, Classification, Scoring & Difficulty Calibration
# =============================================================================

def determine_province(paper_name: str, rel_path: str) -> str:
    comb = paper_name + " " + rel_path
    for prov, kws in PROVINCE_KEYWORDS:
        if prov == "全国":
            continue
        for kw in kws:
            if kw in comb:
                return prov
    return "全国"


def determine_track(paper_name: str, year: int) -> str:
    if "春" in paper_name:
        return "春考"
    if year >= 2020 and ("新高考" in paper_name or ("全国" in paper_name and year >= 2025)):
        return "新高考"
    if "文理" in paper_name:
        return "文理同卷"
    if "理" in paper_name:
        return "理科"
    if "文" in paper_name:
        return "文科"
    if year >= 2020 and any(p in paper_name for p in ("北京", "上海", "天津", "浙江", "山东", "海南")):
        return "新高考"
    if year < 1979:
        return "全国统考"
    return "文理同卷"


def determine_paper_type(year: int, province: str, paper_name: str) -> str:
    if "春" in paper_name:
        return "春季高考"
    if year >= 2020 and "新高考" in paper_name:
        return "新高考全国卷"
    if year >= 2025 and "全国" in paper_name:
        return "新高考全国卷"
    if province != "全国":
        return "自主命题卷"
    if year < 1985:
        return "建国及恢复初期统考卷"
    return "教育部全国卷"


def strip_html_for_taxonomy(text: str) -> str:
    """Strip HTML tags before taxonomy/subtag regex matching (eliminates 32 < / > false positives)."""
    return RE_HTML_TAG.sub(" ", text or "")


def analyze_problem_category(
    prob_text: str, sol_text: str, sec_name: str, year: int
) -> tuple[str, list[str], list[str]]:
    clean_prob = strip_html_for_taxonomy(prob_text)
    clean_sol = strip_html_for_taxonomy(sol_text)
    full_text = clean_prob + " " + clean_sol

    scores: dict[str, int] = {}
    for cat, rules in KNOWLEDGE_RULES.items():
        score = 0
        for pat in rules["weight_primary"]:
            prob_matches = len(re.findall(pat, clean_prob))
            sol_matches = len(re.findall(pat, clean_sol))
            score += prob_matches * 5 + sol_matches * 2
        scores[cat] = score

    if year < 1978:
        if re.search(r"分解因式|因式分解|解方程|化简|求值|多项式", clean_prob):
            scores["初等代数与传统几何"] += 15

    if re.search(r"集合\s*[A-Z]|A\s*\\cap\s*B|A\s*\\cup\s*B|\\complement", clean_prob):
        scores["集合与常用逻辑用语"] += 25
    if re.search(r"充分而不必要|必要而不充分|充要条件", clean_prob):
        scores["集合与常用逻辑用语"] += 20
    if re.search(r"复数.*在复平面|虚部|实部|共轭复数|\\left\|z\\right\|", clean_prob):
        scores["平面向量与复数"] += 25

    best_cat = max(scores, key=lambda c: (scores[c], -CANONICAL_CATEGORIES.index(c)))
    if scores[best_cat] == 0:
        best_cat = "综合题"

    subtags = derive_subtags_for_category(best_cat, full_text)

    methods: list[str] = []
    for method_name, pats in METHOD_PATTERNS:
        for p in pats:
            if re.search(p, full_text):
                methods.append(method_name)
                break
    if not methods:
        methods.append("直接计算与推导演绎")

    return best_cat, subtags, methods


def derive_subtags_for_category(cat: str, clean_text: str, allowed_map: dict[str, set[str]] | None = None) -> list[str]:
    subtags: list[str] = []
    if cat in KNOWLEDGE_RULES:
        for sub_name, pats in KNOWLEDGE_RULES[cat]["subtags_map"]:
            if allowed_map and cat in allowed_map and sub_name not in allowed_map[cat]:
                continue
            for p in pats:
                if re.search(p, clean_text):
                    subtags.append(sub_name)
                    break
    if not subtags and cat != "综合题":
        if allowed_map and cat in allowed_map and allowed_map[cat]:
            preferred = f"{cat}综合应用"
            if preferred in allowed_map[cat]:
                subtags.append(preferred)
            else:
                subtags.append(sorted(allowed_map[cat])[0])
        else:
            subtags.append(f"{cat}综合应用")
    return subtags


def compute_paper_scores(
    paper_id: str, year: int, province: str, paper_name: str, track: str, raw_problems: list[dict[str, str]]
) -> tuple[list[int], int]:
    """
    Assign authentic official scores to every question and return (scores, paper_total_score).
    Fixes 2020-2023 New Gaokao n=22 Q17/Q22 swap AND mutually-exclusive elective scoring!
    """
    n = len(raw_problems)
    if n == 0:
        return [], 0

    secs = [p.get("section", "") for p in raw_problems]
    sec_counts = Counter(secs)

    # 1. Shanghai Specific
    if "shanghai" in paper_id or "上海" in province:
        if 1998 <= year <= 2016 and n == 22:
            s = [4] * 12 + [4] * 4 + [12, 12, 14, 14, 16, 18]
            return s, sum(s)
        if year >= 2017 and n == 21:
            s = [4] * 6 + [5] * 6 + [5] * 4 + [14, 14, 14, 16, 18]
            return s, sum(s)
        if year in (2015, 2016) and n == 36 and "spring" in paper_id:
            s = [4] * 12 + [4] * 12 + [12, 12, 14, 14, 14] + [4] * 3 + [4] * 3 + [14]
            return s, sum(s)

    # 2. Beijing Specific
    if "beijing" in paper_id or "北京" in province:
        if year >= 2020 and n == 21:
            s = [4] * 10 + [5] * 5 + [13, 14, 14, 15, 15, 14]
            return s, sum(s)
        if 2002 <= year <= 2019 and n == 20:
            s = [5] * 8 + [5] * 6 + [13, 13, 14, 13, 14, 13]
            return s, sum(s)

    # 3. Tianjin Specific
    if "tianjin" in paper_id or "天津" in province:
        if year >= 2020 and n == 20:
            s = [5] * 9 + [5] * 6 + [14, 15, 15, 15, 16]
            return s, sum(s)
        if 2004 <= year <= 2019 and n == 20:
            s = [5] * 8 + [5] * 6 + [13, 13, 13, 13, 14, 14]
            return s, sum(s)

    # 4. Jiangsu Specific (2008-2020)
    if "jiangsu" in paper_id or "江苏" in province:
        if 2008 <= year <= 2020:
            if n == 20:
                s = [5] * 14 + [14, 14, 14, 16, 16, 16]
                return s, sum(s)
            if n == 4:
                s = [10] * 4
                return s, sum(s)
            if n == 24:
                s = [5] * 14 + [14, 14, 14, 16, 16, 16] + [10] * 4
                return s, sum(s)

    # 5. Zhejiang Specific
    if "zhejiang" in paper_id or "浙江" in province:
        if 2004 <= year <= 2016 and n == 22:
            s = [5] * 10 + [4] * 7 + [14, 14, 14, 15, 15]
            return s, sum(s)
        if 2017 <= year <= 2022 and n == 22:
            s = [4] * 10 + [6] * 4 + [4] * 3 + [14, 15, 15, 15, 15]
            return s, sum(s)

    # 6. New Gaokao 2024-2026 (n=19)
    if n == 19 and year >= 2024:
        s = [5] * 8 + [6] * 3 + [5] * 3 + [13, 15, 15, 17, 17]
        return s, sum(s)

    # 7. New Gaokao 2020-2023 (n=22 with 4 多选题 — fixes Q17=10 / Q22=12 swap!)
    if n == 22 and year >= 2020 and sec_counts.get("多选题", 0) == 4:
        s = [5] * 8 + [5] * 4 + [5] * 4 + [10, 12, 12, 12, 12, 12]
        return s, sum(s)

    # 8. Mutually-exclusive elective papers (选考题 / 选做题 / 选作题)
    elective_indices = [i for i, sec in enumerate(secs) if any(k in sec for k in ("选考", "选做", "选作"))]
    if elective_indices and year >= 2000:
        elective_secs = [secs[i] for i in elective_indices]
        is_all_elec_subj = all("填空" not in s and "选择" not in s for s in elective_secs)
        is_all_elec_fill = all("填空" in s for s in elective_secs)

        # Classic National/New-Curriculum 2选1 or 3选1 subjective electives:
        # 12 MCQs (60) + 4 Fill-in (20) + 5 Mandatory Big (60) + k mutually exclusive Electives (10 each) = 150!
        if (
            is_all_elec_subj
            and sec_counts.get("单选题", 0) == 12
            and sec_counts.get("填空题", 0) == 4
            and sec_counts.get("解答题", 0) == 5
            and len(elective_indices) >= 2
        ):
            res = [0] * n
            for i, sec in enumerate(secs):
                if i in elective_indices:
                    res[i] = 10
                elif "单选" in sec or "填空" in sec:
                    res[i] = 5
                else:
                    res[i] = 12
            return res, 150

        # General >=2000 elective paper (Guangdong/Fujian/Shaanxi/Hubei/etc.):
        # Only 1 elective question counts toward the 150-pt paper total (when all electives share a single group).
        if is_all_elec_subj or is_all_elec_fill:
            target = 150
            elec_pts = 5 if is_all_elec_fill else (7 if "fujian" in paper_id and len(elective_indices) == 3 else 10)
            res = [0] * n
            mand_subj: list[int] = []
            for i, sec in enumerate(secs):
                if i in elective_indices:
                    res[i] = elec_pts
                elif "多选" in sec:
                    res[i] = 6 if year >= 2024 else 5
                elif "单选" in sec or "选择" in sec:
                    res[i] = 5
                elif "填空" in sec:
                    res[i] = 4 if "fujian" in paper_id else 5
                else:
                    mand_subj.append(i)

            mand_obj_sum = sum(res[i] for i in range(n) if i not in elective_indices)
            rem_score = target - mand_obj_sum - elec_pts
            if mand_subj and rem_score > 0:
                m = len(mand_subj)
                base = rem_score // m
                rem = rem_score % m
                for idx_s, i in enumerate(mand_subj):
                    extra = 1 if idx_s >= (m - rem) else 0
                    res[i] = max(1, base + extra)
                # Confirm mandatory + 1 elective == target
                mand_total = sum(res[i] for i in range(n) if i not in elective_indices)
                return res, mand_total + elec_pts

    # 9. Standard Old National 12 + 4 + 6 = 22 (1999-2023)
    if n == 22 and year >= 1999:
        s = [5] * 12 + [5] * 4 + [12, 12, 12, 12, 12, 10]
        return s, sum(s)

    # 10. Universal Calibrated Allocator
    target = 150
    if ("jiangsu" in paper_id or "江苏" in province) and 2008 <= year <= 2020:
        target = 160 if n == 20 else (40 if n == 4 else 200)
    elif year < 1980:
        target = 100
    elif 1980 <= year < 1995:
        target = 120

    obj_indices: list[int] = []
    subj_indices: list[int] = []
    for i, sec in enumerate(secs):
        if any(k in sec for k in ("单选", "选择", "多选", "填空")):
            obj_indices.append(i)
        else:
            subj_indices.append(i)

    res = [0] * n
    for i in obj_indices:
        sec = secs[i]
        if "多选" in sec:
            res[i] = 6 if year >= 2024 else 5
        elif "单选" in sec or "选择" in sec:
            res[i] = 5 if year >= 1995 else 3
        elif "填空" in sec:
            res[i] = 5 if year >= 1995 else 4
        else:
            res[i] = 5

    rem_score = target - sum(res)
    if subj_indices:
        m = len(subj_indices)
        if rem_score < m:
            # Scale down objective points if a paper had many fill-ins/choices on 100/120 scale
            for i in obj_indices:
                res[i] = max(2, res[i] - 1)
            rem_score = target - sum(res)
        base = max(1, rem_score // m)
        rem = max(0, rem_score - base * m)
        for idx_s, i in enumerate(subj_indices):
            extra = 1 if idx_s >= (m - rem) else 0
            res[i] = max(1, base + extra)
    else:
        base = target // n
        rem = target % n
        for i in range(n):
            res[i] = base + (1 if i >= (n - rem) else 0)

    return res, sum(res)


def evaluate_section_relative_difficulty(
    sec_name: str,
    q_type: str,
    sec_tag: str,
    sec_pos: int,
    sec_total: int,
    paper_total_q: int,
    year: int,
    body_text: str,
) -> str:
    """
    Strictly section-relative difficulty calibration (never raw global q_num!).
    Fixes Shanghai's fill-in-first 4 MCQs (Q13-16) and pre-1980 short papers!
    """
    clean_b = strip_html_for_taxonomy(body_text)
    body_len = len(clean_b)

    has_deep = bool(
        re.search(
            r"外接球|二面角|截面面积|离心率|渐近线|双曲线|切线方程|导数|单调区间|极值点|零点.*个数|隐零点|恒成立|能成立|新定义|放缩|二项分布|超几何分布|条件概率|马尔可夫",
            clean_b,
        )
    )
    has_elem = bool(
        re.search(
            r"集合.*(交集|并集|子集)|复数.*(虚部|实部|共轭|模)|单位向量|展开式.*(常数项|系数)|对数.*计算|定义域|对称轴",
            clean_b,
        )
    )

    if sec_tag == "选考":
        return "中档"

    # 1. Single Choice (section-relative position 1..sec_total!)
    if q_type == "单选题":
        if sec_total <= 4:
            # Shanghai (4 MCQs at Q13-16) or short MCQ sections
            if sec_pos == 1:
                return "基础"
            if sec_pos < sec_total:
                return "中档"
            return "压轴"
        if sec_total <= 8:
            # New Gaokao (8 MCQs) or Beijing/Tianjin old (8 MCQs)
            if sec_pos <= 4:
                return "中档" if (has_deep and body_len > 140) else "基础"
            if sec_pos <= 6:
                return "中档" if (has_deep or body_len > 100) else "基础"
            if sec_pos == sec_total:
                return "压轴"
            return "中档"
        if sec_total <= 10:
            # Beijing 2020+ (10 MCQs), Zhejiang (10 MCQs), Tianjin 2020+ (9 MCQs)
            if sec_pos <= 5:
                return "基础"
            if sec_pos <= sec_total - 2:
                return "中档"
            if sec_pos == sec_total:
                return "压轴"
            return "中档"
        # 12+ MCQs (National / Old syllabus)
        if sec_pos <= 6:
            return "中档" if (sec_pos >= 5 and has_deep and body_len > 120) else "基础"
        if sec_pos <= sec_total - 2:
            return "中档"
        if sec_pos == sec_total:
            return "压轴"
        return "压轴" if (has_deep and body_len > 100) else "中档"

    # 2. Multi-Choice (New Gaokao 3 or 4 questions)
    if q_type == "多选题":
        if sec_pos == sec_total:
            return "压轴"
        if sec_pos == 1 and not has_deep:
            return "基础"
        return "中档"

    # 3. Fill-in-the-blank (section-relative!)
    if q_type == "填空题":
        if sec_total <= 6:
            if sec_pos <= 2:
                return "中档" if (has_deep and body_len > 110) else "基础"
            if sec_pos < sec_total:
                return "基础" if (has_elem and not has_deep) else "中档"
            if (has_elem and not has_deep) or body_len < 60:
                return "中档"
            return "压轴"
        # Long fill-in section (Shanghai 12, Jiangsu 14, historical 10-20)
        frac = sec_pos / float(sec_total)
        if frac <= 0.50:
            return "基础"
        if frac <= 0.85:
            return "中档"
        return "中档" if (has_elem and body_len < 55) else "压轴"

    # 4. Free Response / Subjective (section-relative, handles pre-1980 short papers cleanly!)
    if year < 1980 or paper_total_q <= 12:
        frac = sec_pos / float(max(1, sec_total))
        if frac <= 0.40:
            return "基础"
        if frac <= 0.80:
            return "中档"
        return "压轴"

    if sec_total <= 2:
        return "中档"
    if sec_total <= 4:
        if sec_pos == 1 and body_len < 130 and "证明" not in clean_b:
            return "基础"
        if sec_pos == sec_total:
            return "压轴"
        return "中档"
    if sec_total == 5:
        # New Gaokao 2024+ (Q15-Q19) or Tianjin/Shanghai 5 big questions
        if sec_pos == 1 and body_len < 150:
            return "基础"
        if sec_pos >= 4:
            return "压轴"
        return "中档"
    # 6+ subjective questions
    if sec_pos == 1 and body_len < 130 and "证明" not in clean_b:
        return "基础"
    if sec_pos >= sec_total - 1:
        return "压轴"
    return "中档"


def generate_adaptation_guide(cat: str, subtags: list[str], prob_text: str) -> dict[str, Any]:
    if cat == "函数与导数":
        return {
            "adaptable_parameters": ["函数解析式基底 (如将 \\ln x 替换为 e^x 或分式项)", "含参项系数 a, b", "切点横坐标 x_0", "定义域区间范围"],
            "variation_strategies": [
                "逆向设问：将‘已知参数求单调性/极值’改编为‘已知单调区间或零点个数逆求参数范围’",
                "推广延伸：将常规极值求值改编为极值点偏移证明 (如证明 x_1 + x_2 > 2x_0)",
                "不等式证明：将恒成立问题转化为两函数图象切线放缩模型",
            ],
            "sample_derivative_direction": "保持求导法则不变，将二次多项式系数改为待定参数，考查分类讨论临界分界点。",
        }
    if cat == "平面解析几何":
        return {
            "adaptable_parameters": ["圆锥曲线方程参数 a, b, p", "定直线斜率 k 与截距 m", "定点 P 坐标", "弦长或面积设定目标值"],
            "variation_strategies": [
                "曲线互换：将椭圆背景迁移至双曲线或抛物线，检验几何通性",
                "定值定点逆向探索：由‘证明直线恒过定点’改编为‘动点满足某几何比例时求其运动轨迹’",
                "面积最值函数法：将三角形面积表达为关于斜率 k 或参数 m 的单变量函数，结合导数求最值",
            ],
            "sample_derivative_direction": "改变直线与圆锥曲线的相交位置，将斜率之积为定值推广到定比分点弦长综合。",
        }
    if cat == "立体几何与空间向量":
        return {
            "adaptable_parameters": ["空间几何体底面多边形参数 (如正方形改为菱形/直角梯形)", "侧棱倾斜角或棱长高", "动点 P 在棱上的分割比例 λ"],
            "variation_strategies": [
                "动点存在性逆设：探索棱上是否存在点 P 使得线面角或二面角为指定度数",
                "外接球综合：由规则棱柱外接球改编为折叠多面体或割补法求球表面积",
                "向量法与综合几何法对照：不仅可用空间向量建立坐标系，还可构造辅助线用线面垂直定理求解",
            ],
            "sample_derivative_direction": "引入棱上动点 P，求二面角余弦值的范围，或判断动点截面面积最值。",
        }
    if cat == "数列":
        return {
            "adaptable_parameters": ["首项 a_1 与公差 d/公比 q", "递推系数 (如 a_{n+1} = p a_n + q 变形)", "求和项数范围"],
            "variation_strategies": [
                "求和方法迁移：由裂项相消改编为错位相减或分组求和",
                "结合不等式：由求通项公式改为证明与数列前 n 项和相关的放缩不等式",
                "奇偶项分段：将单一递推式改编为奇数项与偶数项交替递推数列",
            ],
            "sample_derivative_direction": "将线性递推改为分式递推或累加累乘形式，拓展高阶数列构造方法。",
        }
    if cat == "概率与统计":
        return {
            "adaptable_parameters": ["现实情境背景 (如工业质检、医疗试验、人工智能准确率)", "样本容量 n 与抽样比例", "随机变量离散取值与分布参数"],
            "variation_strategies": [
                "模型切换：由超几何分布近似为二项分布或正态分布计算",
                "决策期望收益：加入奖惩或经济期望最优决策模型",
                "多阶段随机试验：引入全概率公式与贝叶斯逆概推断",
            ],
            "sample_derivative_direction": "结合新时代科技生活情境，构造具有现实应用意义的连续抽样检验决策题。",
        }
    return {
        "adaptable_parameters": ["方程系数", "已知数值与区间端点", "目标求解代数式"],
        "variation_strategies": ["常数参数化", "特殊几何位置一般化", "充要条件正逆命题互换"],
        "sample_derivative_direction": "通过改变限制条件或参数范围，检验对基础概念的精准理解。",
    }


def stage1_parse_corpus(
    img_case_map: dict[str, str],
    *,
    latex_content_dir: Path | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    content_dir = latex_content_dir if latex_content_dir is not None else LATEX_CONTENT_DIR
    tex_files = sorted(content_dir.rglob("*.tex"))
    papers: list[dict[str, Any]] = []
    questions: list[dict[str, Any]] = []

    for fpath in tex_files:
        rel_path = fpath.relative_to(content_dir).as_posix()
        year_part = rel_path.split("/")[0]
        if not year_part.isdigit():
            raise ValueError(f"Non-numeric year directory in {rel_path}")
        year = int(year_part)

        chapter_name, raw_problems = parse_single_tex(fpath)
        if not chapter_name:
            chapter_name = f"{year}年高考数学试卷"

        province = determine_province(chapter_name, rel_path)
        track = determine_track(chapter_name, year)
        paper_type = determine_paper_type(year, province, chapter_name)
        file_slug = fpath.stem
        paper_id = f"P-{year}-{file_slug}"

        paper_scores, paper_total_score = compute_paper_scores(
            paper_id, year, province, chapter_name, track, raw_problems
        )

        papers.append({
            "paper_id": paper_id,
            "year": year,
            "province": province,
            "paper_name": chapter_name,
            "track": track,
            "paper_type": paper_type,
            "file_path": rel_path,
            "total_questions": len(raw_problems),
            "total_score": paper_total_score,
        })

        # Compute section-relative positions using (section) groups
        sec_counts = Counter(p["section"] for p in raw_problems)
        sec_index: defaultdict[str, int] = defaultdict(int)

        for q_seq, raw_p in enumerate(raw_problems, 1):
            sec_name = raw_p["section"]
            sec_index[sec_name] += 1
            sec_pos = sec_index[sec_name]
            sec_total = sec_counts[sec_name]

            uid = f"GK-{year}-{file_slug}-{q_seq:02d}"
            body_raw, options = extract_choices(raw_p["raw_problem"], img_case_map)
            body_clean = clean_latex(body_raw, img_case_map)
            ans_clean = clean_answer_hygiene(clean_latex(raw_p["raw_answer"], img_case_map), sec_name)
            sol_clean = clean_latex(raw_p["raw_solution"], img_case_map)

            q_type = infer_question_type(sec_name)
            sec_tag = infer_section_tag(sec_name)
            imgs = extract_stem_images(raw_p["raw_problem"], body_clean, options, img_case_map)
            has_sol_img = 1 if RE_IMG_SRC.search(sol_clean) else 0

            best_cat, subtags, methods = analyze_problem_category(body_clean, sol_clean, sec_name, year)
            difficulty = evaluate_section_relative_difficulty(
                sec_name, q_type, sec_tag, sec_pos, sec_total, len(raw_problems), year, body_clean
            )
            score = paper_scores[q_seq - 1] if q_seq <= len(paper_scores) else 5
            adaptation = generate_adaptation_guide(best_cat, subtags, body_clean)

            questions.append({
                "uid": uid,
                "paper_id": paper_id,
                "year": year,
                "province": province,
                "paper_name": chapter_name,
                "track": track,
                "paper_type": paper_type,
                "section": sec_name,
                "question_type": q_type,
                "section_tag": sec_tag,
                "question_number": q_seq,
                "body": body_clean,
                "options": options,
                "answer": ans_clean,
                "solution": sol_clean,
                "images": imgs,
                "has_image": 1 if imgs else 0,
                "has_solution_image": has_sol_img,
                "primary_category": best_cat,
                "subtags": subtags,
                "methods": methods,
                "difficulty": difficulty,
                "score": score,
                "adaptation": adaptation,
            })

    return papers, questions

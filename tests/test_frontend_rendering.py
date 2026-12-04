#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/test_frontend_rendering.py
Frontend rendering, XSS sanitization, math inequality escaping, Tailwind hygiene,
and print CSS single-source verification tests.
"""

import json
import re
import subprocess
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
PUBLIC_DIR = WORKSPACE / "public"
WEB_SYSTEM_DIR = WORKSPACE / "web_system"
INDEX_HTML = PUBLIC_DIR / "index.html"
APP_JS = PUBLIC_DIR / "app.js"
STYLE_CSS = PUBLIC_DIR / "style.css"

NODE_HARNESS = r"""
import fs from 'node:fs';
import vm from 'node:vm';

const appJsPath = process.argv[1];
const code = fs.readFileSync(appJsPath, 'utf-8');

function extractArrayLiteral(src, varName) {
  const re = new RegExp(`(?:const|let|var)\\s+${varName}\\s*=\\s*\\[`);
  const m = re.exec(src);
  if (!m) return null;
  const start = m.index + m[0].length - 1;
  let depth = 0, quote = null;
  for (let i = start; i < src.length; i++) {
    const ch = src[i];
    if (quote) {
      if (ch === '\\') { i++; continue; }
      if (ch === quote) quote = null;
      continue;
    }
    if (ch === '/' && src[i + 1] === '/') {
      const nl = src.indexOf('\n', i + 2);
      if (nl === -1) break;
      i = nl; continue;
    }
    if (ch === '/' && src[i + 1] === '*') {
      const end = src.indexOf('*/', i + 2);
      if (end === -1) break;
      i = end + 1; continue;
    }
    if (ch === "'" || ch === '"' || ch === '`') { quote = ch; continue; }
    if (ch === '[') depth++;
    else if (ch === ']') { depth--; if (depth === 0) return src.slice(start, i + 1); }
  }
  return null;
}

const mod = { exports: {} };
vm.runInNewContext(code, { module: mod, exports: mod.exports, console: { log() {}, warn() {}, error() {}, info() {} } }, { filename: appJsPath });
const f = mod.exports && mod.exports.formatMathHtml;
const sanitizePure = mod.exports && mod.exports.sanitizeHtmlPure;
if (typeof f !== 'function' || typeof sanitizePure !== 'function') {
  throw new Error('formatMathHtml/sanitizeHtmlPure not exported by public/app.js');
}

const curatedSrc = extractArrayLiteral(code, 'CURATED_MOTHER_QUESTIONS');
const curated = curatedSrc ? vm.runInNewContext(`(${curatedSrc})`, {}) : [];

// Minimal pure-Node vm DOM/window harness (no jsdom) for handleHashRoute malformed-hash test
const winListeners = {};
const mockWindow = {
  location: { hash: '' },
  addEventListener(ev, fn) { winListeners[ev] = fn; },
};
const mockDoc = {
  addEventListener() {},
  getElementById() { return null; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
};
vm.runInNewContext(
  code,
  {
    window: mockWindow,
    document: mockDoc,
    console: { log() {}, warn() {}, error() {}, info() {} },
    setTimeout,
    clearTimeout,
    URLSearchParams,
    AbortController,
  },
  { filename: appJsPath }
);

const hashResults = [];
for (const badHash of ['#paper=%ZZ', '#question=%ZZ', '#tab=%ZZ', '#paper=%E0%A4%A']) {
  mockWindow.location.hash = badHash;
  let err = null;
  try {
    const res = winListeners.hashchange && winListeners.hashchange();
    if (res && typeof res.catch === 'function') {
      await res;
    }
  } catch (e) {
    err = String(e);
  }
  hashResults.push({ badHash, err });
}

const results = {
  xss: {
    script: f('<script>alert(1)</script>'),
    imgOnerror: f('<img src=x onerror=alert(1)>'),
    divOnmouseover: f('<div onmouseover="alert(1)">hello</div>'),
    bOnclick: f('<b onclick=alert(1)>bold</b>'),
    imgJsProto: f('<img src="javascript:alert(1)">'),
    svgOnload: f('<svg onload=alert(1)></svg>'),
    iframe: f('<iframe src="https://evil.example/x"></iframe>'),
  },
  math: {
    ltP: f('设 \\(0<p<1\\)，求 (1) ... 若 \\(P(X>k)\\)'),
    ltB: f('\\(a<b<c\\)'),
    ltUpperB: f('\\(0^\\circ<B<180^\\circ\\)'),
    ltI: f('\\[0<i<n\\]'),
    dollarX: f('当且仅当 $1<x<2$ 且 $i<j$'),
    safeTableAndMath: f('<div class="overflow-x-auto"><table><tr><td>\\(a<b\\)</td></tr></table></div>'),
    safeImg: f('<img src="/img/2024/test.png" alt="题图">'),
  },
  m1: {
    kwLt: f('\\(a<b\\) ____ lt', 'lt'),
    kwGt: f('\\(a>b\\) ____ gt', 'gt'),
    kwSpan: f('a<b ____ span', 'span'),
    sentinelCollision: f('prefix \uE000MATH_0\uE001 suffix \\(x+1\\)'),
    sentinelEntitySrc: f('<img src="&#57344;MATH_0&#57345;" alt="bad">'),
    sentinelAltAttr: f('<img src="/img/a.png" alt="\uE000MATH_0\uE001" onerror="alert(1)"> \\(y=1\\)'),
    pureAttrGt: sanitizePure('<img alt="x>y" src="/img/a.png">'),
    pureAttrComment: sanitizePure('<img alt="a<!--b-->c" src="/img/a.png">'),
    pureRealComment: sanitizePure('before<!-- hidden -->after'),
    quadParensDollar: f('已知（$\\quad$）且 $x>0$（$a<b$）'),
    quadParensAndMath: f('(\\quad) 与 $\\quad + x$'),
    quadInsideMath: f('\\(x + (\\quad)\\)'),
    hashResults,
  },
  curatedCount: Array.isArray(curated) ? curated.length : 0,
};

console.log(JSON.stringify(results));
"""


class TestFrontendRendering(unittest.TestCase):
    def test_web_system_removed_and_public_present(self):
        self.assertFalse(WEB_SYSTEM_DIR.exists(), "Duplicate web_system/ directory must not exist")
        self.assertTrue(INDEX_HTML.is_file(), "Missing public/index.html")
        self.assertTrue(APP_JS.is_file(), "Missing public/app.js")
        self.assertTrue(STYLE_CSS.is_file(), "Missing public/style.css")

    def test_app_js_passes_node_syntax_check(self):
        res = subprocess.run(
            ["node", "--check", str(APP_JS)],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, f"node --check public/app.js failed:\n{res.stderr}")

    def test_format_math_html_and_sanitizer_via_node(self):
        res = subprocess.run(
            ["node", "--input-type=module", "-e", NODE_HARNESS, str(APP_JS)],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(res.returncode, 0, f"Node harness failed:\n{res.stderr}")
        data = json.loads(res.stdout)

        # 1. All XSS payloads neutralized
        event_attr_re = re.compile(r"\bon[a-z]+\s*=", re.IGNORECASE)
        for name, out in data["xss"].items():
            with self.subTest(xss=name):
                self.assertNotRegex(out, r"<\s*script\b", f"XSS <script> survived in {name}: {out}")
                self.assertNotRegex(out, event_attr_re, f"XSS event handler survived in {name}: {out}")
                self.assertNotRegex(out, r"javascript\s*:", f"XSS javascript: survived in {name}: {out}")
                self.assertNotRegex(out, r"<\s*(?:svg|iframe)\b", f"XSS unsafe tag survived in {name}: {out}")

        # 2. All math inequalities (<p, <b, <B, <i, <x, <j) escaped inside math delimiters!
        math = data["math"]
        self.assertNotIn("<p", math["ltP"].lower(), f"Unescaped <p in math: {math['ltP']}")
        self.assertIn("&lt;p", math["ltP"])
        self.assertNotIn("<b", math["ltB"].lower(), f"Unescaped <b in math: {math['ltB']}")
        self.assertIn("&lt;b", math["ltB"])
        self.assertNotIn("<b", math["ltUpperB"].lower(), f"Unescaped <B in math: {math['ltUpperB']}")
        self.assertIn("&lt;B", math["ltUpperB"])
        self.assertNotIn("<i", math["ltI"].lower(), f"Unescaped <i in math: {math['ltI']}")
        self.assertIn("&lt;i", math["ltI"])
        self.assertNotIn("<x", math["dollarX"].lower(), f"Unescaped <x in $...$: {math['dollarX']}")
        self.assertNotIn("<j", math["dollarX"].lower(), f"Unescaped <j in $...$: {math['dollarX']}")

        # 3. Safe allowlisted HTML preserved alongside escaped math
        self.assertIn("<table", math["safeTableAndMath"])
        self.assertIn("&lt;b", math["safeTableAndMath"])
        self.assertIn("<img", math["safeImg"])
        self.assertIn("/img/2024/test.png", math["safeImg"])
        self.assertGreaterEqual(data["curatedCount"], 6)

        # 4. M1 regressions: keyword highlighting must not corrupt HTML entities or blank spans
        m1 = data["m1"]
        self.assertIn("&lt;", m1["kwLt"])
        self.assertNotIn("&<mark", m1["kwLt"])
        self.assertIn('<span class="math-blank"></span>', m1["kwLt"])
        self.assertIn('<mark class="search-hl">lt</mark>', m1["kwLt"])

        self.assertIn("&gt;", m1["kwGt"])
        self.assertNotIn("&<mark", m1["kwGt"])
        self.assertIn('<mark class="search-hl">gt</mark>', m1["kwGt"])

        self.assertIn('<span class="math-blank"></span>', m1["kwSpan"])
        self.assertNotIn('<<mark', m1["kwSpan"])
        self.assertIn('<mark class="search-hl">span</mark>', m1["kwSpan"])

        # 5. M1 regressions: sentinel collision & PUA entity injection defense
        self.assertEqual(m1["sentinelCollision"].count("\\(x+1\\)"), 1)
        self.assertNotIn("<img", m1["sentinelEntitySrc"])
        self.assertIn('<img src="/img/a.png"', m1["sentinelAltAttr"])
        self.assertNotIn("onerror", m1["sentinelAltAttr"].lower())
        self.assertNotIn("\uE000", m1["sentinelAltAttr"])
        self.assertNotIn("\uE001", m1["sentinelAltAttr"])

        # 6. M1 regressions: sanitizeHtmlPure attribute '>' and '<!--' inside attributes
        self.assertEqual(m1["pureAttrGt"], '<img alt="x&gt;y" src="/img/a.png">')
        self.assertEqual(m1["pureAttrComment"], '<img alt="a&lt;!--b--&gt;c" src="/img/a.png">')
        self.assertEqual(m1["pureRealComment"], "beforeafter")

        # 7. M1 regressions: ($\\quad$) & $\\quad$ math delimiter safety
        self.assertIn("（　　）", m1["quadParensDollar"])
        self.assertIn("$x&gt;0$", m1["quadParensDollar"])
        self.assertIn("$a&lt;b$", m1["quadParensDollar"])
        self.assertIn("（　　）", m1["quadParensAndMath"])
        self.assertIn("$\\quad + x$", m1["quadParensAndMath"])
        self.assertEqual(m1["quadInsideMath"], "\\(x + (\\quad)\\)")

        # 8. M1 regressions: handleHashRoute malformed %ZZ hash does not throw
        for item in m1["hashResults"]:
            self.assertIsNone(item["err"], f"handleHashRoute threw on {item['badHash']}: {item['err']}")

    def test_zero_tailwind_v4_invalid_classes(self):
        invalid_re = re.compile(r"(?<![\w-])(?:shadow-xs|shadow-2xs|backdrop-blur-xs|py-0\.2|flex-2)(?![\w-])")
        for path in (INDEX_HTML, APP_JS):
            content = path.read_text(encoding="utf-8")
            hits = invalid_re.findall(content)
            self.assertEqual(len(hits), 0, f"Found Tailwind v4/invalid classes in {path.name}: {hits[:10]}")

    def test_print_css_not_duplicated_in_index_html(self):
        html = INDEX_HTML.read_text(encoding="utf-8")
        css = STYLE_CSS.read_text(encoding="utf-8")
        self.assertNotIn("@media print", html, "@media print must not be duplicated in public/index.html")
        self.assertIn("@media print", css, "@media print must live in public/style.css")

    def test_zero_blocking_alert_calls(self):
        js = APP_JS.read_text(encoding="utf-8")
        js_no_comments = re.sub(r"//[^\n]*|/\*[\s\S]*?\*/", "", js)
        hits = re.findall(r"(?<![\w.$])(?:window\.)?alert\s*\(", js_no_comments)
        self.assertEqual(len(hits), 0, f"Found {len(hits)} blocking alert() calls in public/app.js")

    def test_curated_math_fixes_and_print_delimiters(self):
        js = APP_JS.read_text(encoding="utf-8")
        self.assertNotIn(r"3\\sqrt{6}+\\frac{9}{2}", js, "Q16 inverse math error still present")
        self.assertIn(r"3\\sqrt{3}+\\frac{9}{2}", js, "Q16 inverse math fix missing")
        self.assertNotIn("3p_1 + p_2 = 2", js, "Q21 inverse math error still present")
        self.assertTrue("3p_2 - p_1 = 2" in js or "3p_2-p_1=2" in js, "Q21 inverse math fix missing")

        # Verify printMotherVariantComparison does not emit broken single-escaped '\\[' inside template literal
        m = re.search(r"  function printMotherVariantComparison[\s\S]*?\n  \}", js)
        self.assertIsNotNone(m, "printMotherVariantComparison function not found in public/app.js")
        fn_body = m.group(0)
        self.assertNotIn("left: '\\\\[', right: '\\\\]'", fn_body, "Unescaped template-literal \\[ delimiter in print popup")
        self.assertNotIn("left: '\\\\(', right: '\\\\)'", fn_body, "Unescaped template-literal \\( delimiter in print popup")

    def test_tailwind_cdn_has_no_cors_blocker_and_hidden_fallback(self):
        html = INDEX_HTML.read_text(encoding="utf-8")
        css = STYLE_CSS.read_text(encoding="utf-8")
        tw_tags = re.findall(r"<script\b[^>]*cdn\.tailwindcss\.com[^>]*>", html, flags=re.IGNORECASE)
        self.assertGreaterEqual(len(tw_tags), 1, "Expected Tailwind CDN script tag in public/index.html")
        for tag in tw_tags:
            self.assertNotIn(
                "crossorigin",
                tag.lower(),
                f"cdn.tailwindcss.com sends no ACAO header; crossorigin blocks all Tailwind styles: {tag}",
            )
        self.assertRegex(
            css,
            r"(?m)^\s*\.hidden\s*\{\s*display\s*:\s*none\s*;",
            "public/style.css must define baseline .hidden fallback",
        )
        self.assertNotRegex(
            css,
            r"(?m)^\s*\.hidden\s*\{[^}]*!important",
            ".hidden fallback must NOT use !important or it breaks responsive Tailwind utilities (lg:flex, sm:inline)",
        )


if __name__ == "__main__":
    unittest.main()

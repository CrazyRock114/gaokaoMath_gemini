#!/usr/bin/env node
/**
 * scripts/audit_katex.mjs
 *
 * Realistic, CI-blocking KaTeX & Browser-HTML Pipeline Auditor for GaokaoMath.
 *
 * Verifies:
 *  1. Every math segment in question_bank/gaokao_math.db (body, options_json,
 *     answer, solution) across all 4 delimiter pairs ($$...$$, \[...\] , \(...\), $...$)
 *     with proper backslash-parity escape handling.
 *  2. Every curated mother question & variant in public/app.js (CURATED_MOTHER_QUESTIONS).
 *  3. Real browser pipeline simulation: runs public/app.js's formatMathHtml() first,
 *     flags ANY unescaped HTML-tag-colliding '<' inside math delimiters (e.g. <b, <p, <i),
 *     simulates HTML5 tag parsing + entity decoding, detects unmatched delimiters,
 *     and compiles every formula with KaTeX (throwOnError: true).
 *  4. Captures and reports KaTeX strict / missing-font-metrics warnings (e.g. ①②③ in math).
 *
 * Exits with code 1 whenever ANY hard error (KaTeX parse error, unescaped HTML-colliding
 * '<' inside math, or unmatched math delimiter) occurs.
 */

import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';
import { DatabaseSync } from 'node:sqlite';
import katex from 'katex';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const REPO_ROOT = path.resolve(__dirname, '..');

function parseArgs(argv) {
  const opts = {
    dbPath: path.join(REPO_ROOT, 'question_bank', 'gaokao_math.db'),
    appJsPath: path.join(REPO_ROOT, 'public', 'app.js'),
    failOnWarnings: false,
    json: false,
  };
  for (let i = 0; i < argv.length; i++) {
    const arg = argv[i];
    if (arg === '--db') {
      const val = argv[i + 1];
      if (!val || val.startsWith('-')) {
        throw new Error('Missing value for --db');
      }
      opts.dbPath = path.resolve(process.cwd(), val);
      i++;
    } else if (arg === '--app-js') {
      const val = argv[i + 1];
      if (!val || val.startsWith('-')) {
        throw new Error('Missing value for --app-js');
      }
      opts.appJsPath = path.resolve(process.cwd(), val);
      i++;
    } else if (arg === '--fail-on-warnings') {
      opts.failOnWarnings = true;
    } else if (arg === '--json') {
      opts.json = true;
    } else if (arg === '--help' || arg === '-h') {
      console.log(
        'Usage: node scripts/audit_katex.mjs [--db <path>] [--app-js <path>] [--fail-on-warnings] [--json]'
      );
      process.exit(0);
    } else {
      throw new Error(`Unknown CLI argument: ${arg}`);
    }
  }
  return opts;
}

/**
 * Extract a balanced JS array literal starting at `const <varName> = [` while
 * properly ignoring single/double/template string literals and comments.
 */
function extractArrayLiteral(code, varName) {
  const declRe = new RegExp(`(?:const|let|var)\\s+${varName}\\s*=\\s*\\[`);
  const match = declRe.exec(code);
  if (!match) return null;
  const startIdx = match.index + match[0].length - 1;
  let depth = 0;
  let i = startIdx;
  const n = code.length;
  let quote = null;
  while (i < n) {
    const ch = code[i];
    if (quote) {
      if (ch === '\\') {
        i += 2;
        continue;
      }
      if (ch === quote) quote = null;
      i++;
      continue;
    }
    if (ch === '/' && code[i + 1] === '/') {
      const nl = code.indexOf('\n', i + 2);
      i = nl === -1 ? n : nl + 1;
      continue;
    }
    if (ch === '/' && code[i + 1] === '*') {
      const end = code.indexOf('*/', i + 2);
      i = end === -1 ? n : end + 2;
      continue;
    }
    if (ch === "'" || ch === '"' || ch === '`') {
      quote = ch;
      i++;
      continue;
    }
    if (ch === '[') {
      depth++;
    } else if (ch === ']') {
      depth--;
      if (depth === 0) {
        return code.slice(startIdx, i + 1);
      }
    }
    i++;
  }
  return null;
}

/**
 * Load formatMathHtml and CURATED_MOTHER_QUESTIONS directly from public/app.js.
 * Supports CommonJS module.exports (Node-compatible IIFE), window.GaokaoMathApp,
 * and top-level function declarations without mutating public/app.js.
 */
function loadFrontendArtifacts(appJsPath) {
  const code = fs.readFileSync(appJsPath, 'utf-8');

  // 1. Load formatMathHtml via clean Node sandbox (no DOM -> triggers pure Node sanitizer)
  const mod = { exports: {} };
  const nodeSandbox = {
    module: mod,
    exports: mod.exports,
    console: { log() {}, warn() {}, error() {}, info() {} },
  };
  let formatMathHtml = null;
  try {
    vm.runInNewContext(code, nodeSandbox, { filename: appJsPath });
    if (typeof mod.exports?.formatMathHtml === 'function') {
      formatMathHtml = mod.exports.formatMathHtml;
    }
  } catch {
    // Fallback below if script expects browser globals
  }

  // Fallback for legacy/browser-global scripts
  if (typeof formatMathHtml !== 'function') {
    const store = new Map();
    const makeClassList = () => ({ add() {}, remove() {}, toggle() {}, contains: () => false });
    const makeElement = () => ({
      innerHTML: '', textContent: '', value: '', dataset: {}, style: {}, className: '',
      classList: makeClassList(), children: [], childNodes: [], attributes: [],
      content: { childNodes: [] },
      addEventListener() {}, removeEventListener() {}, setAttribute() {},
      getAttribute: () => null, removeAttribute() {}, appendChild() {}, remove() {},
      querySelector: () => null, querySelectorAll: () => [], focus() {}, select() {},
    });
    const browserSandbox = {
      module: { exports: {} },
      exports: {},
      console: { log() {}, warn() {}, error() {}, info() {} },
      localStorage: {
        getItem: (k) => (store.has(k) ? store.get(k) : null),
        setItem: (k, v) => { store.set(k, String(v)); },
        removeItem: (k) => { store.delete(k); },
        clear: () => { store.clear(); },
      },
      document: {
        addEventListener() {}, removeEventListener() {},
        getElementById: () => null, querySelector: () => null, querySelectorAll: () => [],
        createElement: makeElement,
        createTextNode: (t) => ({ nodeType: 3, textContent: String(t) }),
        documentElement: makeElement(), body: makeElement(), execCommand: () => false,
      },
      navigator: { userAgent: 'node-katex-audit', clipboard: { writeText: () => Promise.resolve() } },
      location: { href: 'http://localhost/', hash: '', origin: 'http://localhost', pathname: '/', search: '' },
      history: { replaceState() {}, pushState() {} },
      matchMedia: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
      fetch: () => Promise.resolve({ ok: false, status: 503, json: async () => ({}) }),
      AbortController, URL, Blob,
      setTimeout: () => 0, clearTimeout() {}, setInterval: () => 0, clearInterval() {},
      requestAnimationFrame: () => 0,
      addEventListener() {}, removeEventListener() {}, dispatchEvent: () => true,
      scrollTo() {}, innerWidth: 1280, innerHeight: 800,
      alert() {}, confirm: () => false, open: () => null,
    };
    browserSandbox.window = browserSandbox;
    browserSandbox.self = browserSandbox;
    browserSandbox.globalThis = browserSandbox;

    const wrapped = `${code}
;({
  formatMathHtml:
    (typeof module !== 'undefined' && module.exports && typeof module.exports.formatMathHtml === 'function')
      ? module.exports.formatMathHtml
      : (window.GaokaoMathApp && typeof window.GaokaoMathApp.formatMathHtml === 'function')
        ? window.GaokaoMathApp.formatMathHtml
        : (typeof formatMathHtml === 'function' ? formatMathHtml : null),
});`;
    const res = vm.runInNewContext(wrapped, browserSandbox, { filename: appJsPath });
    formatMathHtml = res.formatMathHtml;
  }

  if (typeof formatMathHtml !== 'function') {
    throw new Error(`formatMathHtml() not found in ${appJsPath}`);
  }

  // 2. Extract CURATED_MOTHER_QUESTIONS cleanly even inside an IIFE
  let curated = [];
  const arraySrc = extractArrayLiteral(code, 'CURATED_MOTHER_QUESTIONS');
  if (arraySrc) {
    curated = vm.runInNewContext(`(${arraySrc})`, {}, { filename: `${appJsPath}#CURATED_MOTHER_QUESTIONS` });
  }

  return { formatMathHtml, CURATED_MOTHER_QUESTIONS: Array.isArray(curated) ? curated : [] };
}

/**
 * True iff character at idx is preceded by an odd number of backslashes.
 */
function isEscaped(str, idx) {
  let bs = 0;
  for (let i = idx - 1; i >= 0 && str[i] === '\\'; i--) bs++;
  return (bs & 1) === 1;
}

/**
 * Single-pass tokenizer for all 4 KaTeX auto-render delimiter pairs:
 *   $$...$$, \[...\], \(...\), $...$
 * Respects odd-backslash escapes (e.g. \$, \\[6pt], \\)).
 */
function scanMathSegments(str) {
  const segments = [];
  const errors = [];
  let i = 0;
  const n = str.length;

  while (i < n) {
    const ch = str[i];

    // Check \( ... \) and \[ ... \] and orphan \) / \]
    if (ch === '\\' && i + 1 < n && !isEscaped(str, i)) {
      const next = str[i + 1];
      if (next === '(' || next === '[') {
        const closeChar = next === '(' ? ')' : ']';
        const display = next === '[';
        const delim = `\\${next}`;
        let j = i + 2;
        let found = false;
        while (j < n) {
          if (str[j] === '\\' && j + 1 < n && str[j + 1] === closeChar && !isEscaped(str, j)) {
            segments.push({ delim, inner: str.slice(i + 2, j), display, start: i, end: j + 2 });
            i = j + 2;
            found = true;
            break;
          }
          j++;
        }
        if (!found) {
          errors.push({ type: 'unclosed_delimiter', delim, snippet: str.slice(i, i + 60) });
          break;
        }
        continue;
      }
      if (next === ')' || next === ']') {
        errors.push({
          type: 'unmatched_closing_delimiter',
          delim: `\\${next}`,
          snippet: str.slice(Math.max(0, i - 30), i + 30),
        });
        i += 2;
        continue;
      }
    }

    // Check $$ ... $$ and $ ... $
    if (ch === '$' && !isEscaped(str, i)) {
      if (i + 1 < n && str[i + 1] === '$') {
        let j = i + 2;
        let found = false;
        while (j < n) {
          if (str[j] === '$' && j + 1 < n && str[j + 1] === '$' && !isEscaped(str, j)) {
            segments.push({ delim: '$$', inner: str.slice(i + 2, j), display: true, start: i, end: j + 2 });
            i = j + 2;
            found = true;
            break;
          }
          j++;
        }
        if (!found) {
          errors.push({ type: 'unclosed_delimiter', delim: '$$', snippet: str.slice(i, i + 60) });
          break;
        }
        continue;
      } else {
        let j = i + 1;
        let found = false;
        while (j < n) {
          if (str[j] === '\n' && str[j + 1] === '\n') break;
          if (str[j] === '$' && !isEscaped(str, j)) {
            segments.push({ delim: '$', inner: str.slice(i + 1, j), display: false, start: i, end: j + 1 });
            i = j + 1;
            found = true;
            break;
          }
          j++;
        }
        if (!found) {
          errors.push({ type: 'unclosed_delimiter', delim: '$', snippet: str.slice(i, i + 60) });
          break;
        }
        continue;
      }
    }

    i++;
  }

  return { segments, errors };
}

function decodeHtmlEntities(text) {
  return text.replace(/&(#x[0-9a-fA-F]+|#[0-9]+|lt|gt|amp|quot|apos|nbsp);/gi, (full, entity) => {
    const low = entity.toLowerCase();
    if (low === 'lt') return '<';
    if (low === 'gt') return '>';
    if (low === 'amp') return '&';
    if (low === 'quot') return '"';
    if (low === 'apos') return "'";
    if (low === 'nbsp') return '\u00a0';
    if (low.startsWith('#x')) {
      const cp = parseInt(low.slice(2), 16);
      return Number.isFinite(cp) ? String.fromCodePoint(cp) : full;
    }
    if (low.startsWith('#')) {
      const cp = parseInt(low.slice(1), 10);
      return Number.isFinite(cp) ? String.fromCodePoint(cp) : full;
    }
    return full;
  });
}

/**
 * Simulate browser HTML5 innerHTML parsing into TEXT_NODE chunks.
 * Any unescaped `<[a-zA-Z]`, `</[a-zA-Z]`, `<!--`, `<!`, `<?` enters HTML tag/comment
 * state and swallows characters until `>` (or EOF), matching real browser behavior
 * where unescaped `<b`, `<p`, `<i` inside math silently corrupt DOM & formulas.
 */
function simulateHtml5TextNodes(html) {
  const chunks = [];
  let buf = '';
  let i = 0;
  const n = html.length;

  const flush = () => {
    if (buf.length > 0) {
      chunks.push(decodeHtmlEntities(buf));
      buf = '';
    }
  };

  while (i < n) {
    if (html[i] === '<') {
      // HTML comment <!-- ... -->
      if (html.startsWith('<!--', i)) {
        flush();
        const end = html.indexOf('-->', i + 4);
        i = end === -1 ? n : end + 3;
        continue;
      }
      const next = html[i + 1] || '';
      const isStartTag = /[a-zA-Z]/.test(next);
      const isEndTag = next === '/' && /[a-zA-Z]/.test(html[i + 2] || '');
      const isSpecialTag = next === '!' || next === '?';

      if (isStartTag || isEndTag || isSpecialTag) {
        flush();
        let j = i + 2;
        let quote = null;
        while (j < n) {
          const c = html[j];
          if (quote) {
            if (c === quote) quote = null;
          } else {
            if (c === '"' || c === "'") {
              quote = c;
            } else if (c === '>') {
              j++;
              break;
            }
          }
          j++;
        }
        i = j;
        continue;
      }
    }
    buf += html[i];
    i++;
  }
  flush();
  return chunks;
}

const KATEX_MACROS = {
  '\\e': '\\mathrm{e}',
  '\\i': '\\mathrm{i}',
  '\\bs': '\\boldsymbol',
  '\\myarc': '\\overset{\\frown}{#1}',
  '\\R': '\\mathbb{R}',
  '\\Z': '\\mathbb{Z}',
  '\\N': '\\mathbb{N}',
};

const CIRCLED_RE = /[①②③④⑤⑥⑦⑧⑨⑩⑪⑫⑬⑭⑮⑯⑰⑱⑲⑳]/;
const HTML_TAG_COLLISION_RE = /<(?:[a-zA-Z]|\/[a-zA-Z]|!|\?)/;

function collectCuratedItems(curatedList) {
  const items = [];
  for (const mother of curatedList || []) {
    const uid = mother.uid || 'CURATED_UNKNOWN';
    for (const f of ['body', 'answer', 'solution']) {
      if (mother[f]) items.push({ source: 'curated', uid, field: f, text: String(mother[f]) });
    }
    if (Array.isArray(mother.options)) {
      mother.options.forEach((opt, idx) => {
        if (opt) items.push({ source: 'curated', uid, field: `option_${idx}`, text: String(opt) });
      });
    }
    if (mother.variants && typeof mother.variants === 'object') {
      for (const [vKey, variant] of Object.entries(mother.variants)) {
        if (!variant || typeof variant !== 'object') continue;
        for (const f of ['intent', 'body', 'answer', 'solution']) {
          if (variant[f]) {
            items.push({ source: 'curated', uid, field: `variant.${vKey}.${f}`, text: String(variant[f]) });
          }
        }
        if (Array.isArray(variant.options)) {
          variant.options.forEach((opt, idx) => {
            if (opt) {
              items.push({ source: 'curated', uid, field: `variant.${vKey}.option_${idx}`, text: String(opt) });
            }
          });
        }
      }
    }
  }
  return items;
}

function main() {
  let opts;
  try {
    opts = parseArgs(process.argv.slice(2));
  } catch (err) {
    console.error(`Error: ${err.message || err}`);
    console.error('Usage: node scripts/audit_katex.mjs [--db <path>] [--app-js <path>] [--fail-on-warnings] [--json]');
    process.exitCode = 1;
    return;
  }

  if (!fs.existsSync(opts.appJsPath)) {
    console.error(`Error: Frontend script not found at ${opts.appJsPath}`);
    process.exitCode = 1;
    return;
  }
  if (!fs.existsSync(opts.dbPath)) {
    console.error(`Error: SQLite database not found at ${opts.dbPath}`);
    process.exitCode = 1;
    return;
  }

  const { formatMathHtml, CURATED_MOTHER_QUESTIONS } = loadFrontendArtifacts(opts.appJsPath);

  let questions;
  let db;
  try {
    db = new DatabaseSync(opts.dbPath, { readOnly: true });
    questions = db.prepare('SELECT uid, body, options_json, answer, solution FROM questions').all();
  } catch (err) {
    console.error(`Error: Failed to read SQLite database ${opts.dbPath}: ${err.message || err}`);
    process.exitCode = 1;
    return;
  } finally {
    if (db) {
      try {
        db.close();
      } catch {
        // ignore close errors
      }
    }
  }

  const items = [];
  for (const q of questions) {
    if (q.body) items.push({ source: 'db', uid: q.uid, field: 'body', text: String(q.body) });
    if (q.options_json) {
      let parsedOpts = [];
      try {
        parsedOpts = JSON.parse(q.options_json);
      } catch {
        parsedOpts = [];
      }
      if (Array.isArray(parsedOpts)) {
        parsedOpts.forEach((opt, idx) => {
          if (opt) items.push({ source: 'db', uid: q.uid, field: `option_${idx}`, text: String(opt) });
        });
      }
    }
    if (q.answer) items.push({ source: 'db', uid: q.uid, field: 'answer', text: String(q.answer) });
    if (q.solution) items.push({ source: 'db', uid: q.uid, field: 'solution', text: String(q.solution) });
  }

  const curatedItems = collectCuratedItems(CURATED_MOTHER_QUESTIONS);
  items.push(...curatedItems);

  const stats = {
    dbQuestions: questions.length,
    curatedMothers: Array.isArray(CURATED_MOTHER_QUESTIONS) ? CURATED_MOTHER_QUESTIONS.length : 0,
    totalFieldsScanned: items.length,
    totalMathSegments: 0,
    delimiterCounts: { '$$': 0, '\\[': 0, '\\(': 0, '$': 0 },
    hardErrors: {
      katexParseErrors: 0,
      unescapedHtmlInMath: 0,
      delimiterErrors: 0,
    },
    warnings: {
      circledInMath: 0,
      fontMetricWarnings: 0,
      strictCodes: {},
    },
    affectedHardErrorUids: new Set(),
    affectedWarningUids: new Set(),
    errorSamples: [],
    warningSamples: [],
    errorTypes: {},
  };

  const origWarn = console.warn;
  let currentWarnCtx = null;
  console.warn = (...args) => {
    const msg = args.map(String).join(' ');
    if (msg.includes('No character metrics') || msg.includes('LaTeX-incompatible input')) {
      stats.warnings.fontMetricWarnings++;
      if (currentWarnCtx) {
        stats.affectedWarningUids.add(currentWarnCtx.uid);
        if (stats.warningSamples.length < 15) {
          stats.warningSamples.push({
            uid: currentWarnCtx.uid,
            field: currentWarnCtx.field,
            message: msg.slice(0, 120),
          });
        }
      }
    }
  };

  try {
    for (const item of items) {
      let formatted;
      try {
        formatted = formatMathHtml(item.text);
      } catch (err) {
        stats.hardErrors.katexParseErrors++;
        stats.affectedHardErrorUids.add(item.uid);
        const key = `formatMathHtml threw: ${String(err.message || err).slice(0, 80)}`;
        stats.errorTypes[key] = (stats.errorTypes[key] || 0) + 1;
        if (stats.errorSamples.length < 25) {
          stats.errorSamples.push({ type: 'format_error', uid: item.uid, field: item.field, message: key });
        }
        continue;
      }

      // Check 1: Unescaped HTML-tag-colliding '<' inside math delimiters AFTER formatMathHtml()
      const preHtmlScan = scanMathSegments(formatted);
      for (const seg of preHtmlScan.segments) {
        if (HTML_TAG_COLLISION_RE.test(seg.inner)) {
          stats.hardErrors.unescapedHtmlInMath++;
          stats.affectedHardErrorUids.add(item.uid);
          const m = seg.inner.match(/<(?:[a-zA-Z][a-zA-Z0-9]*|\/[a-zA-Z][a-zA-Z0-9]*|!|\?)/);
          const key = `unescaped_html_in_math (${m ? m[0] : '<tag'})`;
          stats.errorTypes[key] = (stats.errorTypes[key] || 0) + 1;
          if (stats.errorSamples.length < 25) {
            stats.errorSamples.push({
              type: 'unescaped_html_in_math',
              uid: item.uid,
              field: item.field,
              snippet: `${seg.delim}${seg.inner.slice(0, 80)}`,
              message: key,
            });
          }
        }
      }

      // Check 2: Simulate real browser HTML5 innerHTML parsing -> text nodes -> KaTeX auto-render
      const textNodes = simulateHtml5TextNodes(formatted);
      for (const nodeText of textNodes) {
        const { segments, errors } = scanMathSegments(nodeText);

        for (const derr of errors) {
          stats.hardErrors.delimiterErrors++;
          stats.affectedHardErrorUids.add(item.uid);
          const key = `${derr.type} (${derr.delim})`;
          stats.errorTypes[key] = (stats.errorTypes[key] || 0) + 1;
          if (stats.errorSamples.length < 25) {
            stats.errorSamples.push({
              type: derr.type,
              uid: item.uid,
              field: item.field,
              snippet: derr.snippet,
              message: key,
            });
          }
        }

        for (const seg of segments) {
          stats.totalMathSegments++;
          stats.delimiterCounts[seg.delim] = (stats.delimiterCounts[seg.delim] || 0) + 1;

          if (CIRCLED_RE.test(seg.inner)) {
            stats.warnings.circledInMath++;
            stats.affectedWarningUids.add(item.uid);
          }

          currentWarnCtx = item;
          try {
            katex.renderToString(seg.inner, {
              displayMode: seg.display,
              throwOnError: true,
              macros: { ...KATEX_MACROS },
              strict: (errorCode, errorMsg) => {
                stats.warnings.strictCodes[errorCode] = (stats.warnings.strictCodes[errorCode] || 0) + 1;
                stats.affectedWarningUids.add(item.uid);
                if (stats.warningSamples.length < 15 && errorCode !== 'unknownSymbol') {
                  stats.warningSamples.push({
                    uid: item.uid,
                    field: item.field,
                    code: errorCode,
                    message: String(errorMsg || '').slice(0, 120),
                  });
                }
                return 'ignore';
              },
            });
          } catch (e) {
            stats.hardErrors.katexParseErrors++;
            stats.affectedHardErrorUids.add(item.uid);
            const msg = String(e.message || e).split('\n')[0];
            const key = msg.slice(0, 80);
            stats.errorTypes[key] = (stats.errorTypes[key] || 0) + 1;
            if (stats.errorSamples.length < 25) {
              stats.errorSamples.push({
                type: 'katex_parse_error',
                uid: item.uid,
                field: item.field,
                snippet: `${seg.delim}${seg.inner.slice(0, 80)}`,
                message: msg,
              });
            }
          } finally {
            currentWarnCtx = null;
          }
        }
      }
    }
  } finally {
    console.warn = origWarn;
  }

  const totalHardErrors =
    stats.hardErrors.katexParseErrors +
    stats.hardErrors.unescapedHtmlInMath +
    stats.hardErrors.delimiterErrors;
  const strictWarnCount = Object.values(stats.warnings.strictCodes).reduce((a, b) => a + b, 0);
  const totalWarnings =
    stats.warnings.circledInMath + stats.warnings.fontMetricWarnings + strictWarnCount;

  const summary = {
    dbPath: opts.dbPath,
    appJsPath: opts.appJsPath,
    dbQuestions: stats.dbQuestions,
    curatedMothers: stats.curatedMothers,
    totalFieldsScanned: stats.totalFieldsScanned,
    totalMathSegments: stats.totalMathSegments,
    delimiterCounts: stats.delimiterCounts,
    hardErrors: stats.hardErrors,
    totalHardErrors,
    affectedHardErrorQuestions: stats.affectedHardErrorUids.size,
    warnings: stats.warnings,
    affectedWarningQuestions: stats.affectedWarningUids.size,
    errorTypes: stats.errorTypes,
    errorSamples: stats.errorSamples,
    warningSamples: stats.warningSamples,
  };

  if (opts.json) {
    console.log(JSON.stringify(summary, null, 2));
  } else {
    console.log('=== GaokaoMath KaTeX & Browser HTML Pipeline Audit ===');
    console.log(`DB:                ${opts.dbPath} (${stats.dbQuestions} questions)`);
    console.log(`Frontend:          ${opts.appJsPath} (${stats.curatedMothers} curated mothers)`);
    console.log(`Fields scanned:    ${stats.totalFieldsScanned}`);
    console.log(`Math segments:     ${stats.totalMathSegments} (${JSON.stringify(stats.delimiterCounts)})`);
    console.log(`Hard errors:       ${totalHardErrors} (affected items: ${stats.affectedHardErrorUids.size})`);
    console.log(`  - Unescaped HTML-colliding '<' in math: ${stats.hardErrors.unescapedHtmlInMath}`);
    console.log(`  - Delimiter errors (unclosed/orphan):   ${stats.hardErrors.delimiterErrors}`);
    console.log(`  - KaTeX parse errors:                   ${stats.hardErrors.katexParseErrors}`);
    console.log(`Strict/Font warns: circledInMath=${stats.warnings.circledInMath}, fontMetrics=${stats.warnings.fontMetricWarnings}, strictCodes=${JSON.stringify(stats.warnings.strictCodes)} (affected items: ${stats.affectedWarningUids.size})`);
    if (stats.errorSamples.length > 0) {
      console.log('\nSample hard errors:');
      for (const s of stats.errorSamples.slice(0, 15)) {
        console.log(`  [${s.type}] ${s.uid}.${s.field}: ${s.message} | ${JSON.stringify(s.snippet || '')}`);
      }
      console.log('\nError breakdown:', JSON.stringify(stats.errorTypes, null, 2));
    }
    if (stats.warningSamples.length > 0) {
      console.log('\nSample strict/font warnings (first 5):');
      for (const w of stats.warningSamples.slice(0, 5)) {
        console.log(`  [warn] ${w.uid}.${w.field}: ${w.message}`);
      }
    }
  }

  if (totalHardErrors > 0 || (opts.failOnWarnings && totalWarnings > 0)) {
    process.exitCode = 1;
  }
}

main();

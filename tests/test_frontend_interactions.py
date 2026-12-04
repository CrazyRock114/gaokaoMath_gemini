#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
tests/test_frontend_interactions.py
Pure Node `vm` mock-DOM unit and interaction tests for public/app.js.
Zero jsdom or external npm dependencies; strictly read-only.
"""

import json
import subprocess
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parent.parent
APP_JS = WORKSPACE / "public" / "app.js"

NODE_HARNESS = r"""
import fs from 'node:fs';
import vm from 'node:vm';

const appJsPath = process.argv[1];
const rawCode = fs.readFileSync(appJsPath, 'utf-8');

const IIFE_END = '})(typeof window !== \'undefined\' ? window : globalThis);';
const idx = rawCode.lastIndexOf(IIFE_END);
if (idx === -1) {
  throw new Error('Could not locate IIFE closing marker in public/app.js');
}

const probeEpilogue = `
  global.__gkmTest = {
    state,
    parseObjectiveAnswer,
    isMultiChoiceQuestion,
    computeContiguousSections,
    getExtraImages,
    normalizeImgSrc,
    stripHtmlToLatex,
    stripHtmlToMarkdown,
    htmlTableToLatex,
    htmlTableToMarkdown,
    escapeLatexPreservingMath,
    buildPaperLatexDocument,
    buildPaperMarkdownDocument,
    buildDynamicMotherAndVariants,
    buildAndLoadComposedPaper,
    updateComposedQuestionScore,
    reorderComposedQuestion,
    removeComposedQuestion,
    swapComposedQuestion,
    handleQuizOptionClick,
    gradeQuiz,
    resetQuizAttempt,
    addQuizWrongsToWrongbook,
    toggleWrongbookByUid,
    updateWrongbookReason,
    updateWrongbookNote,
    exportWrongbookJson,
    handleWrongbookImportFile,
    normalizeStoredWrongbook,
    switchTab,
    handleHashRoute,
    renderComposedPaper,
    renderWrongbook,
    formatMathHtml,
  };
`;

const instrumentedCode = rawCode.slice(0, idx) + probeEpilogue + rawCode.slice(idx);

// ---------------------------------------------------------------------------
// Minimal Pure-JS Mock DOM + Browser Environment (ZERO jsdom)
// ---------------------------------------------------------------------------
function assert(cond, msg) {
  if (!cond) throw new Error(`Assertion failed: ${msg}`);
}
function assertEqual(actual, expected, msg = '') {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) {
    throw new Error(`${msg ? msg + ': ' : ''}expected ${e}, got ${a}`);
  }
}

function decodeEnt(s) {
  return String(s || '')
    .replace(/&quot;/g, '"')
    .replace(/&#39;|&apos;/g, "'")
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&amp;/g, '&');
}

const VOID_HTML = new Set(['br', 'img', 'input', 'hr', 'meta', 'link']);

function parseHtmlNodes(html, ownerDoc) {
  const s = String(html || '');
  const root = new MockElement('#fragment', ownerDoc);
  const stack = [root];
  let i = 0;
  let textStart = 0;
  const n = s.length;

  function flushText(end) {
    if (end > textStart) {
      const txt = decodeEnt(s.slice(textStart, end));
      if (txt) {
        stack[stack.length - 1].appendChild(new MockText(txt));
      }
    }
  }

  while (i < n) {
    if (s[i] !== '<') { i++; continue; }
    if (s.startsWith('<!--', i)) {
      flushText(i);
      const end = s.indexOf('-->', i + 4);
      i = end === -1 ? n : end + 3;
      textStart = i;
      continue;
    }
    const isClose = s[i + 1] === '/';
    const nameStart = isClose ? i + 2 : i + 1;
    if (!/[a-zA-Z]/.test(s[nameStart] || '')) { i++; continue; }
    let nameEnd = nameStart + 1;
    while (nameEnd < n && /[a-zA-Z0-9-]/.test(s[nameEnd])) nameEnd++;
    let j = nameEnd;
    let quote = null;
    while (j < n) {
      const c = s[j];
      if (quote) { if (c === quote) quote = null; }
      else if (c === '"' || c === "'") quote = c;
      else if (c === '>') break;
      j++;
    }
    if (j >= n) { i++; continue; }

    flushText(i);
    const tag = s.slice(nameStart, nameEnd).toLowerCase();
    const rawAttrs = s.slice(nameEnd, j);
    const selfClose = rawAttrs.trimEnd().endsWith('/') || VOID_HTML.has(tag);
    i = j + 1;
    textStart = i;

    if (isClose) {
      for (let k = stack.length - 1; k >= 1; k--) {
        if (stack[k].tagName.toLowerCase() === tag) {
          stack.length = k;
          break;
        }
      }
      continue;
    }

    const el = new MockElement(tag, ownerDoc);
    const attrRe = /([a-zA-Z_:][a-zA-Z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
    let am;
    while ((am = attrRe.exec(rawAttrs)) !== null) {
      const aName = am[1];
      const aVal = am[2] !== undefined ? am[2] : (am[3] !== undefined ? am[3] : (am[4] !== undefined ? am[4] : ''));
      el.setAttribute(aName, decodeEnt(aVal));
    }
    stack[stack.length - 1].appendChild(el);
    if (!selfClose) stack.push(el);
  }
  flushText(n);
  return root._children;
}

class MockText {
  constructor(val) {
    this.nodeType = 3;
    this.nodeValue = String(val);
    this.parentNode = null;
    this.nextSibling = null;
  }
}

function splitCompoundSelector(sel) {
  return sel.trim().split(/\s+/);
}

function matchesSimple(el, part) {
  if (!el || el.nodeType !== 1) return false;
  let rest = part;
  let pseudoFirstChild = false;
  if (rest.endsWith(':first-child')) {
    pseudoFirstChild = true;
    rest = rest.slice(0, -':first-child'.length);
  }
  if (pseudoFirstChild) {
    if (!el.parentNode) return false;
    const elems = el.parentNode.children;
    if (elems[0] !== el) return false;
  }
  const attrMatches = [];
  rest = rest.replace(/\[([^\]=]+)(?:="([^"]*)"|='([^']*)'|=([^\]]*))?\]/g, (_, k, v1, v2, v3) => {
    const val = v1 !== undefined ? v1 : (v2 !== undefined ? v2 : v3);
    attrMatches.push([k.trim(), val]);
    return '';
  });
  const idMatch = rest.match(/#([a-zA-Z0-9_-]+)/);
  if (idMatch) {
    if (el.id !== idMatch[1]) return false;
    rest = rest.replace(idMatch[0], '');
  }
  const classes = [];
  rest = rest.replace(/\.([a-zA-Z0-9_-]+)/g, (_, cls) => { classes.push(cls); return ''; });
  if (rest && rest !== '*') {
    if (el.tagName.toLowerCase() !== rest.toLowerCase()) return false;
  }
  for (const cls of classes) {
    if (!el.classList.contains(cls)) return false;
  }
  for (const [k, v] of attrMatches) {
    const actual = el.getAttribute(k);
    if (actual === null) return false;
    if (v !== undefined && actual !== v) return false;
  }
  return true;
}

function matchesSelector(el, selector) {
  const parts = splitCompoundSelector(selector);
  if (parts.length === 1) return matchesSimple(el, parts[0]);
  if (!matchesSimple(el, parts[parts.length - 1])) return false;
  let cur = el.parentNode;
  for (let i = parts.length - 2; i >= 0; i--) {
    while (cur && !matchesSimple(cur, parts[i])) cur = cur.parentNode;
    if (!cur) return false;
    cur = cur.parentNode;
  }
  return true;
}

class MockElement {
  constructor(tagName, ownerDocument) {
    this.nodeType = 1;
    this.tagName = String(tagName).toUpperCase();
    this.ownerDocument = ownerDocument;
    this._children = [];
    this.parentNode = null;
    this.nextSibling = null;
    this._attrs = new Map();
    this._classes = new Set();
    this._listeners = new Map();
    this.style = {};
    this._value = '';
    this.checked = false;
    this.disabled = false;
    this.files = [];

    const self = this;
    this.classList = {
      add(...cls) { cls.forEach(c => c && self._classes.add(c)); self._syncClassAttr(); },
      remove(...cls) { cls.forEach(c => self._classes.delete(c)); self._syncClassAttr(); },
      toggle(c, force) {
        const has = self._classes.has(c);
        const next = force !== undefined ? Boolean(force) : !has;
        if (next) self._classes.add(c); else self._classes.delete(c);
        self._syncClassAttr();
        return next;
      },
      contains(c) { return self._classes.has(c); }
    };

    this.dataset = new Proxy({}, {
      get(_, prop) {
        const attrName = 'data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase());
        const v = self._attrs.get(attrName);
        return v === undefined ? undefined : v;
      },
      set(_, prop, val) {
        const attrName = 'data-' + String(prop).replace(/[A-Z]/g, m => '-' + m.toLowerCase());
        self.setAttribute(attrName, String(val));
        return true;
      }
    });

    if (this.tagName === 'TEMPLATE') {
      this.content = new MockElement('#template-content', ownerDocument);
    }
  }

  _syncClassAttr() {
    const val = Array.from(this._classes).join(' ');
    if (val) this._attrs.set('class', val);
    else this._attrs.delete('class');
  }

  get className() {
    return Array.from(this._classes).join(' ');
  }
  set className(val) {
    this._classes = new Set(String(val || '').split(/\s+/).filter(Boolean));
    this._syncClassAttr();
  }

  get id() { return this._attrs.get('id') || ''; }
  set id(val) { this.setAttribute('id', String(val)); }

  get value() {
    if (this.tagName === 'INPUT' || this.tagName === 'TEXTAREA' || this.tagName === 'SELECT') {
      return this._value;
    }
    return this._attrs.get('value') || '';
  }
  set value(v) {
    this._value = String(v ?? '');
    this._attrs.set('value', this._value);
  }

  get attributes() {
    const arr = [];
    for (const [name, value] of this._attrs.entries()) arr.push({ name, value });
    return arr;
  }

  setAttribute(name, val) {
    const k = String(name).toLowerCase();
    const s = String(val);
    this._attrs.set(k, s);
    if (k === 'class') {
      this._classes = new Set(s.split(/\s+/).filter(Boolean));
    } else if (k === 'value') {
      this._value = s;
    } else if (k === 'disabled') {
      this.disabled = true;
    }
  }
  getAttribute(name) {
    const k = String(name).toLowerCase();
    return this._attrs.has(k) ? this._attrs.get(k) : null;
  }

  get firstChild() { return this._children[0] || null; }
  get children() { return this._children.filter(c => c.nodeType === 1); }
  get firstElementChild() { return this.children[0] || null; }
  get options() { return this.children.filter(c => c.tagName === 'OPTION'); }

  appendChild(node) {
    if (node.parentNode) {
      const idx = node.parentNode._children.indexOf(node);
      if (idx !== -1) node.parentNode._children.splice(idx, 1);
    }
    node.parentNode = this;
    const prev = this._children[this._children.length - 1] || null;
    if (prev) prev.nextSibling = node;
    node.nextSibling = null;
    this._children.push(node);
    return node;
  }

  remove() {
    if (!this.parentNode) return;
    const arr = this.parentNode._children;
    const idx = arr.indexOf(this);
    if (idx !== -1) {
      arr.splice(idx, 1);
      for (let k = 0; k < arr.length; k++) {
        arr[k].nextSibling = arr[k + 1] || null;
      }
    }
    this.parentNode = null;
  }

  replaceWith(node) {
    if (!this.parentNode) return;
    const arr = this.parentNode._children;
    const idx = arr.indexOf(this);
    if (idx !== -1) {
      node.parentNode = this.parentNode;
      arr.splice(idx, 1, node);
      for (let k = 0; k < arr.length; k++) {
        arr[k].nextSibling = arr[k + 1] || null;
      }
    }
    this.parentNode = null;
  }

  get textContent() {
    return this._children.map(c => (c.nodeType === 3 ? c.nodeValue : c.textContent)).join('');
  }
  set textContent(val) {
    this._children = [];
    if (val !== null && val !== undefined && String(val) !== '') {
      this.appendChild(new MockText(String(val)));
    }
  }

  get innerHTML() {
    return this._rawHtml || '';
  }
  set innerHTML(html) {
    const str = String(html || '');
    this._rawHtml = str;
    if (this.tagName === 'TEMPLATE') {
      this.content._children = [];
      for (const ch of [...parseHtmlNodes(str, this.ownerDocument)]) {
        this.content.appendChild(ch);
      }
      return;
    }
    this._children = [];
    for (const ch of [...parseHtmlNodes(str, this.ownerDocument)]) {
      this.appendChild(ch);
    }
  }

  querySelectorAll(selector) {
    const sels = selector.split(',').map(s => s.trim()).filter(Boolean);
    const out = [];
    function walk(node) {
      for (const c of node._children) {
        if (c.nodeType === 1) {
          if (sels.some(sel => matchesSelector(c, sel))) out.push(c);
          walk(c);
        }
      }
    }
    walk(this);
    return out;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  closest(selector) {
    const sels = selector.split(',').map(s => s.trim()).filter(Boolean);
    let cur = this;
    while (cur && cur.nodeType === 1) {
      if (sels.some(sel => matchesSelector(cur, sel))) return cur;
      cur = cur.parentNode;
    }
    return null;
  }

  addEventListener(type, fn) {
    if (!this._listeners.has(type)) this._listeners.set(type, []);
    this._listeners.get(type).push(fn);
  }

  dispatchEvent(ev) {
    ev.target = ev.target || this;
    ev.preventDefault = ev.preventDefault || (() => {});
    let cur = this;
    while (cur) {
      const fns = cur._listeners?.get(ev.type) || [];
      for (const fn of fns) fn.call(cur, ev);
      if (cur === this.ownerDocument) break;
      cur = cur.parentNode || this.ownerDocument;
    }
  }

  click() {
    this.dispatchEvent({ type: 'click', target: this });
  }
  focus() {}
  select() {}
}

function createMockEnvironment() {
  const storageMap = new Map();
  const mockLocalStorage = {
    getItem(k) { return storageMap.has(k) ? storageMap.get(k) : null; },
    setItem(k, v) { storageMap.set(k, String(v)); },
    removeItem(k) { storageMap.delete(k); },
    clear() { storageMap.clear(); },
  };

  const docListeners = new Map();
  const winListeners = new Map();
  const historyCalls = [];
  const downloads = [];
  const timerQueue = [];
  let timerSeq = 1;

  const mockDocument = {
    _listeners: docListeners,
    documentElement: null,
    body: null,
    createElement(tag) { return new MockElement(tag, mockDocument); },
    getElementById(id) {
      function find(node) {
        if (node.nodeType === 1 && node.id === id) return node;
        for (const c of (node._children || [])) {
          const hit = find(c);
          if (hit) return hit;
        }
        return null;
      }
      return find(mockDocument.documentElement);
    },
    querySelector(sel) { return mockDocument.documentElement.querySelector(sel); },
    querySelectorAll(sel) { return mockDocument.documentElement.querySelectorAll(sel); },
    addEventListener(type, fn) {
      if (!docListeners.has(type)) docListeners.set(type, []);
      docListeners.get(type).push(fn);
    },
    execCommand() { return false; },
  };

  const rootEl = new MockElement('html', mockDocument);
  const bodyEl = new MockElement('body', mockDocument);
  rootEl.appendChild(bodyEl);
  mockDocument.documentElement = rootEl;
  mockDocument.body = bodyEl;

  // Populate key DOM containers referenced by app.js
  const ids = [
    'toast-container', 'theme-icon-moon', 'theme-icon-sun', 'cdn-fallback-banner',
    'cdn-fallback-text', 'basket-drawer', 'full-paper-modal', 'header-year-span',
    'header-stats-badge', 'header-papers-badge', 'papers-archive-heading',
    'analytics-span-label', 'basket-count', 'basket-badge-top', 'drawer-basket-count',
    'drawer-total-count', 'drawer-total-score', 'basket-items-list',
    'wrongbook-badge-top', 'wrongbook-badge-mobile', 'wrongbook-stats-strip',
    'wrongbook-list', 'wrongbook-filter-category', 'wrongbook-filter-reason',
    'wrongbook-filter-keyword', 'wrongbook-import-input',
    'paper-title-display', 'paper-q-count', 'paper-total-score',
    'paper-score-target-badge', 'paper-diff-ratio', 'paper-meta-time',
    'paper-meta-score', 'paper-meta-mode', 'composed-questions-list',
    'composer-quiz-bar', 'reader-quiz-bar', 'reader-paper-title', 'reader-paper-meta',
    'reader-paper-content', 'reader-mode-label', 'view-mode-student', 'view-mode-teacher',
    'filter-keyword', 'result-total-count', 'questions-container', 'pagination-container',
    'papers-cards-grid', 'papers-matched-count', 'analytics-perspective-content',
    'tab-papers', 'tab-explorer', 'tab-analytics', 'tab-composer', 'tab-adaptor', 'tab-wrongbook',
    'nav-btn-papers', 'nav-btn-explorer', 'nav-btn-analytics', 'nav-btn-composer', 'nav-btn-adaptor', 'nav-btn-wrongbook',
  ];
  for (const id of ids) {
    const tag = id.includes('input') || id === 'filter-keyword' || id === 'wrongbook-filter-keyword' ? 'input'
      : id.includes('select') || id === 'wrongbook-filter-category' || id === 'wrongbook-filter-reason' ? 'select'
      : id.startsWith('nav-btn-') ? 'button'
      : 'div';
    const el = mockDocument.createElement(tag);
    el.id = id;
    if (id === 'basket-drawer' || id === 'full-paper-modal' || (id.startsWith('tab-') && id !== 'tab-papers')) {
      el.classList.add('hidden');
    }
    if (id === 'wrongbook-filter-category' || id === 'wrongbook-filter-reason') {
      el.value = '全部';
    }
    bodyEl.appendChild(el);
  }

  let fetchHandler = async (url) => {
    if (url.startsWith('/api/catalog')) return { ok: true, status: 200, json: async () => ({ metadata: {}, papers: [] }) };
    if (url.startsWith('/api/stats')) return { ok: true, status: 200, json: async () => ({ meta: {}, year_trends: [], province_distribution: [], audience_guides: {} }) };
    if (url.startsWith('/api/papers')) return { ok: true, status: 200, json: async () => ({ total: 0, papers: [] }) };
    if (url.startsWith('/api/questions')) return { ok: true, status: 200, json: async () => ({ total: 0, questions: [] }) };
    return { ok: false, status: 404, json: async () => ({ error: 'Not found' }) };
  };

  const mockWindow = {
    location: { hash: '', origin: 'http://127.0.0.1:8765', pathname: '/' },
    addEventListener(type, fn) {
      if (!winListeners.has(type)) winListeners.set(type, []);
      winListeners.get(type).push(fn);
    },
    print() {},
  };

  const mockHistory = {
    replaceState(_st, _title, url) {
      historyCalls.push(url);
      if (typeof url === 'string' && url.startsWith('#')) {
        mockWindow.location.hash = url;
      }
    }
  };

  class MockBlob {
    constructor(parts, opts = {}) {
      this.text = parts.map(p => String(p)).join('');
      this.type = opts.type || '';
      this.size = Buffer.byteLength(this.text, 'utf-8');
    }
  }
  const blobsByUrl = new Map();
  let blobSeq = 1;
  const mockURL = {
    createObjectURL(blob) {
      const u = `blob:mock/${blobSeq++}`;
      blobsByUrl.set(u, blob);
      downloads.push({ url: u, text: blob.text, type: blob.type });
      return u;
    },
    revokeObjectURL(u) { blobsByUrl.delete(u); }
  };

  class MockFileReader {
    readAsText(file) {
      if (file._triggerError) {
        if (this.onerror) this.onerror(new Error('read error'));
        return;
      }
      this.result = file._content;
      if (this.onload) this.onload();
    }
  }

  function mockSetTimeout(fn, delay = 0) {
    const id = timerSeq++;
    if (delay === 0) {
      // Run immediately or queue for explicit flush; running synchronously avoids race flakes in suppressHashSync
      timerQueue.push({ id, fn, delay });
    } else {
      timerQueue.push({ id, fn, delay });
    }
    return id;
  }
  function mockClearTimeout(id) {
    const i = timerQueue.findIndex(t => t.id === id);
    if (i !== -1) timerQueue.splice(i, 1);
  }
  function flushTimers(maxDelay = 10000) {
    const toRun = timerQueue.filter(t => t.delay <= maxDelay);
    for (const t of toRun) {
      mockClearTimeout(t.id);
      t.fn();
    }
  }

  const sandbox = {
    window: mockWindow,
    document: mockDocument,
    localStorage: mockLocalStorage,
    history: mockHistory,
    Blob: MockBlob,
    URL: mockURL,
    FileReader: MockFileReader,
    URLSearchParams,
    AbortController,
    fetch: (url, opts) => fetchHandler(url, opts),
    setTimeout: mockSetTimeout,
    clearTimeout: mockClearTimeout,
    setInterval: () => timerSeq++,
    clearInterval: () => {},
    console: { log() {}, warn() {}, error() {}, debug() {}, info() {} },
    navigator: {},
  };
  sandbox.globalThis = sandbox;
  sandbox.self = sandbox;

  vm.runInNewContext(instrumentedCode, sandbox, { filename: appJsPath });

  return {
    g: mockWindow.__gkmTest,
    window: mockWindow,
    document: mockDocument,
    localStorage: mockLocalStorage,
    storageMap,
    historyCalls,
    downloads,
    flushTimers,
    setFetchHandler(fn) { fetchHandler = fn; },
    async fireDOMContentLoaded() {
      const fns = docListeners.get('DOMContentLoaded') || [];
      for (const fn of fns) await fn();
    },
    async fireHashChange() {
      const fns = winListeners.get('hashchange') || [];
      for (const fn of fns) await fn();
    }
  };
}

const suiteName = process.argv[2] || 'all';
const env = createMockEnvironment();
const { g } = env;

// ===========================================================================
// 1. Pure Helper Unit Tests
// ===========================================================================
if (suiteName === 'all' || suiteName === 'pure_helpers') {

// parseObjectiveAnswer
assertEqual(g.parseObjectiveAnswer('A'), 'A', 'single letter');
assertEqual(g.parseObjectiveAnswer('\\text{B}'), 'B', 'latex text');
assertEqual(g.parseObjectiveAnswer('\\mathrm{C}'), 'C', 'latex mathrm');
assertEqual(g.parseObjectiveAnswer('\\(D\\)'), 'D', 'inline paren math');
assertEqual(g.parseObjectiveAnswer('$BC$'), 'BC', 'dollar math multi');
assertEqual(g.parseObjectiveAnswer('答案：D, B, A, B'), 'ABD', 'dedup & sort');
assertEqual(g.parseObjectiveAnswer('故选（CD）。'), 'CD', 'chinese prefix/parens');
assertEqual(g.parseObjectiveAnswer(''), null, 'empty');
assertEqual(g.parseObjectiveAnswer(null), null, 'null');
assertEqual(g.parseObjectiveAnswer('详见解析'), null, 'non-letter answer');
assertEqual(g.parseObjectiveAnswer('12'), null, 'numeric fill-in answer');
assertEqual(g.parseObjectiveAnswer('Z'), null, 'out of range letter');

// isMultiChoiceQuestion
assertEqual(g.isMultiChoiceQuestion(null), false, 'null q');
assertEqual(g.isMultiChoiceQuestion({ section: '多选题', answer: 'A' }), true, 'by section');
assertEqual(g.isMultiChoiceQuestion({ section: '单选题', answer: 'AC' }), true, 'by multi-letter ans');
assertEqual(g.isMultiChoiceQuestion({ section: '单选题', answer: 'B' }), false, 'single choice');

// computeContiguousSections
const runs = g.computeContiguousSections([
  { section: '单选题', score: 5 },
  { section: '单选题', score: 5 },
  { section: '解答题', score: 13 },
  { section: '单选题', score: 6 },
]);
assertEqual(runs.size, 3, 'non-adjacent same sections remain distinct runs');
assertEqual(runs.get(0).count, 2, 'run 0 count');
assertEqual(runs.get(0).totalScore, 10, 'run 0 score');
assertEqual(runs.get(0).orderIdx, 0, 'run 0 orderIdx');
assertEqual(runs.get(2).count, 1, 'run 2 count');
assertEqual(runs.get(2).totalScore, 13, 'run 2 score');
assertEqual(runs.get(3).count, 1, 'run 3 count');
assertEqual(runs.get(3).orderIdx, 2, 'run 3 orderIdx');

// getExtraImages
assertEqual(g.getExtraImages(null), [], 'null q images');
const extraImgs = g.getExtraImages({
  body: '如图 <img src="/IMG/2024/Q1.png">',
  options: ['选项 <img src="/img/2024/optA.png">'],
  images: [
    'img/2024/q1.png', // already in body (case-insensitive)
    '/img/2024/optA.png', // already in options
    { path: 'img/2024/extra.png' },
    { path: '/IMG/2024/EXTRA.png' }, // duplicate
    { path: 'img_repaint/2024/rep.png' },
    { path: '' },
  ]
});
assertEqual(extraImgs.map(x => x.path), ['img/2024/extra.png', 'img_repaint/2024/rep.png'], 'dedup & filter existing');

// normalizeImgSrc
assertEqual(g.normalizeImgSrc(''), '', 'empty src');
assertEqual(g.normalizeImgSrc('img/2024/a.png'), '/img/2024/a.png', 'relative img');
assertEqual(g.normalizeImgSrc('/img_repaint/2024/b.png'), '/img_repaint/2024/b.png', 'leading slash repaint');
assertEqual(g.normalizeImgSrc('https://cdn.example.com/a.png'), 'https://cdn.example.com/a.png', 'https passthrough');
assertEqual(g.normalizeImgSrc('javascript:alert(1)'), '', 'block javascript:');
assertEqual(g.normalizeImgSrc('/img/../secret.png'), '', 'block traversal');
assertEqual(g.normalizeImgSrc('/etc/passwd'), '', 'block non-img path');

// escapeLatexPreservingMath
const escTex = g.escapeLatexPreservingMath('完成率 50% #1_题，且 $a_n + x_1 = 100\\%$ 与 \\(y_2\\)');
assert(escTex.includes('50\\% \\#1\\_题'), `Expected plain text escaped, got: ${escTex}`);
assert(escTex.includes('$a_n + x_1 = 100\\%$'), `Expected $ math preserved, got: ${escTex}`);
assert(escTex.includes('\\(y_2\\)'), `Expected \\(\\) math preserved, got: ${escTex}`);

// htmlTableToLatex & htmlTableToMarkdown
const tblHtml = '<table><tr><th>变量</th><th>$x_1$</th></tr><tr><td>概率|值</td><td>50%</td></tr></table>';
const texTbl = g.htmlTableToLatex(tblHtml);
assert(texTbl.includes('\\begin{tabular}{|c|c|}'), `Missing tabular header: ${texTbl}`);
assert(texTbl.includes('变量 & $x_1$ \\\\ \\hline'), `Missing header row: ${texTbl}`);
assert(texTbl.includes('概率|值 & 50\\% \\\\ \\hline'), `Missing escaped body row: ${texTbl}`);
assertEqual(g.htmlTableToLatex('<table></table>'), '\n% [题中表格数据]\n', 'empty latex table fallback');

const mdTbl = g.htmlTableToMarkdown(tblHtml);
assert(mdTbl.includes('| 变量 | $x_1$ |'), `Missing md header: ${mdTbl}`);
assert(mdTbl.includes('| --- | --- |'), `Missing md sep: ${mdTbl}`);
assert(mdTbl.includes('| 概率\\|值 | 50% |'), `Missing escaped pipe in md row: ${mdTbl}`);
assertEqual(g.htmlTableToMarkdown('<table></table>'), '', 'empty md table fallback');

// stripHtmlToLatex & stripHtmlToMarkdown
const richHtml = '<p>已知 <b>$a_1=2$</b> &amp; 占比 10%</p><div class="overflow-x-auto"><table><tr><td>A</td><td>1</td></tr></table></div><img src="/img/2024/fig.png"><img src="https://evil.test/x.png">';
const strippedTex = g.stripHtmlToLatex(richHtml);
assert(strippedTex.includes('$a_1=2$ \\&'.replace('\\&', '&')) && strippedTex.includes('10\\%'), `stripHtmlToLatex text: ${strippedTex}`);
assert(strippedTex.includes('\\begin{tabular}{|c|c|}'), 'stripHtmlToLatex table');
assert(strippedTex.includes('\\includegraphics[width=0.75\\textwidth]{2024/fig.png}'), 'stripHtmlToLatex local img');
assert(strippedTex.includes('% [附图: https://evil.test/x.png]'), 'stripHtmlToLatex external img comment');

const strippedMd = g.stripHtmlToMarkdown(richHtml);
assert(strippedMd.includes('**$a_1=2$** & 占比 10%'), `stripHtmlToMarkdown bold/entities: ${strippedMd}`);
assert(strippedMd.includes('| A | 1 |'), 'stripHtmlToMarkdown table');
assert(strippedMd.includes('![题图](/img/2024/fig.png)'), 'stripHtmlToMarkdown img');

// buildPaperLatexDocument & buildPaperMarkdownDocument
const sampleDocQs = [
  {
    uid: 'Q-1',
    section: '单选题',
    score: 5,
    body: '设 $x_1=1$，求 100% 匹配。',
    options: ['$1$', '$2$'],
    images: ['img/2024/extra1.png'],
    answer: 'A',
    solution: '由 $x_1=1$ 得 A。'
  }
];
const docTexNoSol = g.buildPaperLatexDocument({ title: '测试_卷 100%', dateExpr: '2026年', questions: sampleDocQs, includeSolutions: false });
assert(docTexNoSol.includes('\\documentclass[11pt,a4paper]{ctexart}'), 'latex preamble');
assert(docTexNoSol.includes('\\title{\\textbf{测试\\_卷 100\\%}}'), 'escaped latex title');
assert(docTexNoSol.includes('\\begin{enumerate}[label=(\\Alph*)]'), 'latex options');
assert(docTexNoSol.includes('\\includegraphics[width=0.75\\textwidth]{2024/extra1.png}'), 'latex extra img');
assert(!docTexNoSol.includes('\\paragraph{【参考答案】}'), 'student latex omits answers');

const docTexWithSol = g.buildPaperLatexDocument({ title: '测试卷', questions: sampleDocQs, includeSolutions: true });
assert(docTexWithSol.includes('\\paragraph{【参考答案】} A'), 'teacher latex includes answer');
assert(docTexWithSol.includes('\\paragraph{【详细解析】}'), 'teacher latex includes solution');

const docMdNoSol = g.buildPaperMarkdownDocument({ title: '测试卷', timeMinutes: 90, totalScore: 5, modeLabel: '学生模考版', questions: sampleDocQs, includeSolutions: false });
assert(docMdNoSol.includes('# 测试卷'), 'md title');
assert(docMdNoSol.includes('考试时间：90分钟 ｜ 试卷满分：5分 ｜ 模式：学生模考版'), 'md meta');
assert(docMdNoSol.includes('- **A.** $1$'), 'md options');
assert(docMdNoSol.includes('![题图](/img/2024/extra1.png)'), 'md extra img');
assert(!docMdNoSol.includes('【参考答案】'), 'student md omits answers');

const docMdWithSol = g.buildPaperMarkdownDocument({ title: '测试卷', totalScore: 5, questions: sampleDocQs, includeSolutions: true });
assert(docMdWithSol.includes('> **【参考答案】** A'), 'teacher md includes answer');
assert(docMdWithSol.includes('> **【详细解析】**'), 'teacher md includes solution');

// buildDynamicMotherAndVariants
const mother = g.buildDynamicMotherAndVariants({
  uid: 'GK-2024-test-15',
  paper_name: '2024年测试卷',
  section: '解答题',
  category: '数列',
  difficulty: '中档',
  score: 13,
  body: '已知数列 $\\{a_n\\}$ 满足 $a_1=1$。',
  options: [],
  images: [],
  answer: '$a_n=n$',
  solution: '累加可得。',
  adaptation: {
    adaptable_parameters: ['首项 $a_1$', '递推系数 <k>'],
    variation_strategies: ['策略A', '策略B', '策略C'],
    core_invariants: ['等差结构不变'],
    sample_derivative_direction: '变为求前n项和'
  }
});
assertEqual(mother.uid, 'GK-2024-test-15', 'dynamic mother uid');
assert(mother.variants && mother.variants.param && mother.variants.inverse && mother.variants.context && mother.variants.extension, 'all 4 variant strategies');
assert(mother.variants.param.intent.includes('策略A') && mother.variants.param.intent.includes('核心不变量：等差结构不变') && mother.variants.param.intent.includes('变为求前n项和'), 'param intent populated');
assert(mother.variants.param.body.includes('&lt;k&gt;'), 'param body escapes HTML in adaptable_parameters');
}

// ===========================================================================
// 2. Interactive State & Mock DOM Flow Tests
// ===========================================================================

// Flow A: Quiz Grading Math (single exact, multi exact/partial/wrong, unanswered, summary + add wrongs)
if (suiteName === 'all' || suiteName === 'quiz_grading') {
await env.fireDOMContentLoaded();
env.flushTimers(0);
const quizQs = [
  { uid: 'Q-S1', section: '单选题', score: 5, body: 'S1', options: ['1', '2', '3', '4'], answer: 'B', solution: 'B', category: '数列', difficulty: '基础', paper_name: '卷1' },
  { uid: 'Q-M1', section: '多选题', score: 6, body: 'M1', options: ['1', '2', '3', '4'], answer: 'ACD', solution: 'ACD', category: '数列', difficulty: '中档', paper_name: '卷1' },
  { uid: 'Q-M2', section: '多选题', score: 6, body: 'M2', options: ['1', '2', '3', '4'], answer: 'ABC', solution: 'ABC', category: '数列', difficulty: '中档', paper_name: '卷1' },
  { uid: 'Q-M3', section: '多选题', score: 6, body: 'M3', options: ['1', '2', '3', '4'], answer: 'ABD', solution: 'ABD', category: '数列', difficulty: '压轴', paper_name: '卷1' },
  { uid: 'Q-S2', section: '单选题', score: 5, body: 'S2', options: ['1', '2', '3', '4'], answer: 'D', solution: 'D', category: '数列', difficulty: '基础', paper_name: '卷1' },
  { uid: 'Q-SUBJ', section: '解答题', score: 13, body: 'Subj', options: [], answer: '42', solution: '42', category: '数列', difficulty: '压轴', paper_name: '卷1' },
];
g.buildAndLoadComposedPaper({ paper_title: '测试组卷', preset: 'custom', time_minutes: 60, questions: quizQs });

// Click options via delegated DOM click AND direct handleQuizOptionClick
env.document.querySelector('[data-opt-key="composer:Q-S1:B"]').click(); // exact 5 via delegated click
g.handleQuizOptionClick('composer', 'Q-M1', 'A');
g.handleQuizOptionClick('composer', 'Q-M1', 'C');
g.handleQuizOptionClick('composer', 'Q-M1', 'D'); // exact 6
g.handleQuizOptionClick('composer', 'Q-M2', 'A');
g.handleQuizOptionClick('composer', 'Q-M2', 'B'); // partial 2/3 of 6 = 4
g.handleQuizOptionClick('composer', 'Q-M3', 'A');
g.handleQuizOptionClick('composer', 'Q-M3', 'C'); // wrong (C not in ABD) = 0
// Q-S2 left unanswered = 0

assertEqual(env.document.getElementById('composer-answered-count').textContent, '4', 'answered counter before grading');
env.document.querySelector('[data-action="grade-quiz"][data-context="composer"]').click();
const qRes = g.state.quiz.composer.results;
assertEqual(qRes.earnedScore, 15, 'quiz earnedScore (5 + 6 + 4 + 0 + 0)');
assertEqual(qRes.maxScore, 28, 'quiz maxScore excludes subjective');
assertEqual(qRes.correctCount, 2, 'correctCount');
assertEqual(qRes.partialCount, 1, 'partialCount');
assertEqual(qRes.wrongCount, 1, 'wrongCount');
assertEqual(qRes.unansweredCount, 1, 'unansweredCount');
assertEqual(qRes.perQuestion['Q-M2'].status, 'partial', 'M2 partial status');
assertEqual(qRes.perQuestion['Q-M2'].earned, 4, 'M2 partial score');
assertEqual(qRes.perQuestion['Q-M3'].status, 'wrong', 'M3 wrong status');
assertEqual(qRes.perQuestion['Q-S2'].status, 'unanswered', 'S2 unanswered status');
assertEqual(qRes.wrongUids, ['Q-M2', 'Q-M3', 'Q-S2'], 'wrongUids');

const quizBarHtml = env.document.getElementById('composer-quiz-bar').innerHTML;
assert(quizBarHtml.includes('15') && quizBarHtml.includes('/ 28 分'), `Quiz summary missing score: ${quizBarHtml}`);
assert(quizBarHtml.includes('部分对 1') && quizBarHtml.includes('错题 1') && quizBarHtml.includes('未答 1'), 'Quiz summary missing counts');

// Add quiz wrongs to wrongbook via delegated click & verify localStorage persistence
env.document.querySelector('[data-action="add-quiz-wrongs"][data-context="composer"]').click();
assertEqual(g.state.wrongbook.length, 3, '3 wrongs added to wrongbook');
const storedWb = JSON.parse(env.localStorage.getItem('gaokao_wrongbook'));
assertEqual(storedWb.length, 3, 'wrongbook persisted in localStorage');
assertEqual(env.document.getElementById('wrongbook-badge-top').textContent, '3', 'wrongbook badge updated');
}

// Flow B: Wrongbook note update, JSON export, import validation (valid / oversized / invalid)
if (suiteName === 'all' || suiteName === 'wrongbook') {
await env.fireDOMContentLoaded();
env.flushTimers(0);
g.state.questions = [{ uid: 'WB-1', section: '多选题', score: 6, body: 'WB1', options: ['a', 'b'], answer: 'AB', solution: 's', category: '数列', difficulty: '中档', paper_name: '卷1' }];
g.toggleWrongbookByUid('WB-1', 'explorer');
g.renderWrongbook();

const noteTextarea = env.document.getElementById('wb-note-WB-1');
assert(noteTextarea !== null, 'wrongbook note textarea rendered');
noteTextarea.value = '漏选了 C，注意边界值';
noteTextarea.dispatchEvent({ type: 'change', target: noteTextarea });
const storedAfterNote = JSON.parse(env.localStorage.getItem('gaokao_wrongbook'));
assertEqual(storedAfterNote.find(w => w.uid === 'WB-1').note, '漏选了 C，注意边界值', 'note persisted via change event');

const prevDlCount = env.downloads.length;
g.exportWrongbookJson();
assertEqual(env.downloads.length, prevDlCount + 1, 'export triggered blob download');
const exportedJson = JSON.parse(env.downloads[env.downloads.length - 1].text);
assertEqual(exportedJson.schema, 'gaokao_math_wrongbook_v1', 'export schema');
assertEqual(exportedJson.count, 1, 'export count');

// Valid import: 1 duplicate + 1 new item
const validImportInput = {
  value: 'fakepath.json',
  files: [{
    size: 512,
    _content: JSON.stringify({
      schema: 'gaokao_math_wrongbook_v1',
      items: [
        { uid: 'WB-1', body: 'dup', section: '多选题' },
        { uid: 'Q-NEW-99', body: '新错题 $x^2=1$', answer: '$\\pm 1$', reason: '计算失误', note: '开方正负号' }
      ]
    })
  }]
};
g.handleWrongbookImportFile({ target: validImportInput });
assertEqual(g.state.wrongbook.length, 2, 'valid import added 1 new, skipped 1 duplicate');
assertEqual(validImportInput.value, '', 'file input cleared after valid import');
assertEqual(g.state.wrongbook.find(w => w.uid === 'Q-NEW-99').reason, '计算失误', 'imported reason preserved');

// Oversized import rejected (> 5MB)
const oversizedInput = {
  value: 'huge.json',
  files: [{ size: 6 * 1024 * 1024, _content: '[]' }]
};
g.handleWrongbookImportFile({ target: oversizedInput });
assertEqual(g.state.wrongbook.length, 2, 'oversized import did not mutate wrongbook');
assertEqual(oversizedInput.value, '', 'oversized file input cleared');

// Invalid JSON / wrong root object rejected
const badJsonInput = {
  value: 'bad.json',
  files: [{ size: 32, _content: '{not valid json' }]
};
g.handleWrongbookImportFile({ target: badJsonInput });
assertEqual(g.state.wrongbook.length, 2, 'malformed JSON did not mutate wrongbook');
assertEqual(badJsonInput.value, '', 'malformed file input cleared');

const badRootInput = {
  value: 'badroot.json',
  files: [{ size: 32, _content: '{"hello": "world"}' }]
};
g.handleWrongbookImportFile({ target: badRootInput });
assertEqual(g.state.wrongbook.length, 2, 'invalid root schema did not mutate wrongbook');
}

// Flow C: Composer slot interactions (in-place score edit, reorder, remove, swap race protection)
if (suiteName === 'all' || suiteName === 'composer_slots') {
await env.fireDOMContentLoaded();
env.flushTimers(0);
const compQs = [
  { uid: 'C-1', section: '单选题', score: 5, body: 'C1', options: ['a', 'b'], answer: 'A', solution: 's1', paper_name: '卷A', difficulty: '基础' },
  { uid: 'C-2', section: '单选题', score: 5, body: 'C2', options: ['a', 'b'], answer: 'B', solution: 's2', paper_name: '卷B', difficulty: '中档' },
  { uid: 'C-3', section: '解答题', score: 13, body: 'C3', options: [], answer: '1', solution: 's3', paper_name: '卷C', difficulty: '压轴' },
];
g.buildAndLoadComposedPaper({ paper_title: '组卷测试', preset: 'custom', questions: compQs });
const compListEl = env.document.getElementById('composed-questions-list');
const firstItemNodeBefore = compListEl.querySelector('.exam-problem-item[data-index="0"]');
assert(firstItemNodeBefore !== null, 'composer item 0 rendered');

// In-place score edit via delegated change event preserves DOM node identity
const scoreInput0 = compListEl.querySelector('input[data-action="composer-score-change"][data-index="0"]');
scoreInput0.value = '8';
scoreInput0.dispatchEvent({ type: 'change', target: scoreInput0 });
const firstItemNodeAfter = compListEl.querySelector('.exam-problem-item[data-index="0"]');
assert(firstItemNodeAfter === firstItemNodeBefore, 'updateComposedQuestionScore updated in-place without re-rendering DOM node');
assertEqual(g.state.composedPaper.questions[0].score, 8, 'score updated in state');
assertEqual(env.document.getElementById('paper-total-score').textContent, '26', 'total score updated (8+5+13)');
assert(compListEl.querySelector('[data-role="composer-q-meta"][data-index="0"]').textContent.includes('8分'), 'meta badge updated in-place');
assert(compListEl.querySelector('.exam-section-header[data-section-start="0"]').firstElementChild.textContent.includes('共 13 分'), 'section header score updated in-place');

// Score clamping (>50 -> 50)
g.updateComposedQuestionScore(0, '99');
assertEqual(g.state.composedPaper.questions[0].score, 50, 'score clamped to 50');

// Reorder: move index 0 ('C-1') to index 2 -> [C-2, C-3, C-1] (3 non-adjacent sections!)
g.reorderComposedQuestion(0, 2);
assertEqual(g.state.composedPaper.questions.map(q => q.uid), ['C-2', 'C-3', 'C-1'], 'reordered UIDs');
assertEqual(g.state.composedPaper.questions.map(q => q.exam_index), [1, 2, 3], 'reindexed exam_index');
assertEqual(compListEl.querySelectorAll('.exam-section-header').length, 3, '3 contiguous section headers after splitting 单选题');

// Remove middle question (index 1: 'C-3') via delegated click -> [C-2, C-1]
compListEl.querySelector('button[data-action="composer-remove"][data-index="1"]').click();
assertEqual(g.state.composedPaper.questions.map(q => q.uid), ['C-2', 'C-1'], 'removed middle UID');
assertEqual(g.state.composedPaper.total_questions, 2, 'total_questions updated');
assertEqual(g.state.composedPaper.total_score, 55, 'total_score updated (5 + 50)');

// Swap race protection with controllable async mock fetch
let resolveSwap1;
let fetchCount1 = 0;
env.setFetchHandler((url) => {
  if (url.startsWith('/api/question/similar')) {
    fetchCount1++;
    return new Promise((res) => { resolveSwap1 = res; });
  }
  return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
});

// Start swap on index 0 (C-2), and double-click same slot while in flight -> ignored!
const swapPromise1 = g.swapComposedQuestion(0);
const swapPromiseDup = g.swapComposedQuestion(0);
assertEqual(fetchCount1, 1, 'duplicate click on swapping UID ignored');

// Reorder C-2 from index 0 to index 1 WHILE fetch is still in flight!
g.reorderComposedQuestion(0, 1);
assertEqual(g.state.composedPaper.questions.map(q => q.uid), ['C-1', 'C-2'], 'reordered while swap in flight');

resolveSwap1({
  ok: true,
  status: 200,
  json: async () => ({
    question: { uid: 'C-2-ALT', section: '单选题', score: 5, body: 'ALT', options: ['x', 'y'], answer: 'A', solution: 'alt', paper_name: '卷新', difficulty: '中档' }
  })
});
await swapPromise1;
await swapPromiseDup;
// Must replace C-2 at its LIVE index (1), NOT clobber C-1 at index 0!
assertEqual(g.state.composedPaper.questions.map(q => q.uid), ['C-1', 'C-2-ALT'], 'swap resolved to live index after reorder');

// Generation race protection: start swap, then load a new paper before fetch resolves -> stale swap discarded!
let resolveSwap2;
env.setFetchHandler((url) => {
  if (url.startsWith('/api/question/similar')) {
    return new Promise((res) => { resolveSwap2 = res; });
  }
  return Promise.resolve({ ok: false, status: 404, json: async () => ({}) });
});
const swapPromiseGen = g.swapComposedQuestion(0);
g.buildAndLoadComposedPaper({
  paper_title: '全新试卷',
  preset: 'custom',
  questions: [{ uid: 'NEW-1', section: '单选题', score: 5, body: 'New', options: ['a'], answer: 'A', solution: 's', paper_name: '新' }]
});
resolveSwap2({
  ok: true,
  status: 200,
  json: async () => ({
    question: { uid: 'STALE-Q', section: '单选题', score: 5, body: 'Stale', options: ['a'], answer: 'A', solution: 's', paper_name: '旧' }
  })
});
await swapPromiseGen;
assertEqual(g.state.composedPaper.questions.map(q => q.uid), ['NEW-1'], 'stale swap discarded after composeGeneration increment');
}

// Flow D: Tab switching & #paper= / #question= / #tab= hash deep-linking
if (suiteName === 'all' || suiteName === 'tabs_and_hashes') {
await env.fireDOMContentLoaded();
env.flushTimers(0);

g.switchTab('wrongbook', true);
env.flushTimers(0);
assertEqual(g.state.currentTab, 'wrongbook', 'switchTab updates state.currentTab');
assertEqual(env.window.location.hash, '#tab=wrongbook', 'switchTab updates hash');
assert(!env.document.getElementById('tab-wrongbook').classList.contains('hidden'), 'tab-wrongbook visible');
assert(env.document.getElementById('tab-papers').classList.contains('hidden'), 'tab-papers hidden');
assertEqual(env.document.getElementById('nav-btn-wrongbook').getAttribute('aria-selected'), 'true', 'nav aria-selected true');

// Hash deep-link: #tab=explorer via hashchange event
env.window.location.hash = '#tab=explorer';
await env.fireHashChange();
assertEqual(g.state.currentTab, 'explorer', 'hashchange #tab=explorer switches tab');

// Hash deep-link: #paper=P-2024-new_gaokao_paper_1
env.setFetchHandler(async (url) => {
  if (url.startsWith('/api/paper?id=P-2024-new_gaokao_paper_1')) {
    return {
      ok: true,
      status: 200,
      json: async () => ({
        paper: { paper_id: 'P-2024-new_gaokao_paper_1', paper_name: '2024年新高考I卷', year: 2024, province: '全国', track: '新高考', paper_type: '新高考全国卷' },
        total_questions: 1,
        total_score: 5,
        questions: [{ uid: 'GK-2024-new_gaokao_paper_1-01', section: '单选题', score: 5, body: '题1', options: ['A', 'B'], answer: 'A', solution: '解', category: '集合与常用逻辑用语', difficulty: '基础' }]
      })
    };
  }
  if (url.startsWith('/api/question?uid=GK-2024-new_gaokao_paper_1-01')) {
    return {
      ok: true,
      status: 200,
      json: async () => ({ uid: 'GK-2024-new_gaokao_paper_1-01', paper_name: '2024年新高考I卷', track: '新高考', section: '单选题', question_number: 1, score: 5, body: '题1', options: ['A', 'B'], answer: 'A', solution: '解', category: '集合与常用逻辑用语', subtags: [], methods: [], difficulty: '基础' })
    };
  }
  return { ok: true, status: 200, json: async () => ({ metadata: {}, papers: [], total: 0, questions: [] }) };
});

env.window.location.hash = '#paper=P-2024-new_gaokao_paper_1';
await g.handleHashRoute(false);
assertEqual(env.document.getElementById('reader-paper-title').textContent, '2024年新高考I卷', 'deep-linked paper loaded into modal');
assert(!env.document.getElementById('full-paper-modal').classList.contains('hidden'), 'full-paper-modal opened');

// Hash deep-link: #question=GK-2024-new_gaokao_paper_1-01
env.window.location.hash = '#question=GK-2024-new_gaokao_paper_1-01';
await g.handleHashRoute(false);
assertEqual(g.state.currentTab, 'explorer', 'question deep link switches to explorer');
assertEqual(env.document.getElementById('filter-keyword').value, 'GK-2024-new_gaokao_paper_1-01', 'keyword input populated');
assertEqual(env.document.getElementById('result-total-count').textContent, '1', 'result count 1');
assert(!env.document.getElementById('solution-drawer-GK-2024-new_gaokao_paper_1-01').classList.contains('hidden'), 'solution drawer auto-opened');
}

console.log(JSON.stringify({ ok: true, suite: suiteName }));
"""


class TestFrontendInteractions(unittest.TestCase):
    def _run_suite(self, suite_name: str):
        res = subprocess.run(
            ["node", "--input-type=module", "-e", NODE_HARNESS, str(APP_JS), suite_name],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(
            res.returncode,
            0,
            f"Node vm interaction suite '{suite_name}' failed:\nSTDOUT:\n{res.stdout}\nSTDERR:\n{res.stderr}",
        )
        data = json.loads(res.stdout.strip().splitlines()[-1])
        self.assertTrue(data.get("ok"))

    def test_pure_helpers(self):
        self._run_suite("pure_helpers")

    def test_quiz_grading_and_delegated_clicks(self):
        self._run_suite("quiz_grading")

    def test_wrongbook_persistence_export_and_import_validation(self):
        self._run_suite("wrongbook")

    def test_composer_slot_interactions_and_swap_race_protection(self):
        self._run_suite("composer_slots")

    def test_tab_switching_and_hash_deep_linking(self):
        self._run_suite("tabs_and_hashes")


if __name__ == "__main__":
    unittest.main()

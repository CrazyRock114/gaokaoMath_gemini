/**
 * Gaokao Math Question Bank System (1952-2026)
 * Hardened Client-Side Controller, Sanitizer & Interactive Engine
 */

(function (global) {
  'use strict';

  // ====================================================================
  // 1. Safe Storage, Escaping, & Security Sanitizer (Phase 0)
  // ====================================================================

  // ====================================================================
  // 1A. Safe Storage, Escaping & Hoisted Hot-Path Regexes (Phase 0 / M3)
  // ====================================================================

  const HTML_ESCAPE_CHECK_RE = /[&<>"']/;
  const HTML_ESCAPE_GLOBAL_RE = /[&<>"']/g;
  const HTML_ESCAPE_MAP = {
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;'
  };
  const MATH_ESCAPE_CHECK_RE = /[&<>]/;
  const MATH_ESCAPE_GLOBAL_RE = /[&<>]/g;
  const BLANK_UNDERSCORE_SPLIT_RE = /(_{4,})/g;
  const BLANK_UNDERSCORE_EXACT_RE = /^_{4,}$/;
  const MATH_BLANK_RE = /_{2,}/g;
  const UNWRAP_BLOCK_PAREN_RE = /\\\(\s*(<(div|table)\b[\s\S]*?<\/\2>)\s*\\\)/gi;
  const UNWRAP_BLOCK_BRACKET_RE = /\\\[\s*(<(div|table)\b[\s\S]*?<\/\2>)\s*\\\]/gi;
  const PURE_QUAD_MATH_RE = /^(?:\$(?!\$)|\\\()\s*\\quad(?:\s*\\quad)*\s*(?:\$|\\\))$/;
  const TRAILING_OPEN_PAREN_RE = /[（(]\s*$/;
  const LEADING_CLOSE_PAREN_RE = /^\s*[）)]/;
  const QUAD_PARENS_TEXT_RE = /[（(]\s*\\quad(?:\s*\\quad)*\s*[）)]/g;
  const REGEX_META_RE = /[.*+?^${}()|[\]\\]/g;
  const ATTR_PARSE_RE = /([a-zA-Z_:][a-zA-Z0-9_.:-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g;
  const HIGHLIGHT_REGEX_CACHE = new Map();

  function replaceHtmlEscapeChar(ch) {
    return HTML_ESCAPE_MAP[ch];
  }

  function logDevDebug(context, err) {
    if (typeof window !== 'undefined' && typeof console !== 'undefined' && typeof console.debug === 'function') {
      console.debug(`[GaokaoMath] ${context}:`, err);
    }
  }

  function safeStorageGet(key, fallback, { raw = false } = {}) {
    try {
      if (typeof localStorage === 'undefined') return fallback;
      const stored = localStorage.getItem(key);
      if (stored === null) return fallback;
      return raw ? stored : JSON.parse(stored);
    } catch (err) {
      logDevDebug(`Storage read failed for ${key}`, err);
      return fallback;
    }
  }

  function safeStorageSet(key, value, { raw = false, silent = false } = {}) {
    try {
      if (typeof localStorage === 'undefined') return false;
      localStorage.setItem(key, raw ? String(value) : JSON.stringify(value));
      return true;
    } catch (err) {
      logDevDebug(`Storage write failed for ${key}`, err);
      if (!silent && err && (err.name === 'QuotaExceededError' || err.code === 22) && typeof showToast === 'function') {
        showToast('本地存储空间已满，请先导出备份或清理部分试卷篮/错题本记录', 'warning');
      }
      return false;
    }
  }

  function escapeHtml(str) {
    if (str === null || str === undefined) return '';
    const s = String(str);
    return HTML_ESCAPE_CHECK_RE.test(s) ? s.replace(HTML_ESCAPE_GLOBAL_RE, replaceHtmlEscapeChar) : s;
  }

  function escapeAttr(str) {
    return escapeHtml(str);
  }

  function decodeBasicEntities(str) {
    return String(str || '')
      .replace(/&quot;/gi, '"')
      .replace(/&#39;|&apos;/gi, "'")
      .replace(/&lt;/gi, '<')
      .replace(/&gt;/gi, '>')
      .replace(/&amp;/gi, '&');
  }

  // Strict HTML Allowlist Configuration
  const ALLOWED_TAGS = new Set([
    'div', 'span', 'p', 'br', 'b', 'strong', 'i', 'em',
    'table', 'thead', 'tbody', 'tr', 'th', 'td',
    'img', 'ul', 'ol', 'li', 'sup', 'sub', 'mark'
  ]);
  const VOID_TAGS = new Set(['br', 'img']);
  const DROP_CONTENT_TAGS = new Set([
    'script', 'style', 'iframe', 'object', 'embed', 'svg',
    'math', 'template', 'noscript', 'form', 'textarea', 'title', 'head'
  ]);

  function isSafeImgSrc(rawVal) {
    const val = decodeBasicEntities(rawVal).trim();
    if (!val) return false;
    // Block control chars, whitespace injection, quotes, angle brackets, traversal, and sentinel PUA chars
    if (/[\x00-\x1f\x7f\s"'<>\\\uE000\uE001]/.test(val)) return false;
    if (val.includes('..')) return false;
    return /^(?:\/img\/|\/img_repaint\/|https:\/\/)/i.test(val);
  }

  function sanitizeClassAttr(rawVal) {
    return String(rawVal || '')
      .replace(/[^a-zA-Z0-9_\-:\/.\[\]\s]/g, ' ')
      .replace(/\s+/g, ' ')
      .trim();
  }

  function sanitizeSingleAttr(tag, name, rawVal) {
    const attr = String(name || '').toLowerCase().trim();
    if (!attr || attr.startsWith('on')) return null;
    if (attr === 'class') {
      const cleaned = sanitizeClassAttr(rawVal);
      return cleaned ? `class="${escapeAttr(cleaned)}"` : null;
    }
    if ((attr === 'colspan' || attr === 'rowspan') && (tag === 'td' || tag === 'th')) {
      const v = String(rawVal || '').trim();
      return /^\d{1,3}$/.test(v) ? `${attr}="${v}"` : null;
    }
    if (attr === 'alt' && tag === 'img') {
      const cleanedAlt = decodeBasicEntities(rawVal).replace(/[\uE000\uE001]/g, '').trim();
      return `alt="${escapeAttr(cleanedAlt)}"`;
    }
    if (attr === 'src' && tag === 'img') {
      const val = decodeBasicEntities(rawVal).trim();
      if (!isSafeImgSrc(val)) return null;
      return `src="${escapeAttr(val)}"`;
    }
    return null;
  }

  // ====================================================================
  // 1B. Linear Math Tokenizer & Fast-Path Plain-Text Formatter
  // ====================================================================

  function isEscapedAt(str, idx) {
    if (idx <= 0 || str[idx - 1] !== '\\') return false;
    let backslashes = 1;
    for (let j = idx - 2; j >= 0 && str[j] === '\\'; j--) {
      backslashes++;
    }
    return (backslashes & 1) === 1;
  }

  /**
   * Step 1: Linear math delimiter tokenizer respecting backslash escapes.
   * Recognizes $$...$$, \[...\], \(...\), and $...$ BEFORE any HTML parsing.
   */
  function tokenizeMathSegments(input) {
    const tokens = [];
    const len = input.length;
    let i = 0;
    let textStart = 0;
    let nextDollar = input.indexOf('$');
    let nextSlash = input.indexOf('\\');

    function flushText(endIdx) {
      if (endIdx > textStart) {
        tokens.push({ type: 'text', value: input.slice(textStart, endIdx) });
      }
    }

    while (i < len) {
      if (nextDollar !== -1 && nextDollar < i) nextDollar = input.indexOf('$', i);
      if (nextSlash !== -1 && nextSlash < i) nextSlash = input.indexOf('\\', i);
      if (nextDollar === -1) {
        if (nextSlash === -1) break;
        i = nextSlash;
      } else if (nextSlash === -1 || nextDollar < nextSlash) {
        i = nextDollar;
      } else {
        i = nextSlash;
      }

      const ch = input[i];

      // 1. Display $$...$$
      if (ch === '$' && input[i + 1] === '$' && !isEscapedAt(input, i)) {
        let j = i + 2;
        let found = -1;
        while (j < len - 1) {
          const pos = input.indexOf('$$', j);
          if (pos === -1) break;
          if (!isEscapedAt(input, pos)) {
            found = pos;
            break;
          }
          j = pos + 1;
        }
        if (found !== -1) {
          flushText(i);
          tokens.push({ type: 'math', value: input.slice(i, found + 2) });
          i = found + 2;
          textStart = i;
          continue;
        }
      }

      // 2. Display \[...\]
      if (ch === '\\' && input[i + 1] === '[' && !isEscapedAt(input, i)) {
        let j = i + 2;
        let found = -1;
        while (j < len - 1) {
          const pos = input.indexOf('\\]', j);
          if (pos === -1) break;
          if (!isEscapedAt(input, pos)) {
            found = pos;
            break;
          }
          j = pos + 2;
        }
        if (found !== -1) {
          flushText(i);
          tokens.push({ type: 'math', value: input.slice(i, found + 2) });
          i = found + 2;
          textStart = i;
          continue;
        }
      }

      // 3. Inline \(...\)
      if (ch === '\\' && input[i + 1] === '(' && !isEscapedAt(input, i)) {
        let j = i + 2;
        let found = -1;
        while (j < len - 1) {
          const pos = input.indexOf('\\)', j);
          if (pos === -1) break;
          if (!isEscapedAt(input, pos)) {
            found = pos;
            break;
          }
          j = pos + 2;
        }
        if (found !== -1) {
          flushText(i);
          tokens.push({ type: 'math', value: input.slice(i, found + 2) });
          i = found + 2;
          textStart = i;
          continue;
        }
      }

      // 4. Inline $...$ (single dollar, non-empty, not crossing double newline)
      if (ch === '$' && input[i + 1] !== '$' && !isEscapedAt(input, i)) {
        let j = i + 1;
        let found = -1;
        let dblNl = -2;
        while (j < len) {
          const pos = input.indexOf('$', j);
          if (pos === -1) break;
          if (dblNl === -2) dblNl = input.indexOf('\n\n', i + 1);
          if (dblNl !== -1 && dblNl < pos) break;
          if (!isEscapedAt(input, pos)) {
            if (input[pos + 1] === '$') break;
            if (pos > i + 1) {
              found = pos;
            }
            break;
          }
          j = pos + 1;
        }
        if (found !== -1) {
          flushText(i);
          tokens.push({ type: 'math', value: input.slice(i, found + 1) });
          i = found + 1;
          textStart = i;
          continue;
        }
      }

      i++;
    }

    flushText(len);
    return tokens;
  }

  function escapeRegex(str) {
    return String(str).replace(REGEX_META_RE, '\\$&');
  }

  function getHighlightRegex(highlightKeyword) {
    const kw = (highlightKeyword || '').trim();
    if (!kw || kw.length > 40) return null;
    let re = HIGHLIGHT_REGEX_CACHE.get(kw);
    if (!re) {
      if (HIGHLIGHT_REGEX_CACHE.size >= 64) {
        HIGHLIGHT_REGEX_CACHE.clear();
      }
      re = new RegExp(`(${escapeRegex(kw)})`, 'gi');
      HIGHLIGHT_REGEX_CACHE.set(kw, re);
    }
    return re;
  }

  let _mathSentinelSeq = 0;

  function createMathSentinel(input) {
    let prefix;
    let rand;
    do {
      _mathSentinelSeq = (_mathSentinelSeq + 1) >>> 0;
      rand = Math.random().toString(36).slice(2, 10);
      prefix = `\uE000GKM${_mathSentinelSeq}_${rand}_`;
    } while (input.includes(prefix) || input.includes(rand));
    const escapedPrefix = escapeRegex(prefix);
    return {
      prefix,
      make(idx) {
        return `${prefix}${idx}\uE001`;
      },
      splitRe: new RegExp(`(${escapedPrefix}\\d+\\uE001)`, 'g'),
      matchRe: new RegExp(`^${escapedPrefix}(\\d+)\\uE001$`)
    };
  }

  function highlightAndEscapeText(text, kwRe) {
    if (!text) return '';
    if (!kwRe) return escapeHtml(text);
    const kwParts = text.split(kwRe);
    if (kwParts.length === 1) return escapeHtml(text);
    let out = '';
    for (let k = 0; k < kwParts.length; k++) {
      const seg = kwParts[k];
      if (!seg) continue;
      if ((k & 1) === 1) {
        out += `<mark class="search-hl">${escapeHtml(seg)}</mark>`;
      } else {
        out += escapeHtml(seg);
      }
    }
    return out;
  }

  function formatPlainTextSegment(part, kwRe) {
    if (!part) return '';
    if (!part.includes('____')) {
      return highlightAndEscapeText(part, kwRe);
    }
    const blankParts = part.split(BLANK_UNDERSCORE_SPLIT_RE);
    let out = '';
    for (let i = 0; i < blankParts.length; i++) {
      const bp = blankParts[i];
      if (!bp) continue;
      if (BLANK_UNDERSCORE_EXACT_RE.test(bp)) {
        out += '<span class="math-blank"></span>';
      } else {
        out += highlightAndEscapeText(bp, kwRe);
      }
    }
    return out;
  }

  /**
   * Formats a plain text chunk (outside HTML tags & outside math placeholders):
   * restores math placeholders in text nodes only, formats plain fill-in blanks,
   * highlights search keyword on raw text, and escapes HTML special chars.
   */
  function processPlainTextChunk(rawText, highlightKeyword, sentinel = null, mathBank = null) {
    const str = rawText === null || rawText === undefined ? '' : String(rawText);
    if (!str) return '';
    const kwRe = getHighlightRegex(highlightKeyword);
    if (!sentinel) {
      return formatPlainTextSegment(str, kwRe);
    }
    const parts = str.split(sentinel.splitRe);
    let out = '';
    for (let i = 0; i < parts.length; i++) {
      const part = parts[i];
      if (!part) continue;
      if (mathBank) {
        const m = sentinel.matchRe.exec(part);
        if (m) {
          const idx = Number(m[1]);
          if (mathBank[idx] !== undefined) out += mathBank[idx];
          continue;
        }
      }
      out += formatPlainTextSegment(part, kwRe);
    }
    return out;
  }

  // ====================================================================
  // 1C. HTML Allowlist Sanitizer & Master formatMathHtml() Pipeline
  // ====================================================================

  /**
   * DOM-based allowlist HTML sanitizer (used in browser environments via inert <template>).
   */
  function sanitizeHtmlViaDom(html, highlightKeyword, sentinel = null, mathBank = null) {
    const tpl = document.createElement('template');
    tpl.innerHTML = html;

    function walk(node) {
      if (node.nodeType === 3) {
        return processPlainTextChunk(node.nodeValue || '', highlightKeyword, sentinel, mathBank);
      }
      if (node.nodeType !== 1) return '';
      const tag = node.tagName.toLowerCase();
      if (DROP_CONTENT_TAGS.has(tag)) return '';

      let inner = '';
      if (!VOID_TAGS.has(tag)) {
        for (let c = node.firstChild; c; c = c.nextSibling) {
          inner += walk(c);
        }
      }

      if (!ALLOWED_TAGS.has(tag)) {
        return inner;
      }

      const safeAttrs = [];
      let hasValidSrc = false;
      if (node.attributes) {
        for (let k = 0; k < node.attributes.length; k++) {
          const attr = node.attributes[k];
          const formatted = sanitizeSingleAttr(tag, attr.name, attr.value);
          if (formatted) {
            safeAttrs.push(formatted);
            if (attr.name.toLowerCase() === 'src') hasValidSrc = true;
          }
        }
      }

      if (tag === 'img' && !hasValidSrc) return '';
      const attrStr = safeAttrs.length > 0 ? ' ' + safeAttrs.join(' ') : '';
      if (VOID_TAGS.has(tag)) {
        return `<${tag}${attrStr}>`;
      }
      return `<${tag}${attrStr}>${inner}</${tag}>`;
    }

    let out = '';
    for (let c = tpl.content.firstChild; c; c = c.nextSibling) {
      out += walk(c);
    }
    return out;
  }

  const RAWTEXT_DROP_TAGS = new Set(['script', 'style', 'textarea', 'title']);

  function isAsciiAlphaCode(c) {
    return (c >= 65 && c <= 90) || (c >= 97 && c <= 122);
  }

  function isAsciiAlnumCode(c) {
    return (c >= 65 && c <= 90) || (c >= 97 && c <= 122) || (c >= 48 && c <= 57);
  }

  function isTagBoundaryCode(c) {
    return c === 47 || c === 62 || c === 32 || c === 9 || c === 10 || c === 13 || c === 12;
  }

  function scanUnquotedTagEnd(s, start, n) {
    let j = start;
    let quote = 0;
    while (j < n) {
      const c = s.charCodeAt(j);
      if (quote) {
        if (c === quote) quote = 0;
      } else if (c === 34 || c === 39) {
        quote = c;
      } else if (c === 62) {
        return j;
      }
      j++;
    }
    return -1;
  }

  function formatSafeOpenTag(tag, rawAttrs) {
    const safeAttrs = [];
    let hasValidSrc = false;
    ATTR_PARSE_RE.lastIndex = 0;
    let am;
    while ((am = ATTR_PARSE_RE.exec(rawAttrs)) !== null) {
      const aName = am[1];
      const aVal = am[2] !== undefined ? am[2] : (am[3] !== undefined ? am[3] : (am[4] !== undefined ? am[4] : ''));
      const formatted = sanitizeSingleAttr(tag, aName, aVal);
      if (formatted) {
        safeAttrs.push(formatted);
        if (aName.toLowerCase() === 'src') hasValidSrc = true;
      }
    }
    if (tag === 'img' && !hasValidSrc) return '';
    const attrStr = safeAttrs.length > 0 ? ' ' + safeAttrs.join(' ') : '';
    return `<${tag}${attrStr}>`;
  }

  /**
   * Pure-JS allowlist HTML sanitizer (linear quote-aware scanner matching sanitizeHtmlViaDom).
   */
  function sanitizeHtmlPure(html, highlightKeyword, sentinel = null, mathBank = null) {
    const s = String(html || '');
    const n = s.length;
    let out = '';
    let i = 0;
    let textStart = 0;
    const dropStack = [];

    while (i < n) {
      const lt = s.indexOf('<', i);
      if (lt === -1) break;
      i = lt;

      const topDrop = dropStack.length > 0 ? dropStack[dropStack.length - 1] : null;
      if (topDrop && RAWTEXT_DROP_TAGS.has(topDrop)) {
        // Inside rawtext/RCDATA tags (<script>, <style>, <textarea>, <title>), only look for matching </tag
        if (s[i + 1] === '/') {
          let nameEnd = i + 2;
          while (nameEnd < n && isAsciiAlnumCode(s.charCodeAt(nameEnd))) nameEnd++;
          const closeTag = s.slice(i + 2, nameEnd).toLowerCase();
          if (closeTag === topDrop && (nameEnd >= n || isTagBoundaryCode(s.charCodeAt(nameEnd)))) {
            const endGt = scanUnquotedTagEnd(s, nameEnd, n);
            dropStack.pop();
            i = endGt !== -1 ? endGt + 1 : n;
            textStart = i;
            continue;
          }
        }
        i++;
        continue;
      }

      // HTML comments <!-- ... --> or <!-- ... --!> (outside rawtext tags)
      if (s.startsWith('<!--', i)) {
        if (dropStack.length === 0 && i > textStart) {
          out += processPlainTextChunk(s.slice(textStart, i), highlightKeyword, sentinel, mathBank);
        }
        const endStd = s.indexOf('-->', i + 2);
        const endBang = s.indexOf('--!>', i + 2);
        let nextIdx = n;
        if (endStd !== -1 && (endBang === -1 || endStd <= endBang)) {
          nextIdx = endStd + 3;
        } else if (endBang !== -1) {
          nextIdx = endBang + 4;
        }
        i = nextIdx;
        textStart = i;
        continue;
      }

      const next = s[i + 1] || '';
      // Declarations / processing instructions <!...> or <?...>
      if (next === '!' || next === '?') {
        if (dropStack.length === 0 && i > textStart) {
          out += processPlainTextChunk(s.slice(textStart, i), highlightKeyword, sentinel, mathBank);
        }
        const gt = s.indexOf('>', i + 2);
        i = gt === -1 ? n : gt + 1;
        textStart = i;
        continue;
      }

      const isClose = next === '/';
      const nameStart = isClose ? i + 2 : i + 1;
      if (nameStart >= n || !isAsciiAlphaCode(s.charCodeAt(nameStart))) {
        i++;
        continue;
      }

      let nameEnd = nameStart + 1;
      while (nameEnd < n && isAsciiAlnumCode(s.charCodeAt(nameEnd))) nameEnd++;
      if (nameEnd < n && !isTagBoundaryCode(s.charCodeAt(nameEnd))) {
        i++;
        continue;
      }

      const j = scanUnquotedTagEnd(s, nameEnd, n);
      if (j === -1) {
        // Unclosed '<tag...' without closing '>' -> treat as plain text
        i++;
        continue;
      }

      const tag = s.slice(nameStart, nameEnd).toLowerCase();
      const rawAttrs = s.slice(nameEnd, j);

      if (dropStack.length > 0) {
        if (isClose) {
          const idx = dropStack.lastIndexOf(tag);
          if (idx !== -1) dropStack.length = idx;
        } else if (DROP_CONTENT_TAGS.has(tag) && tag !== 'embed') {
          dropStack.push(tag);
        }
        i = j + 1;
        textStart = i;
        continue;
      }

      if (i > textStart) {
        out += processPlainTextChunk(s.slice(textStart, i), highlightKeyword, sentinel, mathBank);
      }
      i = j + 1;
      textStart = i;

      if (!isClose && DROP_CONTENT_TAGS.has(tag)) {
        if (tag !== 'embed') dropStack.push(tag);
        continue;
      }
      if ((isClose && DROP_CONTENT_TAGS.has(tag)) || !ALLOWED_TAGS.has(tag)) {
        continue;
      }
      if (isClose) {
        if (!VOID_TAGS.has(tag)) out += `</${tag}>`;
        continue;
      }
      out += formatSafeOpenTag(tag, rawAttrs);
    }

    if (dropStack.length === 0 && textStart < n) {
      out += processPlainTextChunk(s.slice(textStart), highlightKeyword, sentinel, mathBank);
    }
    return out;
  }

  function sanitizeHtmlFragment(html, highlightKeyword, sentinel = null, mathBank = null) {
    const s = html === null || html === undefined ? '' : String(html);
    if (!s) return '';
    if (typeof document !== 'undefined' && typeof document.createElement === 'function') {
      if (!s.includes('<') && !s.includes('&') && !s.includes('\r') && !s.includes('\0')) {
        return processPlainTextChunk(s, highlightKeyword, sentinel, mathBank);
      }
      return sanitizeHtmlViaDom(s, highlightKeyword, sentinel, mathBank);
    }
    if (!s.includes('<')) {
      return processPlainTextChunk(s, highlightKeyword, sentinel, mathBank);
    }
    return sanitizeHtmlPure(s, highlightKeyword, sentinel, mathBank);
  }

  function formatMathToken(val) {
    const m = val.includes('__') ? val.replace(MATH_BLANK_RE, '\\underline{\\hspace{2.5em}}') : val;
    return MATH_ESCAPE_CHECK_RE.test(m) ? m.replace(MATH_ESCAPE_GLOBAL_RE, replaceHtmlEscapeChar) : m;
  }

  /**
   * Master safe math + HTML formatter:
   * 1) Tokenizes math delimiters FIRST and unconditionally escapes &, <, > inside math
   *    (fixing all 264 DB questions / 476 <b/<p/<i inequalities!).
   * 2) Uses a zero-sentinel direct fast-path when non-math text contains no HTML tags/entities,
   *    otherwise sanitizes non-math HTML strictly with allowlisted tags/attributes (blocking XSS),
   *    restoring escaped math tokens inside text nodes only.
   */
  function formatMathHtml(text, highlightKeyword = '') {
    if (text === null || text === undefined || text === '') return '';
    let s = String(text);

    // Remove math delimiters erroneously wrapping block <div> or <table> elements
    if (s.includes('<')) {
      if (s.includes('\\(')) s = s.replace(UNWRAP_BLOCK_PAREN_RE, '$1');
      if (s.includes('\\[')) s = s.replace(UNWRAP_BLOCK_BRACKET_RE, '$1');
    }

    // Fast path: no math delimiters ($, \(, \[)
    if (!s.includes('$') && !s.includes('\\(') && !s.includes('\\[')) {
      const normalized = s.includes('\\quad') ? s.replace(QUAD_PARENS_TEXT_RE, '（　　）') : s;
      return sanitizeHtmlFragment(normalized, highlightKeyword, null, null);
    }

    // Step 1: Tokenize math delimiters FIRST (before choice-parentheses normalization)
    const rawTokens = tokenizeMathSegments(s);
    const tokens = [];

    for (let t = 0; t < rawTokens.length; t++) {
      const tok = rawTokens[t];
      if (
        tok.type === 'math' &&
        PURE_QUAD_MATH_RE.test(tok.value) &&
        tokens.length > 0 &&
        tokens[tokens.length - 1].type === 'text' &&
        TRAILING_OPEN_PAREN_RE.test(tokens[tokens.length - 1].value) &&
        t + 1 < rawTokens.length &&
        rawTokens[t + 1].type === 'text' &&
        LEADING_CLOSE_PAREN_RE.test(rawTokens[t + 1].value)
      ) {
        tokens[tokens.length - 1].value =
          tokens[tokens.length - 1].value.replace(TRAILING_OPEN_PAREN_RE, '') + '（　　）';
        const rest = rawTokens[t + 1].value.replace(LEADING_CLOSE_PAREN_RE, '');
        if (rest) {
          tokens[tokens.length - 1].value += rest;
        }
        t++;
        continue;
      }
      if (tok.type === 'text' && tokens.length > 0 && tokens[tokens.length - 1].type === 'text') {
        tokens[tokens.length - 1].value += tok.value;
      } else {
        tokens.push(tok);
      }
    }

    const useDomSanitizer = typeof document !== 'undefined' && typeof document.createElement === 'function';
    let needsHtmlSanitize = false;
    for (let t = 0; t < tokens.length; t++) {
      const tok = tokens[t];
      if (tok.type === 'text') {
        const v = tok.value.includes('\\quad')
          ? tok.value.replace(QUAD_PARENS_TEXT_RE, '（　　）')
          : tok.value;
        tok.value = v;
        if (!needsHtmlSanitize) {
          if (v.includes('<') || (useDomSanitizer && (v.includes('&') || v.includes('\r') || v.includes('\0')))) {
            needsHtmlSanitize = true;
          }
        }
      }
    }

    // Fast path: non-math text contains no HTML tags/entities -> bypass sentinel + HTML parser
    if (!needsHtmlSanitize) {
      const kwRe = getHighlightRegex(highlightKeyword);
      let out = '';
      for (let t = 0; t < tokens.length; t++) {
        const tok = tokens[t];
        out += tok.type === 'math'
          ? formatMathToken(tok.value)
          : formatPlainTextSegment(tok.value, kwRe);
      }
      return out;
    }

    const sentinel = createMathSentinel(s);
    const mathBank = [];
    let nonMathWithPlaceholders = '';

    for (let t = 0; t < tokens.length; t++) {
      const tok = tokens[t];
      if (tok.type === 'math') {
        const idx = mathBank.length;
        mathBank.push(formatMathToken(tok.value));
        nonMathWithPlaceholders += sentinel.make(idx);
      } else {
        nonMathWithPlaceholders += tok.value;
      }
    }

    // Step 2: Strict allowlist HTML sanitization on non-math portions (restores math tokens in text nodes only)
    return sanitizeHtmlFragment(nonMathWithPlaceholders, highlightKeyword, sentinel, mathBank);
  }

  // Expose pure sanitizer helpers on global (works in Browser, Node vm, ESM & CJS)
  const sanitizerExports = {
    formatMathHtml,
    sanitizeHtmlFragment,
    sanitizeHtmlPure,
    tokenizeMathSegments,
    escapeHtml
  };
  if (global && typeof global === 'object') {
    global.formatMathHtml = formatMathHtml;
    global.GaokaoMathSanitizer = sanitizerExports;
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = sanitizerExports;
  }

  // Stop here when required inside Node.js without DOM
  if (typeof document === 'undefined' || typeof window === 'undefined') {
    return;
  }

  // ====================================================================
  // 2. Application State & Constants
  // ====================================================================

  const DEFAULT_PROVINCES = [
    '全国', '北京', '上海', '天津', '重庆', '江苏', '浙江', '山东', '广东',
    '湖北', '湖南', '四川', '陕西', '福建', '安徽', '江西', '辽宁', '河南',
    '河北', '黑龙江', '吉林', '山西', '云南', '贵州', '广西', '甘肃', '青海',
    '宁夏', '新疆', '内蒙古', '海南', '西藏'
  ];

  const DEFAULT_TRACKS = ['新高考', '文理同卷', '理科', '文科', '全国统考', '春考'];

  const DEFAULT_CATEGORIES = [
    '函数与导数', '三角函数与解三角形', '数列', '立体几何与空间向量',
    '平面解析几何', '概率与统计', '平面向量与复数', '集合与常用逻辑用语',
    '不等式', '初等代数与传统几何'
  ];

  const WRONG_REASONS = ['概念不清', '计算失误', '审题偏差', '思路受阻', '未分类'];

  const KATEX_OPTIONS = {
    delimiters: [
      { left: '$$', right: '$$', display: true },
      { left: '\\(', right: '\\)', display: false },
      { left: '\\[', right: '\\]', display: true },
      { left: '$', right: '$', display: false }
    ],
    macros: {
      '\\e': '\\mathrm{e}',
      '\\i': '\\mathrm{i}',
      '\\bs': '\\boldsymbol',
      '\\myarc': '\\overset{\\frown}{#1}',
      '\\R': '\\mathbb{R}',
      '\\Z': '\\mathbb{Z}',
      '\\N': '\\mathbb{N}'
    },
    throwOnError: false,
    ignoredTags: ['script', 'noscript', 'style', 'textarea', 'pre', 'code']
  };

  const state = {
    currentTab: 'papers',
    currentPage: 1,
    pageSize: 20,
    totalCount: 0,
    questions: [],
    papers: [],
    paperDecadeRange: null, // { min, max } or null
    catalog: null,
    currentReaderPaper: null,
    readerMode: 'teacher', // 'teacher' or 'student'
    basket: normalizeStoredList(safeStorageGet('gaokao_basket', [])),
    wrongbook: normalizeStoredWrongbook(safeStorageGet('gaokao_wrongbook', [])),
    composedPaper: null,
    composerSwapExcluded: {},
    paperViewMode: 'student', // 'student' or 'teacher'
    analyticsData: null,
    perspective: 'student',
    trendEra: 'all',
    trendMode: 'category', // 'category' | 'difficulty'
    currentAdaptorMother: null,
    currentStrategy: 'param',
    currentVariant: null,
    charts: {},
    controllers: {
      questions: null,
      papers: null,
      paperDetail: null,
      compose: null,
      quickJump: null,
      adaptor: null
    },
    requestSeq: {
      questions: 0,
      papers: 0,
      paperDetail: 0,
      compose: 0,
      quickJump: 0,
      adaptor: 0
    },
    composeGeneration: 0,
    swappingUids: new Set(),
    addingPapers: new Set(),
    quiz: {
      reader: createEmptyQuizState(7200),
      composer: createEmptyQuizState(7200)
    },
    dragSourceIdx: null,
    suppressHashSync: false
  };

  let _composerSlotSeq = 0;
  const composerSlotMap = new WeakMap();
  const wrongbookNoteTimers = new Map();

  function createEmptyQuizState(initialSeconds = 7200) {
    return {
      answers: {},
      graded: false,
      results: null,
      secondsLeft: initialSeconds,
      initialSeconds: initialSeconds,
      running: false,
      timerId: null
    };
  }

  function normalizeStoredList(list) {
    if (!Array.isArray(list)) return [];
    return list
      .filter(item => item && typeof item === 'object' && (typeof item.uid === 'string' || typeof item.uid === 'number') && String(item.uid).trim() !== '')
      .map(compressQuestionForStorage)
      .filter(item => item.uid);
  }

  function normalizeStoredWrongbook(list) {
    if (!Array.isArray(list)) return [];
    return list
      .filter(item => item && typeof item === 'object' && (typeof item.uid === 'string' || typeof item.uid === 'number') && String(item.uid).trim() !== '')
      .map(item => {
        const compressed = compressQuestionForStorage(item);
        if (!compressed.uid) return null;
        return {
          ...compressed,
          reason: WRONG_REASONS.includes(item.reason) ? item.reason : '未分类',
          note: typeof item.note === 'string' ? item.note.slice(0, 2000) : '',
          addedAt: (typeof item.addedAt === 'string' && item.addedAt.trim()) ? item.addedAt.trim().slice(0, 32) : new Date().toISOString().slice(0, 10)
        };
      })
      .filter(Boolean);
  }

  function compressQuestionForStorage(q) {
    if (!q || typeof q !== 'object') return {};
    const uid = (typeof q.uid === 'string' || typeof q.uid === 'number') ? String(q.uid).trim() : '';
    return {
      uid,
      paper_id: q.paper_id != null ? String(q.paper_id) : '',
      paper_name: (q.paper_name != null && String(q.paper_name).trim()) ? String(q.paper_name) : '高考数学真题',
      year: (typeof q.year === 'number' || typeof q.year === 'string') ? q.year : '',
      province: q.province != null ? String(q.province) : '',
      track: (q.track != null && String(q.track)) ? String(q.track) : '新高考',
      section: (q.section != null && String(q.section)) ? String(q.section) : '解答题',
      question_number: Number.isFinite(Number(q.question_number)) ? Number(q.question_number) : 0,
      score: Number.isFinite(Number(q.score)) && Number(q.score) > 0 ? Number(q.score) : 5,
      difficulty: (q.difficulty != null && String(q.difficulty)) ? String(q.difficulty) : '中档',
      category: (q.category != null && String(q.category))
        ? String(q.category)
        : ((q.primary_category != null && String(q.primary_category)) ? String(q.primary_category) : '函数与导数'),
      subtags: Array.isArray(q.subtags) ? q.subtags.slice(0, 8).map(t => String(t ?? '')).filter(Boolean) : [],
      body: q.body != null ? String(q.body) : '',
      options: Array.isArray(q.options) ? q.options.map(o => String(o ?? '')) : [],
      answer: q.answer != null ? String(q.answer) : '',
      solution: q.solution != null ? String(q.solution) : '',
      images: Array.isArray(q.images)
        ? q.images.filter(img => img && (typeof img === 'string' || (typeof img === 'object' && typeof img.path === 'string')))
        : [],
      is_variant: Boolean(q.is_variant)
    };
  }

  function persistBasket() {
    const compact = state.basket.map(compressQuestionForStorage);
    state.basket = compact;
    safeStorageSet('gaokao_basket', compact);
  }

  function persistWrongbook() {
    safeStorageSet('gaokao_wrongbook', state.wrongbook);
  }

  // ====================================================================
  // 3. Toast, Clipboard, Download, Theme, CDN Guard, Modals
  // ====================================================================

  function showToast(message, type = 'info', duration = 3200) {
    const container = document.getElementById('toast-container');
    if (!container) return;

    const palette = {
      success: 'bg-emerald-600 text-white border-emerald-500',
      error: 'bg-rose-600 text-white border-rose-500',
      warning: 'bg-amber-500 text-slate-950 border-amber-400',
      info: 'bg-slate-900 text-white border-slate-700'
    };
    const iconName = {
      success: 'check-circle-2',
      error: 'alert-circle',
      warning: 'alert-triangle',
      info: 'info'
    }[type] || 'info';

    const toast = document.createElement('div');
    toast.className = `toast-item flex items-center gap-2 px-3.5 py-2.5 rounded-xl border shadow-lg text-xs font-medium ${palette[type] || palette.info}`;
    toast.setAttribute('role', 'status');
    toast.innerHTML = `
      <i data-lucide="${iconName}" class="w-4 h-4 shrink-0"></i>
      <span class="flex-1 leading-snug">${escapeHtml(message)}</span>
    `;
    container.appendChild(toast);
    refreshIcons();

    const remove = () => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(6px)';
      toast.style.transition = 'opacity 0.2s ease, transform 0.2s ease';
      setTimeout(() => toast.remove(), 220);
    };
    setTimeout(remove, duration);
  }

  function refreshIcons() {
    if (window.lucide && typeof window.lucide.createIcons === 'function') {
      try {
        window.lucide.createIcons();
      } catch (err) {
        logDevDebug('lucide.createIcons failed', err);
      }
    }
  }

  function debounce(fn, delay = 250) {
    let timer = null;
    return function (...args) {
      if (timer) clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), delay);
    };
  }

  function fallbackCopyText(text) {
    try {
      const ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.top = '-9999px';
      ta.style.left = '-9999px';
      document.body.appendChild(ta);
      ta.select();
      const ok = document.execCommand('copy');
      ta.remove();
      return ok;
    } catch (err) {
      logDevDebug('fallbackCopyText failed', err);
      return false;
    }
  }

  function copyToClipboard(text, successMsg) {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      navigator.clipboard.writeText(text)
        .then(() => showToast(successMsg, 'success'))
        .catch((err) => {
          logDevDebug('navigator.clipboard.writeText failed, trying fallback', err);
          if (fallbackCopyText(text)) {
            showToast(successMsg, 'success');
          } else {
            showToast('复制失败：浏览器限制了剪贴板访问，请手动复制', 'error');
          }
        });
    } else if (fallbackCopyText(text)) {
      showToast(successMsg, 'success');
    } else {
      showToast('当前环境不支持自动复制，请手动选择复制', 'warning');
    }
  }

  function downloadTextFile(filename, text, mime = 'text/plain;charset=utf-8') {
    const safeName = String(filename || 'export.txt').replace(/[\\/:*?"<>|]/g, '_').slice(0, 120);
    const blob = new Blob([text], { type: mime });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = safeName;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function renderErrorBanner(containerId, message, retryAction) {
    const el = document.getElementById(containerId);
    if (!el) return;
    if (!message) {
      el.classList.add('hidden');
      el.innerHTML = '';
      return;
    }
    el.classList.remove('hidden');
    el.innerHTML = `
      <div class="bg-rose-50 border border-rose-200 text-rose-800 rounded-xl p-4 flex flex-wrap items-center justify-between gap-3 text-xs">
        <div class="flex items-center space-x-2">
          <i data-lucide="alert-circle" class="w-4 h-4 text-rose-600 shrink-0"></i>
          <span>${escapeHtml(message)}</span>
        </div>
        ${retryAction ? `<button type="button" data-action="${escapeAttr(retryAction)}" class="px-3 py-1.5 bg-rose-600 hover:bg-rose-700 text-white rounded-lg font-semibold shadow-sm">重试加载</button>` : ''}
      </div>
    `;
    refreshIcons();
  }

  function syncThemeIcons() {
    const isDark = document.documentElement.classList.contains('dark');
    const moon = document.getElementById('theme-icon-moon');
    const sun = document.getElementById('theme-icon-sun');
    if (moon) moon.classList.toggle('hidden', isDark);
    if (sun) sun.classList.toggle('hidden', !isDark);
  }

  function toggleTheme() {
    const isDark = document.documentElement.classList.toggle('dark');
    safeStorageSet('gaokao_theme', isDark ? 'dark' : 'light', { raw: true, silent: true });
    syncThemeIcons();
    showToast(isDark ? '已切换至深色护眼模式' : '已切换至浅色日间模式', 'info', 2000);
    // Re-render active analytics charts so axis/legend colors adapt cleanly
    if (state.analyticsData && state.currentTab === 'analytics') {
      destroyAllCharts();
      renderAnalyticsCharts(state.analyticsData);
    }
  }

  function checkCdnHealth() {
    const missing = [];
    if (typeof window.tailwind === 'undefined') missing.push('Tailwind CSS 样式引擎');
    if (typeof window.renderMathInElement === 'undefined') missing.push('KaTeX 公式引擎');
    if (typeof window.Chart === 'undefined') missing.push('Chart.js 图表库');
    if (missing.length > 0) {
      const banner = document.getElementById('cdn-fallback-banner');
      const txt = document.getElementById('cdn-fallback-text');
      if (banner && txt) {
        txt.textContent = `${missing.join('、')} CDN 资源加载受限，系统已自动切换至安全降级模式（题库检索与导出仍可正常使用）。`;
        banner.classList.remove('hidden');
        refreshIcons();
      }
    }
  }

  function syncBodyScrollLock() {
    const basketOpen = !document.getElementById('basket-drawer')?.classList.contains('hidden');
    const readerOpen = !document.getElementById('full-paper-modal')?.classList.contains('hidden');
    document.body.style.overflow = (basketOpen || readerOpen) ? 'hidden' : '';
  }

  // Render KaTeX safely
  function renderMath(targetEl) {
    if (!targetEl || typeof window.renderMathInElement !== 'function') return;
    try {
      window.renderMathInElement(targetEl, KATEX_OPTIONS);
    } catch (err) {
      console.warn('KaTeX render error:', err);
    }
  }

  // Case-insensitive image deduplication (fixes 12 duplicated option images)
  function getExtraImages(q) {
    if (!q || !Array.isArray(q.images) || q.images.length === 0) return [];
    const existing = (
      (q.body || '') + ' ' + (Array.isArray(q.options) ? q.options.join(' ') : '')
    ).toLowerCase();
    const seen = new Set();
    return q.images
      .map(img => (typeof img === 'string' ? { path: img } : img))
      .filter(img => {
        if (!img || !img.path) return false;
        const norm = String(img.path).replace(/^\/+/, '').toLowerCase();
        if (!norm || seen.has(norm)) return false;
        seen.add(norm);
        return !existing.includes(norm);
      });
  }

  function normalizeImgSrc(path) {
    const clean = String(path || '').trim();
    if (!clean) return '';
    if (clean.startsWith('https://')) return clean;
    const withSlash = clean.startsWith('/') ? clean : `/${clean}`;
    return isSafeImgSrc(withSlash) ? withSlash : '';
  }

  function renderExtraImagesHtml(q, {
    wrapCard = false,
    wrapperClass = 'flex flex-wrap justify-center gap-4 py-2',
    imgClass = 'max-h-48 object-contain rounded border border-slate-200 p-1 bg-white',
    alt = '题图',
    lazy = true
  } = {}) {
    const extraImages = getExtraImages(q);
    if (extraImages.length === 0) return '';
    const validSrcs = extraImages.map(img => normalizeImgSrc(img.path)).filter(Boolean);
    if (validSrcs.length === 0) return '';
    const loadingAttr = lazy ? ' loading="lazy"' : '';
    const imgs = validSrcs.map(src => {
      const imgTag = `<img src="${escapeAttr(src)}" alt="${escapeAttr(alt)}" class="${imgClass}"${loadingAttr}>`;
      return wrapCard
        ? `<div class="border border-slate-200 rounded-lg p-1 bg-white shadow-sm">${imgTag}</div>`
        : imgTag;
    }).join('');
    return `<div class="${wrapperClass}">${imgs}</div>`;
  }

  function renderAnswerTextHtml(answer, fallbackText = '详见解析', highlightKeyword = '') {
    return answer
      ? formatMathHtml(answer, highlightKeyword)
      : `<span class="font-sans font-normal text-xs text-amber-700">${escapeHtml(fallbackText)}</span>`;
  }

  function renderSolutionContent(solution, answer, highlightKeyword = '') {
    const trimmed = (solution || '').trim();
    const ansTrimmed = (answer || '').trim();
    const isTrivial = !trimmed || trimmed === '略' || trimmed === '详见推导步骤。' || trimmed === '详见解析' || (ansTrimmed && trimmed === ansTrimmed);

    if (isTrivial) {
      return `
        <div class="p-3 bg-amber-50/70 border border-amber-200/80 rounded-xl text-xs space-y-1">
          <div class="font-bold text-amber-900 flex items-center space-x-1.5">
            <i data-lucide="info" class="w-3.5 h-3.5 text-amber-700 shrink-0"></i>
            <span>【官方解析提示】真题原卷未附详细分步推导（标准参考答案已审校齐备）</span>
          </div>
          <p class="text-slate-600 text-[11px] leading-relaxed">本题库历年真题及解析汇编自官方卷与权威档案，经交叉验证校准；可点击「精编变式」查看结构化改编参数。</p>
        </div>
      `;
    }
    return `<div class="solution-text whitespace-pre-wrap leading-relaxed">${formatMathHtml(trimmed, highlightKeyword)}</div>`;
  }

  function getDifficultyBadge(diff) {
    if (diff === '基础') {
      return `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-emerald-100 text-emerald-800"><span class="w-1.5 h-1.5 rounded-full bg-emerald-500 mr-1"></span>基础</span>`;
    }
    if (diff === '压轴') {
      return `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-rose-100 text-rose-800"><span class="w-1.5 h-1.5 rounded-full bg-rose-500 mr-1"></span>压轴</span>`;
    }
    return `<span class="inline-flex items-center px-2 py-0.5 rounded-full text-xs font-medium bg-amber-100 text-amber-800"><span class="w-1.5 h-1.5 rounded-full bg-amber-500 mr-1"></span>中档</span>`;
  }

  // ====================================================================
  // 4. Initialization, Dynamic Catalog Hydration & URL Hash Deep Linking
  // ====================================================================

  document.addEventListener('DOMContentLoaded', async () => {
    syncThemeIcons();
    refreshIcons();
    setupGlobalDelegation();
    setupInputListeners();
    populateFallbackDropdowns();
    updateBasketUI();
    updateWrongbookBadges();

    await initCatalogAndStats();
    await handleHashRoute(true);

    // Check CDN availability once deferred scripts settle
    setTimeout(checkCdnHealth, 1200);
  });

  // Global capturing listener for broken images (zero inline onerror attributes!)
  document.addEventListener('error', (event) => {
    const target = event.target;
    if (!target || target.tagName !== 'IMG' || target.dataset.fallbackApplied === '1') return;
    target.dataset.fallbackApplied = '1';
    const placeholder = document.createElement('span');
    placeholder.className = 'img-broken-placeholder';
    placeholder.textContent = `⚠ 题图暂不可用 (${target.getAttribute('alt') || '附图'})`;
    target.replaceWith(placeholder);
  }, true);

  // Escape key closes active modal or drawer
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape') return;
    const reader = document.getElementById('full-paper-modal');
    if (reader && !reader.classList.contains('hidden')) {
      closeFullPaperModal();
      return;
    }
    const basket = document.getElementById('basket-drawer');
    if (basket && !basket.classList.contains('hidden')) {
      closeBasketDrawer();
    }
  });

  window.addEventListener('hashchange', () => {
    if (!state.suppressHashSync) {
      handleHashRoute(false);
    }
  });

  function updateUrlHash(hashStr) {
    try {
      state.suppressHashSync = true;
      const normalized = hashStr.startsWith('#') ? hashStr : `#${hashStr}`;
      if (window.location.hash !== normalized) {
        history.replaceState(null, '', normalized);
      }
    } catch (err) {
      logDevDebug('updateUrlHash history.replaceState failed', err);
    } finally {
      setTimeout(() => { state.suppressHashSync = false; }, 0);
    }
  }

  function safeDecodeURIComponent(str) {
    try {
      return decodeURIComponent(str);
    } catch (err) {
      logDevDebug('safeDecodeURIComponent ignored invalid URI sequence', err);
      return '';
    }
  }

  async function readJsonErrorBody(res) {
    try {
      const body = await res.json();
      return (body && typeof body === 'object') ? body : {};
    } catch (parseErr) {
      if (parseErr && parseErr.name === 'AbortError') throw parseErr;
      logDevDebug('Non-JSON response body during error handling', parseErr);
      return {};
    }
  }

  async function handleHashRoute(isInitialLoad) {
    const raw = (window.location.hash || '').replace(/^#/, '');
    if (raw.startsWith('paper=')) {
      const paperId = safeDecodeURIComponent(raw.slice('paper='.length));
      if (isInitialLoad) {
        switchTab('papers', false);
        filterPapersList();
      }
      if (paperId) {
        await openFullPaper(paperId, false);
        return;
      }
    } else if (raw.startsWith('question=')) {
      const uid = safeDecodeURIComponent(raw.slice('question='.length));
      switchTab('explorer', false);
      if (uid) {
        await focusQuestionByUid(uid);
        return;
      }
    } else if (raw.startsWith('tab=')) {
      const tabId = safeDecodeURIComponent(raw.slice('tab='.length));
      const valid = ['papers', 'explorer', 'analytics', 'composer', 'adaptor', 'wrongbook'];
      if (valid.includes(tabId)) {
        switchTab(tabId, false);
        if (isInitialLoad && tabId === 'explorer') triggerSearch(1);
        if (isInitialLoad && tabId === 'papers') filterPapersList();
        return;
      }
    }

    if (isInitialLoad) {
      switchTab('papers', false);
      filterPapersList();
      triggerSearch(1);
    }
  }

  async function focusQuestionByUid(uid) {
    try {
      const res = await fetch(`/api/question?uid=${encodeURIComponent(uid)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const q = await res.json();
      if (q && q.uid) {
        state.questions = [q];
        state.totalCount = 1;
        state.currentPage = 1;
        const kwEl = document.getElementById('filter-keyword');
        if (kwEl) kwEl.value = uid;
        const countEl = document.getElementById('result-total-count');
        if (countEl) countEl.textContent = '1';
        renderQuestionsList();
        renderPagination();
        toggleSolution(q.uid, true);
        showToast(`已定位真题 ${uid}`, 'info');
        return;
      }
    } catch (err) {
      console.warn('Direct question deep link fallback to search:', err);
    }
    const kwEl = document.getElementById('filter-keyword');
    if (kwEl) kwEl.value = uid;
    triggerSearch(1);
  }

  function populateFallbackDropdowns() {
    const years = [];
    for (let y = 2026; y >= 1952; y--) {
      if (y >= 1966 && y <= 1976) continue;
      years.push(y);
    }
    hydrateDropdownsFromMetadata({
      provinces: DEFAULT_PROVINCES,
      tracks: DEFAULT_TRACKS,
      categories: DEFAULT_CATEGORIES,
      years: years
    });
  }

  async function initCatalogAndStats() {
    const [catRes, statsRes] = await Promise.allSettled([
      fetch('/api/catalog').then(r => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`)))),
      fetch('/api/stats').then(r => (r.ok ? r.json() : Promise.reject(new Error(`HTTP ${r.status}`))))
    ]);

    if (catRes.status === 'fulfilled' && catRes.value && !catRes.value.error) {
      state.catalog = catRes.value;
      const meta = catRes.value.metadata || {};
      hydrateDropdownsFromMetadata(meta);
      hydrateHeaderBadges(meta, null);
    }

    if (statsRes.status === 'fulfilled' && statsRes.value && !statsRes.value.error) {
      state.analyticsData = statsRes.value;
      hydrateHeaderBadges(state.catalog ? state.catalog.metadata : null, statsRes.value.meta || null);
    }
  }

  function hydrateHeaderBadges(catMeta, statsMeta) {
    const totalQuestions = (statsMeta && statsMeta.total_questions) || (catMeta && catMeta.total_questions);
    const totalPapers = (statsMeta && statsMeta.total_papers) || (catMeta && catMeta.total_papers);
    const yearsRange = (catMeta && Array.isArray(catMeta.years_range) && catMeta.years_range.length === 2)
      ? catMeta.years_range
      : [1952, 2026];
    const spanYears = yearsRange[1] - yearsRange[0] + 1;

    const spanEl = document.getElementById('header-year-span');
    if (spanEl) spanEl.textContent = `${yearsRange[0]} - ${yearsRange[1]}`;

    const statsBadge = document.getElementById('header-stats-badge');
    if (statsBadge && totalQuestions) {
      statsBadge.textContent = `${spanYears}年真题·${Number(totalQuestions).toLocaleString()}题`;
    }

    const papersBadge = document.getElementById('header-papers-badge');
    if (papersBadge && totalPapers) {
      papersBadge.textContent = `${Number(totalPapers).toLocaleString()}套`;
    }

    const archiveHeading = document.getElementById('papers-archive-heading');
    if (archiveHeading) {
      archiveHeading.textContent = `历年高考数学全真套卷库 (${yearsRange[0]}-${yearsRange[1]})`;
    }

    const analyticsSpan = document.getElementById('analytics-span-label');
    if (analyticsSpan) {
      analyticsSpan.textContent = `${spanYears}年高考数学命题深度研判 · ${yearsRange[0]}-${yearsRange[1]}`;
    }
  }

  function hydrateDropdownsFromMetadata(meta) {
    if (!meta) return;

    // 1. Years
    let years = Array.isArray(meta.years) && meta.years.length > 0 ? [...meta.years].sort((a, b) => b - a) : null;
    if (!years) {
      years = [];
      const minY = (meta.years_range && meta.years_range[0]) || 1952;
      const maxY = (meta.years_range && meta.years_range[1]) || 2026;
      for (let y = maxY; y >= minY; y--) {
        if (y >= 1966 && y <= 1976) continue;
        years.push(y);
      }
    }
    const minYear = years[years.length - 1] || 1952;
    const maxYear = years[0] || 2026;

    function restoreSelectValue(sel, cur, fallback = '全部') {
      if (!sel) return;
      const hasOpt = Array.from(sel.options).some(o => o.value === cur);
      sel.value = hasOpt ? cur : fallback;
    }

    const paperYearSel = document.getElementById('paper-filter-year');
    const quickYearSel = document.getElementById('quick-jump-year');
    if (paperYearSel) {
      const cur = paperYearSel.value || '全部';
      paperYearSel.innerHTML = `<option value="全部">全部年份 (${minYear}-${maxYear})</option>` +
        years.map(y => `<option value="${y}">${y} 年</option>`).join('');
      restoreSelectValue(paperYearSel, cur, '全部');
    }
    if (quickYearSel) {
      const cur = quickYearSel.value || String(maxYear);
      quickYearSel.innerHTML = years.map(y => `<option value="${y}">${y} 年</option>`).join('');
      quickYearSel.value = years.includes(Number(cur)) ? cur : String(maxYear);
    }

    // 2. Provinces (All 32!)
    const provinces = Array.isArray(meta.provinces) && meta.provinces.length > 0 ? meta.provinces : DEFAULT_PROVINCES;
    const paperProvSel = document.getElementById('paper-filter-province');
    const expProvSel = document.getElementById('filter-province');
    const quickProvSel = document.getElementById('quick-jump-province');

    const provOptsAll = `<option value="全部">全部省份 (${provinces.length}省/全国)</option>` +
      provinces.map(p => `<option value="${escapeAttr(p)}">${escapeHtml(p === '全国' ? '全国卷 (I/II/甲/乙/新高考)' : p + '卷')}</option>`).join('');

    if (paperProvSel) {
      const cur = paperProvSel.value || '全部';
      paperProvSel.innerHTML = provOptsAll;
      if (provinces.includes(cur)) paperProvSel.value = cur;
    }
    if (expProvSel) {
      const cur = expProvSel.value || '全部';
      expProvSel.innerHTML = provOptsAll;
      if (provinces.includes(cur)) expProvSel.value = cur;
    }
    if (quickProvSel) {
      const cur = quickProvSel.value || '全国';
      quickProvSel.innerHTML = provinces.map(p => `<option value="${escapeAttr(p)}">${escapeHtml(p === '全国' ? '全国卷' : p + '卷')}</option>`).join('');
      if (provinces.includes(cur)) quickProvSel.value = cur;
    }

    // 3. Tracks (including 文理同卷!)
    const tracks = Array.isArray(meta.tracks) && meta.tracks.length > 0 ? meta.tracks : DEFAULT_TRACKS;
    const trackLabels = {
      '新高考': '新高考 (不分文理)',
      '文理同卷': '文理同卷',
      '理科': '理科数学',
      '文科': '文科数学',
      '全国统考': '历史统考卷',
      '春考': '春季高考'
    };
    const trackOpts = `<option value="全部">全部模式</option>` +
      tracks.map(t => `<option value="${escapeAttr(t)}">${escapeHtml(trackLabels[t] || t)}</option>`).join('');

    ['paper-filter-track', 'filter-track'].forEach(id => {
      const el = document.getElementById(id);
      if (el) {
        const cur = el.value || '全部';
        el.innerHTML = trackOpts;
        if (tracks.includes(cur)) el.value = cur;
      }
    });

    // 4. Categories (all DB categories!)
    const categories = Array.isArray(meta.categories) && meta.categories.length > 0 ? meta.categories : DEFAULT_CATEGORIES;
    const expCatSel = document.getElementById('filter-category');
    const wbCatSel = document.getElementById('wrongbook-filter-category');
    const drillCatSel = document.getElementById('composer-topic-category');

    const catOptsAll = `<option value="全部">全部知识域 (${categories.length}大模块)</option>` +
      categories.map(c => `<option value="${escapeAttr(c)}">${escapeHtml(c)}</option>`).join('');
    if (expCatSel) {
      const cur = expCatSel.value || '全部';
      expCatSel.innerHTML = catOptsAll;
      if (categories.includes(cur)) expCatSel.value = cur;
    }
    if (wbCatSel) {
      const cur = wbCatSel.value || '全部';
      wbCatSel.innerHTML = catOptsAll;
      if (categories.includes(cur)) wbCatSel.value = cur;
    }
    if (drillCatSel) {
      const cur = drillCatSel.value || categories[0];
      drillCatSel.innerHTML = categories.map(c => `<option value="${escapeAttr(c)}">${escapeHtml(c)}</option>`).join('');
      if (categories.includes(cur)) drillCatSel.value = cur;
    }

    // 5. Sections (include 选考 & 附加 & core canonical sections + extra DB sections)
    const secSel = document.getElementById('filter-section');
    if (secSel) {
      const cur = secSel.value || '全部';
      const baseOptions = [
        { val: '全部', label: '全部题型' },
        { val: '单选题', label: '单项选择题' },
        { val: '多选题', label: '多项选择题 (新高考特有)' },
        { val: '填空题', label: '填空题' },
        { val: '解答题', label: '解答题 / 大题' },
        { val: '选考', label: '选考题 / 选做题' },
        { val: '附加', label: '附加题' }
      ];
      const covered = new Set(['单选题', '多选题', '填空题', '解答题', '选考', '附加']);
      const extraSecs = Array.isArray(meta.sections)
        ? meta.sections.filter(s => s && !covered.has(s) && !s.includes('选考') && !s.includes('选做') && !s.includes('选作') && !s.includes('附加'))
        : [];
      const allSecOpts = [
        ...baseOptions,
        ...extraSecs.map(s => ({ val: s, label: s }))
      ];
      secSel.innerHTML = allSecOpts.map(o => `<option value="${escapeAttr(o.val)}">${escapeHtml(o.label)}</option>`).join('');
      restoreSelectValue(secSel, cur, '全部');
    }
  }

  // ====================================================================
  // 5. Centralized Event Delegation & Input Listeners (Zero inline onclick!)
  // ====================================================================

  // 5A. Focused Delegation Helpers & Input/Drag-and-Drop Wiring
  function resetPaperDecadeFilter() {
    state.paperDecadeRange = null;
    setActiveDecadeButton('all');
    const yearEl = document.getElementById('paper-filter-year');
    if (yearEl) yearEl.value = '全部';
    filterPapersList();
  }

  function handleWrongbookNoteChange(target) {
    const uid = target.dataset.uid;
    if (!uid) return;
    const prevTimer = wrongbookNoteTimers.get(uid);
    if (prevTimer) {
      clearTimeout(prevTimer);
      wrongbookNoteTimers.delete(uid);
    }
    updateWrongbookNote(uid, target.value);
  }

  function handleWrongbookNoteInput(target) {
    const uid = target.dataset.uid;
    if (!uid) return;
    const prevTimer = wrongbookNoteTimers.get(uid);
    if (prevTimer) clearTimeout(prevTimer);
    const val = target.value;
    wrongbookNoteTimers.set(uid, setTimeout(() => {
      wrongbookNoteTimers.delete(uid);
      updateWrongbookNote(uid, val);
    }, 300));
  }

  function setupComposerDragAndDrop() {
    const compList = document.getElementById('composed-questions-list');
    if (!compList) return;
    compList.addEventListener('dragstart', (e) => {
      const card = e.target.closest('.composer-draggable');
      if (!card) return;
      state.dragSourceIdx = Number(card.dataset.index);
      card.classList.add('dragging');
      if (e.dataTransfer) {
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', String(state.dragSourceIdx));
      }
    });
    compList.addEventListener('dragend', (e) => {
      const card = e.target.closest('.composer-draggable');
      if (card) card.classList.remove('dragging');
      compList.querySelectorAll('.drag-over').forEach(el => el.classList.remove('drag-over'));
      state.dragSourceIdx = null;
    });
    compList.addEventListener('dragover', (e) => {
      const card = e.target.closest('.composer-draggable');
      if (!card || state.dragSourceIdx === null) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
      compList.querySelectorAll('.drag-over').forEach(el => {
        if (el !== card) el.classList.remove('drag-over');
      });
      card.classList.add('drag-over');
    });
    compList.addEventListener('drop', (e) => {
      const card = e.target.closest('.composer-draggable');
      if (!card || state.dragSourceIdx === null) return;
      e.preventDefault();
      const targetIdx = Number(card.dataset.index);
      card.classList.remove('drag-over');
      reorderComposedQuestion(state.dragSourceIdx, targetIdx);
      state.dragSourceIdx = null;
    });
  }

  function setupInputListeners() {
    // Papers tab filters (debounced keyword)
    const debouncedPapers = debounce(() => filterPapersList(), 250);
    document.getElementById('paper-filter-keyword')?.addEventListener('input', debouncedPapers);
    document.getElementById('paper-filter-year')?.addEventListener('change', () => {
      state.paperDecadeRange = null;
      const yVal = document.getElementById('paper-filter-year')?.value;
      setActiveDecadeButton(yVal === '2026' ? '2026' : (yVal === '全部' ? 'all' : ''));
      filterPapersList();
    });
    document.getElementById('paper-filter-province')?.addEventListener('change', () => filterPapersList());
    document.getElementById('paper-filter-track')?.addEventListener('change', () => filterPapersList());

    // Explorer tab filters (debounced keyword + instant select changes)
    const debouncedSearch = debounce(() => triggerSearch(1), 250);
    const kwInput = document.getElementById('filter-keyword');
    if (kwInput) {
      kwInput.addEventListener('input', debouncedSearch);
      kwInput.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') triggerSearch(1);
      });
    }
    ['filter-province', 'filter-track', 'filter-section', 'filter-category', 'filter-difficulty', 'filter-has-image', 'filter-sort', 'filter-year-min', 'filter-year-max'].forEach(id => {
      document.getElementById(id)?.addEventListener('change', () => triggerSearch(1));
    });

    // Analytics provincial selector
    document.getElementById('provincial-selector')?.addEventListener('change', () => renderProvincialProfile());

    // Adaptor live editing & enter key
    ['edit-variant-body', 'edit-variant-answer', 'edit-variant-solution'].forEach(id => {
      document.getElementById(id)?.addEventListener('input', () => updateVariantPreviewFromEdit());
    });
    document.getElementById('adaptor-custom-uid')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') loadCustomUidAdaptation();
    });

    // Wrongbook filters & JSON import
    const debouncedWb = debounce(() => renderWrongbook(), 200);
    document.getElementById('wrongbook-filter-keyword')?.addEventListener('input', debouncedWb);
    document.getElementById('wrongbook-filter-category')?.addEventListener('change', () => renderWrongbook());
    document.getElementById('wrongbook-filter-reason')?.addEventListener('change', () => renderWrongbook());
    document.getElementById('wrongbook-import-input')?.addEventListener('change', handleWrongbookImportFile);

    setupComposerDragAndDrop();
  }

  // 5B. Declarative Event Delegation Dispatch Maps
  const CLICK_ACTION_HANDLERS = {
    // Navigation & Global
    'switch-tab': (el) => switchTab(el.dataset.tab, true),
    'toggle-theme': () => toggleTheme(),
    'dismiss-cdn-banner': () => document.getElementById('cdn-fallback-banner')?.classList.add('hidden'),
    'open-basket': () => openBasketDrawer(),
    'close-basket': () => closeBasketDrawer(),
    'clear-basket': () => clearBasket(),
    'compose-from-basket': () => proceedToComposeFromBasket(),
    'remove-basket': (el) => removeFromBasket(el.dataset.uid),

    // Papers Archive
    'paper-decade-reset': () => resetPaperDecadeFilter(),
    'paper-year-quick': (el) => setPaperYearQuick(Number(el.dataset.year)),
    'paper-decade-quick': (el) => setPaperDecadeQuick(Number(el.dataset.min), Number(el.dataset.max), el.dataset.decadeKey),
    'open-paper': (el) => openFullPaper(el.dataset.paperId, true),
    'add-paper-basket': (el) => addEntirePaperToBasket(el.dataset.paperId),
    'share-paper': (el) => sharePaperLink(el.dataset.paperId),
    'retry-papers': () => filterPapersList(),

    // Explorer
    'quick-jump': () => handleQuickJump(),
    'trigger-search': () => triggerSearch(1),
    'reset-filters': () => resetFilters(),
    'year-preset': (el) => setYearPreset(Number(el.dataset.min), Number(el.dataset.max)),
    'goto-page': (el) => { if (!el.disabled) triggerSearch(Number(el.dataset.page)); },
    'toggle-solution': (el) => toggleSolution(el.dataset.uid),
    'open-adaptor': (el) => openAdaptorForQuestion(el.dataset.uid),
    'copy-q-latex': (el) => copyQuestionLatex(el.dataset.uid),
    'copy-q-markdown': (el) => copyQuestionMarkdown(el.dataset.uid),
    'share-question': (el) => shareQuestionLink(el.dataset.uid),
    'toggle-basket': (el) => toggleBasket(el.dataset.uid),
    'toggle-wrongbook': (el) => toggleWrongbookByUid(el.dataset.uid, el.dataset.source || 'explorer'),
    'retry-questions': () => triggerSearch(state.currentPage),

    // Analytics
    'set-perspective': (el) => setAnalyticsPerspective(el.dataset.role),
    'trend-era': (el) => setTrendEra(el.dataset.era),
    'trend-mode': (el) => setTrendMode(el.dataset.mode),
    'jump-province': (el) => jumpToProvincePapers(el.dataset.province),
    'retry-analytics': () => loadAnalytics(true),

    // Composer
    'smart-compose': (el) => smartCompose(el.dataset.preset),
    'compose-topic-drill': () => composeTopicDrill(),
    'paper-view-mode': (el) => setPaperViewMode(el.dataset.mode),
    'edit-paper-title': () => promptEditPaperTitle(),
    'print-paper': () => printPaper(),
    'export-paper-latex': () => exportPaperLatex(),
    'export-paper-markdown': () => exportPaperMarkdown(),
    'composer-move-up': (el) => reorderComposedQuestion(Number(el.dataset.index), Number(el.dataset.index) - 1),
    'composer-move-down': (el) => reorderComposedQuestion(Number(el.dataset.index), Number(el.dataset.index) + 1),
    'composer-swap': (el) => swapComposedQuestion(Number(el.dataset.index)),
    'composer-remove': (el) => removeComposedQuestion(Number(el.dataset.index)),

    // Interactive Student Quiz & Timer (Reader + Composer)
    'select-option': (el) => handleQuizOptionClick(el.dataset.context, el.dataset.uid, el.dataset.letter),
    'timer-toggle': (el) => toggleQuizTimer(el.dataset.context),
    'timer-reset': (el) => resetQuizTimer(el.dataset.context),
    'grade-quiz': (el) => gradeQuiz(el.dataset.context),
    'reset-quiz': (el) => resetQuizAttempt(el.dataset.context),
    'add-quiz-wrongs': (el) => addQuizWrongsToWrongbook(el.dataset.context),

    // Adaptor
    'load-curated': (el) => loadCuratedAdaptation(Number(el.dataset.index)),
    'load-custom-uid': () => loadCustomUidAdaptation(),
    'select-strategy': (el) => selectAdaptationStrategy(el.dataset.strategy),
    'copy-orig-latex': () => copyOrigLatex(),
    'copy-variant-latex': () => copyVariantLatex(),
    'copy-variant-markdown': () => copyVariantMarkdown(),
    'print-variant-comparison': () => printMotherVariantComparison(),
    'add-variant-to-basket': () => addCurrentVariantToBasket(),

    // Full Paper Reader Modal
    'toggle-reader-mode': () => toggleReaderMode(),
    'share-reader-paper': () => {
      if (state.currentReaderPaper?.paper?.paper_id) {
        sharePaperLink(state.currentReaderPaper.paper.paper_id);
      }
    },
    'add-reader-paper-basket': () => addCurrentReaderPaperToBasket(),
    'print-reader-paper': () => printReaderPaper(),
    'export-reader-latex': () => exportReaderPaperLatex(),
    'export-reader-markdown': () => exportReaderPaperMarkdown(),
    'close-reader': () => closeFullPaperModal(),
    'toggle-reader-single-basket': (el) => toggleSingleBasketItem(el.dataset.uid),

    // Wrongbook
    'compose-from-wrongbook': () => composeFromWrongbook(),
    'export-wrongbook': () => exportWrongbookJson(),
    'trigger-import-wrongbook': () => document.getElementById('wrongbook-import-input')?.click(),
    'remove-wrongbook': (el) => removeWrongbookItem(el.dataset.uid),
    'toggle-wb-solution': (el) => toggleWrongbookSolution(el.dataset.uid)
  };

  const CHANGE_ACTION_HANDLERS = {
    'composer-score-change': (target) => updateComposedQuestionScore(Number(target.dataset.index), target.value),
    'wrongbook-reason': (target) => updateWrongbookReason(target.dataset.uid, target.value),
    'wrongbook-note': (target) => handleWrongbookNoteChange(target)
  };

  const INPUT_ACTION_HANDLERS = {
    'wrongbook-note': (target) => handleWrongbookNoteInput(target)
  };

  function setupGlobalDelegation() {
    document.addEventListener('click', (e) => {
      const el = e.target && typeof e.target.closest === 'function' ? e.target.closest('[data-action]') : null;
      if (!el) return;
      const action = el.dataset?.action;
      if (action && Object.prototype.hasOwnProperty.call(CLICK_ACTION_HANDLERS, action)) {
        CLICK_ACTION_HANDLERS[action](el, e);
      }
    });

    document.addEventListener('change', (e) => {
      const target = e.target;
      const action = target?.dataset?.action;
      if (action && Object.prototype.hasOwnProperty.call(CHANGE_ACTION_HANDLERS, action)) {
        CHANGE_ACTION_HANDLERS[action](target, e);
      }
    });

    document.addEventListener('input', (e) => {
      const target = e.target;
      const action = target?.dataset?.action;
      if (action && Object.prototype.hasOwnProperty.call(INPUT_ACTION_HANDLERS, action)) {
        INPUT_ACTION_HANDLERS[action](target, e);
      }
    });
  }

  // ====================================================================
  // 6. Tab Navigation
  // ====================================================================

  function switchTab(tabId, syncHash = true) {
    state.currentTab = tabId;
    const tabs = ['papers', 'explorer', 'analytics', 'composer', 'adaptor', 'wrongbook'];

    tabs.forEach(t => {
      const sec = document.getElementById(`tab-${t}`);
      const desktopBtn = document.getElementById(`nav-btn-${t}`);
      const mobileBtn = document.querySelector(`[data-mobile-nav="${t}"]`);
      const isActive = (t === tabId);

      if (sec) sec.classList.toggle('hidden', !isActive);
      [desktopBtn, mobileBtn].forEach(btn => {
        if (!btn) return;
        btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
        if (isActive) {
          btn.classList.add('active', 'text-blue-600', 'bg-blue-50');
          btn.classList.remove('text-slate-600', 'hover:bg-slate-100');
        } else {
          btn.classList.remove('active', 'text-blue-600', 'bg-blue-50');
          btn.classList.add('text-slate-600', 'hover:bg-slate-100');
        }
      });
    });

    if (syncHash) {
      updateUrlHash(`tab=${tabId}`);
    }

    if (tabId === 'papers' && (!state.papers || state.papers.length === 0)) {
      filterPapersList();
    }
    if (tabId === 'analytics') {
      if (!state.analyticsData) {
        loadAnalytics(false);
      } else {
        renderPerspectiveContent();
        renderAnalyticsCharts(state.analyticsData);
      }
    }
    if (tabId === 'composer' && state.basket.length > 0 && (!state.composedPaper || state.composedPaper.preset === 'custom_basket')) {
      proceedToComposeFromBasket(false);
    }
    if (tabId === 'adaptor' && !state.currentAdaptorMother) {
      // Phase 2 fix: never show a blank Adaptor workspace on direct entry!
      loadCuratedAdaptation(0);
    }
    if (tabId === 'wrongbook') {
      renderWrongbook();
    }

    refreshIcons();
  }

  // ====================================================================
  // 7. Explorer: Question Search, Highlighting, Sort & Pagination
  // ====================================================================

  function setYearPreset(min, max) {
    const minEl = document.getElementById('filter-year-min');
    const maxEl = document.getElementById('filter-year-max');
    if (minEl) minEl.value = min;
    if (maxEl) maxEl.value = max;
    triggerSearch(1);
  }

  function resetFilters() {
    const setVal = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
    setVal('filter-keyword', '');
    setVal('filter-year-min', 1952);
    setVal('filter-year-max', 2026);
    setVal('filter-province', '全部');
    setVal('filter-track', '全部');
    setVal('filter-section', '全部');
    setVal('filter-category', '全部');
    setVal('filter-difficulty', '全部');
    setVal('filter-sort', 'year_desc');
    const hasImg = document.getElementById('filter-has-image');
    if (hasImg) hasImg.checked = false;
    triggerSearch(1);
  }

  async function triggerSearch(page = 1) {
    state.currentPage = Math.max(1, page);
    const reqId = ++state.requestSeq.questions;

    if (state.controllers.questions) {
      state.controllers.questions.abort();
    }
    const controller = new AbortController();
    state.controllers.questions = controller;

    const spinner = document.getElementById('loading-spinner');
    if (spinner) spinner.classList.remove('hidden');
    renderErrorBanner('explorer-error-banner', '');

    const rawYearMin = parseInt(document.getElementById('filter-year-min')?.value, 10);
    const rawYearMax = parseInt(document.getElementById('filter-year-max')?.value, 10);
    const yearMin = Number.isFinite(rawYearMin) ? Math.max(1952, Math.min(2026, rawYearMin)) : 1952;
    const yearMax = Number.isFinite(rawYearMax) ? Math.max(1952, Math.min(2026, rawYearMax)) : 2026;
    const province = document.getElementById('filter-province')?.value || '全部';
    const track = document.getElementById('filter-track')?.value || '全部';
    const section = document.getElementById('filter-section')?.value || '全部';
    const category = document.getElementById('filter-category')?.value || '全部';
    const difficulty = document.getElementById('filter-difficulty')?.value || '全部';
    const hasImage = document.getElementById('filter-has-image')?.checked ? '1' : '';
    const keyword = (document.getElementById('filter-keyword')?.value || '').trim();
    const sort = document.getElementById('filter-sort')?.value || 'year_desc';

    const rangeDisplay = document.getElementById('year-range-display');
    if (rangeDisplay) rangeDisplay.textContent = `${yearMin} - ${yearMax}`;

    const params = new URLSearchParams({
      year_min: yearMin,
      year_max: yearMax,
      province,
      track,
      section,
      category,
      difficulty,
      has_image: hasImage,
      keyword,
      sort,
      limit: state.pageSize,
      offset: (state.currentPage - 1) * state.pageSize
    });

    try {
      const res = await fetch(`/api/questions?${params.toString()}`, { signal: controller.signal });
      if (!res.ok) {
        const errBody = await readJsonErrorBody(res);
        throw new Error(errBody.error || `题库查询服务异常 (HTTP ${res.status})`);
      }
      const data = await res.json();
      if (reqId !== state.requestSeq.questions) return;

      state.totalCount = Number(data.total) || 0;
      state.questions = Array.isArray(data.questions) ? data.questions : [];

      const countEl = document.getElementById('result-total-count');
      if (countEl) countEl.textContent = state.totalCount.toLocaleString();
      renderQuestionsList();
      renderPagination();
    } catch (err) {
      if (err.name === 'AbortError' || controller.signal.aborted || reqId !== state.requestSeq.questions) return;
      console.error('Failed to query questions:', err);
      renderErrorBanner('explorer-error-banner', `试题检索失败：${err.message}`, 'retry-questions');
    } finally {
      if (reqId === state.requestSeq.questions && spinner) {
        spinner.classList.add('hidden');
      }
    }
  }

  function renderQuestionOptionsHtml(q, highlightKeyword = '') {
    if (!Array.isArray(q.options) || q.options.length === 0) return '';
    return `
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2.5 pt-3">
        ${q.options.map((opt, oIdx) => {
          const letter = String.fromCharCode(65 + oIdx);
          return `
            <div class="option-tile flex items-start space-x-2 p-2.5 bg-slate-50 border border-slate-200/90 rounded-xl text-xs">
              <span class="w-5 h-5 rounded-full bg-slate-200/80 font-bold flex items-center justify-center text-slate-700 shrink-0 font-mono">${letter}</span>
              <span class="flex-1 font-serif pt-0.5">${formatMathHtml(opt, highlightKeyword)}</span>
            </div>
          `;
        }).join('')}
      </div>
    `;
  }

  function renderQuestionCard(q, highlightKw = '') {
    const uidAttr = escapeAttr(q.uid);
    const inBasket = state.basket.some(b => b.uid === q.uid);
    const inWb = state.wrongbook.some(w => w.uid === q.uid);
    const diffBadge = getDifficultyBadge(q.difficulty);
    const optionsHtml = renderQuestionOptionsHtml(q, highlightKw);
    const imagesHtml = renderExtraImagesHtml(q, {
      wrapCard: true,
      wrapperClass: 'flex flex-wrap gap-4 py-3 justify-center items-center',
      imgClass: 'max-h-48 max-w-full object-contain rounded'
    });

    const tagsHtml = (q.subtags || []).map(t => `<span class="bg-blue-50 text-blue-700 px-2 py-0.5 rounded text-[11px] font-medium">${escapeHtml(t)}</span>`).join(' ');
    const methodsHtml = (q.methods || []).map(m => `<span class="bg-purple-50 text-purple-700 px-2 py-0.5 rounded text-[11px] font-medium">${escapeHtml(m)}</span>`).join(' ');

    return `
      <article class="bg-white rounded-2xl border border-slate-200/90 hover:border-blue-300 p-4 sm:p-5 shadow-sm transition-all space-y-3 relative group" id="qcard-${uidAttr}">
        <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2.5 text-xs">
          <div class="flex flex-wrap items-center gap-1.5">
            <span class="font-mono font-bold text-slate-900 bg-slate-100 px-2 py-0.5 rounded">${escapeHtml(q.uid)}</span>
            <span class="bg-blue-100/80 text-blue-900 px-2 py-0.5 rounded font-semibold">${escapeHtml(q.paper_name)}</span>
            <span class="bg-slate-100 text-slate-600 px-2 py-0.5 rounded">${escapeHtml(q.track)}</span>
            <span class="bg-slate-100 text-slate-600 px-2 py-0.5 rounded font-medium">${escapeHtml(q.section)}</span>
            <span class="text-slate-400 font-mono">第 ${escapeHtml(q.question_number)} 题</span>
          </div>
          <div class="flex items-center space-x-2">
            <span class="text-slate-500 font-mono font-semibold">${escapeHtml(q.score || 5)}分</span>
            ${diffBadge}
          </div>
        </div>

        <div class="question-body whitespace-pre-wrap font-serif text-slate-800 leading-relaxed text-sm">${formatMathHtml(q.body, highlightKw)}</div>

        ${optionsHtml}
        ${imagesHtml}

        <div class="flex flex-wrap items-center gap-1.5 pt-1">
          <span class="text-slate-400 text-[11px]">知识模块:</span>
          <span class="bg-indigo-50 text-indigo-700 font-semibold px-2 py-0.5 rounded text-[11px]">${escapeHtml(q.category || q.primary_category || '')}</span>
          ${tagsHtml}
          ${methodsHtml}
        </div>

        <div id="solution-drawer-${uidAttr}" class="hidden border-t border-slate-100 pt-3 space-y-2.5">
          <div class="bg-amber-50/80 border border-amber-200/90 rounded-xl p-3 flex items-start space-x-2 text-xs">
            <span class="font-bold text-amber-900 shrink-0">【参考答案】</span>
            <span class="font-mono font-extrabold text-amber-800 text-sm">${renderAnswerTextHtml(q.answer, '详见以下解答步骤与得分点', highlightKw)}</span>
          </div>
          <div class="bg-slate-50 rounded-xl p-4 border border-slate-200/80 text-xs text-slate-800 font-serif leading-relaxed space-y-2">
            <div class="font-bold text-slate-900 text-xs flex items-center space-x-1.5">
              <i data-lucide="check-circle-2" class="w-4 h-4 text-emerald-600"></i>
              <span>【官方/权威详尽推导与解析】</span>
            </div>
            ${renderSolutionContent(q.solution, q.answer, highlightKw)}
          </div>
        </div>

        <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-100 text-xs">
          <div class="flex flex-wrap items-center gap-1.5 sm:gap-2">
            <button type="button" data-action="toggle-solution" data-uid="${uidAttr}" id="btn-sol-${uidAttr}" class="px-3 py-1.5 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg font-medium flex items-center space-x-1 transition-all">
              <i data-lucide="eye" class="w-3.5 h-3.5"></i>
              <span>查看详解</span>
            </button>
            <button type="button" data-action="open-adaptor" data-uid="${uidAttr}" class="px-2.5 py-1.5 bg-indigo-50 hover:bg-indigo-100 text-indigo-700 rounded-lg font-medium flex items-center space-x-1 transition-all">
              <i data-lucide="wand-2" class="w-3.5 h-3.5"></i>
              <span>精编变式</span>
            </button>
            <button type="button" data-action="toggle-wrongbook" data-uid="${uidAttr}" data-source="explorer" class="px-2.5 py-1.5 rounded-lg font-medium flex items-center space-x-1 transition-all ${inWb ? 'bg-rose-100 text-rose-700 border border-rose-300' : 'bg-slate-50 hover:bg-rose-50 text-slate-600 hover:text-rose-700 border border-slate-200'}">
              <i data-lucide="${inWb ? 'bookmark-check' : 'bookmark-plus'}" class="w-3.5 h-3.5"></i>
              <span>${inWb ? '已在错题本' : '收错题本'}</span>
            </button>
          </div>

          <div class="flex flex-wrap items-center gap-1.5">
            <button type="button" data-action="share-question" data-uid="${uidAttr}" aria-label="复制本题分享链接" title="复制本题分享链接" class="px-2 py-1 text-slate-500 hover:text-blue-600 hover:bg-slate-100 rounded text-[11px] flex items-center space-x-1">
              <i data-lucide="share-2" class="w-3 h-3"></i>
              <span>分享</span>
            </button>
            <button type="button" data-action="copy-q-latex" data-uid="${uidAttr}" class="px-2 py-1 text-slate-500 hover:text-slate-800 hover:bg-slate-100 rounded text-[11px]" title="复制纯净 LaTeX">LaTeX</button>
            <button type="button" data-action="copy-q-markdown" data-uid="${uidAttr}" class="px-2 py-1 text-slate-500 hover:text-slate-800 hover:bg-slate-100 rounded text-[11px]" title="复制纯净 Markdown">MD</button>
            <button type="button" data-action="toggle-basket" data-uid="${uidAttr}" id="btn-basket-${uidAttr}"
                    class="px-3 py-1.5 rounded-lg font-semibold flex items-center space-x-1.5 transition-all shadow-sm ${inBasket ? 'bg-emerald-600 text-white hover:bg-emerald-700' : 'bg-blue-600 hover:bg-blue-700 text-white'}">
              <i data-lucide="${inBasket ? 'check' : 'plus'}" class="w-3.5 h-3.5"></i>
              <span>${inBasket ? '已在试卷篮' : '加入试卷'}</span>
            </button>
          </div>
        </div>
      </article>
    `;
  }

  function renderQuestionsList() {
    const container = document.getElementById('questions-container');
    if (!container) return;

    const highlightKw = (document.getElementById('filter-keyword')?.value || '').trim();

    if (state.questions.length === 0) {
      container.innerHTML = `
        <div class="bg-white rounded-2xl border border-slate-200 p-12 text-center text-slate-400 space-y-2">
          <i data-lucide="search-x" class="w-12 h-12 mx-auto stroke-1"></i>
          <div class="text-sm font-semibold text-slate-600">未找到符合当前条件的试题</div>
          <p class="text-xs">请尝试放宽年份区间、重置知识点或清空关键词搜索。</p>
        </div>
      `;
      refreshIcons();
      return;
    }

    container.innerHTML = state.questions.map(q => renderQuestionCard(q, highlightKw)).join('');
    renderMath(container);
    refreshIcons();
  }

  function toggleSolution(uid, forceOpen = false) {
    const drawer = document.getElementById(`solution-drawer-${uid}`);
    const btn = document.getElementById(`btn-sol-${uid}`);
    if (!drawer) return;
    const shouldOpen = forceOpen || drawer.classList.contains('hidden');
    if (shouldOpen) {
      drawer.classList.remove('hidden');
      renderMath(drawer);
      if (btn) btn.innerHTML = `<i data-lucide="eye-off" class="w-3.5 h-3.5 inline"></i> <span>收起详解</span>`;
    } else {
      drawer.classList.add('hidden');
      if (btn) btn.innerHTML = `<i data-lucide="eye" class="w-3.5 h-3.5 inline"></i> <span>查看详解</span>`;
    }
    refreshIcons();
  }

  function renderPagination() {
    const container = document.getElementById('pagination-container');
    if (!container) return;

    const totalPages = Math.ceil(state.totalCount / state.pageSize);
    if (totalPages <= 1) {
      container.innerHTML = '';
      return;
    }

    const p = state.currentPage;
    const baseBtn = 'px-3 py-1.5 border border-slate-200 bg-white rounded-lg text-xs font-medium hover:bg-slate-50 transition-all';
    const disabledCls = ' opacity-40 cursor-not-allowed';

    // Fixed Phase 2 bug: single merged class attribute on disabled buttons!
    container.innerHTML = `
      <button type="button" data-action="goto-page" data-page="1" ${p === 1 ? 'disabled' : ''} class="${baseBtn}${p === 1 ? disabledCls : ''}">首页</button>
      <button type="button" data-action="goto-page" data-page="${p - 1}" ${p === 1 ? 'disabled' : ''} class="${baseBtn}${p === 1 ? disabledCls : ''}">上一页</button>
      <span class="px-4 py-1.5 text-xs font-mono font-semibold text-slate-700">第 ${p} / ${totalPages} 页</span>
      <button type="button" data-action="goto-page" data-page="${p + 1}" ${p === totalPages ? 'disabled' : ''} class="${baseBtn}${p === totalPages ? disabledCls : ''}">下一页</button>
      <button type="button" data-action="goto-page" data-page="${totalPages}" ${p === totalPages ? 'disabled' : ''} class="${baseBtn}${p === totalPages ? disabledCls : ''}">末页</button>
    `;
  }

  function sharePaperLink(paperId) {
    const url = `${window.location.origin}${window.location.pathname}#paper=${encodeURIComponent(paperId)}`;
    copyToClipboard(url, '整卷分享链接已复制到剪贴板！');
  }

  function shareQuestionLink(uid) {
    const url = `${window.location.origin}${window.location.pathname}#question=${encodeURIComponent(uid)}`;
    copyToClipboard(url, `试题 [${uid}] 分享链接已复制到剪贴板！`);
  }

  // ====================================================================
  // 8. Basket Management
  // ====================================================================

  function toggleBasket(uid) {
    const existingIdx = state.basket.findIndex(b => b.uid === uid);
    const qObj = state.questions.find(q => q.uid === uid);

    if (existingIdx >= 0) {
      state.basket.splice(existingIdx, 1);
      showToast(`试题 [${uid}] 已移出试卷篮`, 'info', 2000);
    } else if (qObj) {
      state.basket.push(compressQuestionForStorage(qObj));
      showToast(`试题 [${uid}] 已加入试卷篮`, 'success', 2000);
    }

    persistBasket();
    updateBasketUI();
    renderQuestionsList();
  }

  function updateBasketUI() {
    const count = state.basket.length;
    const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
    setTxt('basket-count', count);
    setTxt('basket-badge-top', count);
    setTxt('drawer-basket-count', count);
    setTxt('drawer-total-count', count);

    const totalScore = state.basket.reduce((acc, q) => acc + (Number(q.score) || 5), 0);
    setTxt('drawer-total-score', totalScore);

    renderBasketDrawerItems();
  }

  function openBasketDrawer() {
    document.getElementById('basket-drawer')?.classList.remove('hidden');
    syncBodyScrollLock();
    refreshIcons();
  }

  function closeBasketDrawer() {
    document.getElementById('basket-drawer')?.classList.add('hidden');
    syncBodyScrollLock();
  }

  function clearBasket() {
    state.basket = [];
    persistBasket();
    updateBasketUI();
    renderQuestionsList();
    showToast('试卷篮已清空', 'info');
  }

  function renderBasketDrawerItems() {
    const container = document.getElementById('basket-items-list');
    if (!container) return;

    if (state.basket.length === 0) {
      container.innerHTML = `
        <div class="text-center py-12 text-slate-400 text-xs">
          <i data-lucide="shopping-cart" class="w-8 h-8 mx-auto stroke-1 mb-2"></i>
          <span>试卷篮还是空的</span>
        </div>
      `;
      refreshIcons();
      return;
    }

    container.innerHTML = state.basket.map((q, idx) => {
      const uidAttr = escapeAttr(q.uid);
      const previewSource = (q.body || '').replace(/<div[\s\S]*?<\/div>/gi, '[图表] ').replace(/<img[^>]*>/gi, '[图] ');
      const cleanPreview = formatMathHtml(previewSource);
      return `
        <div class="border border-slate-200 rounded-xl p-3 bg-white shadow-sm space-y-1.5 text-xs">
          <div class="flex items-center justify-between gap-2">
            <span class="font-mono font-bold text-blue-600 truncate">${idx + 1}. ${escapeHtml(q.uid)}</span>
            <button type="button" data-action="remove-basket" data-uid="${uidAttr}" aria-label="从试卷篮移除 ${uidAttr}" class="text-rose-500 hover:text-rose-700 p-1 rounded">
              <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
            </button>
          </div>
          <div class="text-slate-600 line-clamp-2 font-serif">${cleanPreview}</div>
          <div class="flex items-center justify-between text-[11px] text-slate-400">
            <span class="truncate mr-2">${escapeHtml(q.paper_name)} · ${escapeHtml(q.section)}</span>
            <span class="font-bold text-slate-700 shrink-0">${escapeHtml(q.score || 5)}分</span>
          </div>
        </div>
      `;
    }).join('');

    renderMath(container);
    refreshIcons();
  }

  function removeFromBasket(uid) {
    state.basket = state.basket.filter(b => b.uid !== uid);
    persistBasket();
    updateBasketUI();
    renderQuestionsList();
  }

  // ====================================================================
  // 9. Professional Paper Composer (DnD, Inline Score, Swap, 5 Presets)
  // ====================================================================

  function sectionSortKey(sec) {
    const s = String(sec || '');
    if (s.includes('单选') || s === '选择题') return 1;
    if (s.includes('多选')) return 2;
    if (s.includes('填空')) return 3;
    if (s.includes('解答')) return 4;
    if (s.includes('选考') || s.includes('选做') || s.includes('选作')) return 5;
    if (s.includes('附加')) return 6;
    return 7;
  }

  function proceedToComposeFromBasket(shouldSwitchTab = true) {
    closeBasketDrawer();
    if (shouldSwitchTab && state.currentTab !== 'composer') {
      switchTab('composer', true);
    }
    if (state.basket.length === 0) return;

    const sortedBasket = [...state.basket].sort((a, b) => {
      const oa = sectionSortKey(a.section);
      const ob = sectionSortKey(b.section);
      if (oa !== ob) return oa - ob;
      if ((a.section || '') !== (b.section || '')) return String(a.section || '').localeCompare(String(b.section || ''));
      return (Number(a.question_number) || 0) - (Number(b.question_number) || 0);
    });

    buildAndLoadComposedPaper({
      paper_title: '自定义高考模拟训练数学试卷',
      preset: 'custom_basket',
      time_minutes: 120,
      questions: sortedBasket
    });
  }

  function buildAndLoadComposedPaper({ paper_title, preset, time_minutes, questions }) {
    const safeQs = (questions || []).map((q, idx) => ({
      ...q,
      score: Number(q.score) || 5,
      exam_index: idx + 1
    }));
    const totalScore = safeQs.reduce((acc, q) => acc + (Number(q.score) || 5), 0);
    const diffs = { '基础': 0, '中档': 0, '压轴': 0 };
    safeQs.forEach(q => {
      const d = q.difficulty || '中档';
      diffs[d] = (diffs[d] || 0) + 1;
    });

    state.composeGeneration++;
    state.swappingUids.clear();
    state.composedPaper = {
      paper_title: paper_title || '2026年普通高等学校招生全国统一考试数学模拟试卷',
      preset: preset || 'custom',
      time_minutes: time_minutes || (preset === 'timed_objective' ? 40 : 120),
      total_questions: safeQs.length,
      total_score: totalScore,
      difficulty_distribution: diffs,
      questions: safeQs
    };
    state.composerSwapExcluded = {};
    resetQuizAttempt('composer', false, (state.composedPaper.time_minutes || 120) * 60);
    renderComposedPaper();
  }

  function recomputeComposedPaperMeta() {
    const p = state.composedPaper;
    if (!p || !Array.isArray(p.questions)) return;
    p.total_questions = p.questions.length;
    p.total_score = p.questions.reduce((acc, q) => acc + (Number(q.score) || 5), 0);
    const diffs = { '基础': 0, '中档': 0, '压轴': 0 };
    p.questions.forEach((q, idx) => {
      q.exam_index = idx + 1;
      const d = q.difficulty || '中档';
      diffs[d] = (diffs[d] || 0) + 1;
    });
    p.difficulty_distribution = diffs;
    updateComposerStatsUI();
  }

  function updateComposerStatsUI() {
    const p = state.composedPaper;
    if (!p) return;

    const titleEl = document.getElementById('paper-title-display');
    if (titleEl) titleEl.textContent = p.paper_title;
    const countEl = document.getElementById('paper-q-count');
    if (countEl) countEl.textContent = p.total_questions;
    const scoreEl = document.getElementById('paper-total-score');
    if (scoreEl) scoreEl.textContent = p.total_score;

    const targetBadge = document.getElementById('paper-score-target-badge');
    if (targetBadge) {
      const target = p.preset === 'timed_objective' ? 73 : 150;
      if (p.total_score === target) {
        targetBadge.className = 'px-2 py-0.5 rounded-full text-[11px] font-bold bg-emerald-100 text-emerald-800';
        targetBadge.textContent = `达标 ${target}/${target} 分 ✓`;
      } else if (p.total_score < target) {
        targetBadge.className = 'px-2 py-0.5 rounded-full text-[11px] font-bold bg-amber-100 text-amber-800';
        targetBadge.textContent = `距 ${target} 分差 ${target - p.total_score} 分`;
      } else {
        targetBadge.className = 'px-2 py-0.5 rounded-full text-[11px] font-bold bg-rose-100 text-rose-800';
        targetBadge.textContent = `超出 ${target} 分 +${p.total_score - target} 分`;
      }
    }

    const d = p.difficulty_distribution || {};
    const ratioEl = document.getElementById('paper-diff-ratio');
    if (ratioEl) {
      ratioEl.textContent = `难度配比：基础 ${d['基础'] || 0} / 中档 ${d['中档'] || 0} / 压轴 ${d['压轴'] || 0}`;
    }

    // Dynamic print header metadata (fixes audit #11 hardcoded 150分/新高考国家标准卷!)
    const presetLabels = {
      new_gaokao_standard: '新高考 19 题标准卷',
      timed_objective: '小题限时训练卷',
      high_order_focus: '压轴大题专题突破卷',
      full_paper: '官方历年全真套卷',
      topic_drill: '微专题靶向突破卷',
      wrongbook_review: '个人错题巩固训练卷',
      custom_basket: '自定义自由组卷'
    };
    const modeLabel = state.paperViewMode === 'teacher' ? '教师解析版' : '学生模考版';
    const timeEl = document.getElementById('paper-meta-time');
    if (timeEl) timeEl.textContent = `考试时间：${p.time_minutes || 120} 分钟`;
    const metaScoreEl = document.getElementById('paper-meta-score');
    if (metaScoreEl) metaScoreEl.textContent = `试卷满分：${p.total_score} 分`;
    const metaModeEl = document.getElementById('paper-meta-mode');
    if (metaModeEl) metaModeEl.textContent = `命题模式：${presetLabels[p.preset] || '智能组卷'}（${modeLabel}）`;
  }

  async function smartCompose(preset = 'new_gaokao_standard', extraPayload = {}) {
    const reqId = ++state.requestSeq.compose;
    if (state.controllers.compose) {
      state.controllers.compose.abort();
    }
    const controller = new AbortController();
    state.controllers.compose = controller;

    renderErrorBanner('composer-error-banner', '');
    const titleDefaults = {
      new_gaokao_standard: '2026年新高考数学全真模拟标准卷（19题制）',
      timed_objective: '新高考数学小题限时训练卷（40分钟）',
      high_order_focus: '高考数学压轴大题专题突破卷',
      full_paper: '2026年普通高等学校招生全国统一考试数学卷（全国I卷）'
    };
    const payload = {
      preset,
      paper_title: extraPayload.paper_title || titleDefaults[preset] || undefined,
      ...(preset === 'full_paper' ? { paper_id: 'P-2026-national_paper_1', year: 2026 } : {}),
      ...extraPayload
    };

    try {
      showToast('正在从题库智能抽题并校验分值结构...', 'info', 1800);
      const res = await fetch('/api/compose', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
        signal: controller.signal
      });
      const data = await readJsonErrorBody(res);
      if (reqId !== state.requestSeq.compose) return;
      if (!res.ok || !Array.isArray(data.questions)) {
        throw new Error(data.error || `智能组卷服务异常 (HTTP ${res.status})`);
      }

      buildAndLoadComposedPaper({
        paper_title: data.paper_title || payload.paper_title || '高考数学模拟试卷',
        preset: preset,
        time_minutes: preset === 'timed_objective' ? 40 : 120,
        questions: data.questions
      });
      showToast(`已生成【${state.composedPaper.paper_title}】（${state.composedPaper.total_questions}题 / ${state.composedPaper.total_score}分）`, 'success');
    } catch (err) {
      if (err.name === 'AbortError' || controller.signal.aborted || reqId !== state.requestSeq.compose) return;
      console.error('Smart compose error:', err);
      renderErrorBanner('composer-error-banner', `智能组卷失败：${err.message}`, '');
      showToast(`智能组卷失败：${err.message}`, 'error');
    }
  }

  function composeTopicDrill() {
    const category = document.getElementById('composer-topic-category')?.value || '函数与导数';
    const count = Number(document.getElementById('composer-topic-count')?.value) || 8;
    smartCompose('topic_drill', {
      category,
      count,
      paper_title: `高考数学【${category}】微专题突破训练卷（${count}题）`
    });
  }

  function promptEditPaperTitle() {
    if (!state.composedPaper) {
      showToast('请先生成或载入一套试卷', 'warning');
      return;
    }
    const titleEl = document.getElementById('paper-title-display');
    if (!titleEl) return;
    if (titleEl.querySelector('input')) return;

    const current = state.composedPaper.paper_title || '';
    titleEl.innerHTML = `
      <input id="inline-paper-title-input" type="text" value="${escapeAttr(current)}"
             class="no-print text-center text-lg sm:text-xl font-bold border-b-2 border-blue-500 bg-blue-50/40 px-3 py-1 rounded w-full max-w-xl focus:outline-none">
    `;
    const input = document.getElementById('inline-paper-title-input');
    if (!input) return;
    input.focus();
    input.select();

    let cancelled = false;
    let committed = false;
    const commit = () => {
      if (cancelled || committed) return;
      committed = true;
      const next = input.value.trim() || current;
      state.composedPaper.paper_title = next;
      titleEl.textContent = next;
      showToast('试卷标题已更新', 'success', 1800);
    };
    input.addEventListener('blur', commit);
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        input.blur();
      } else if (e.key === 'Escape') {
        cancelled = true;
        titleEl.textContent = current;
      }
    });
  }

  function formatComposerSectionHeading(run) {
    const cnNums = ['一', '二', '三', '四', '五', '六', '七', '八'];
    const cn = cnNums[run.orderIdx] || String(run.orderIdx + 1);
    const uniformScore = run.scores.size === 1 ? Array.from(run.scores)[0] : null;
    let ruleDesc = `本题共 ${run.count} 小题，共 ${run.totalScore} 分。`;
    if (run.section.includes('单选')) {
      ruleDesc = uniformScore
        ? `本题共 ${run.count} 小题，每小题 ${uniformScore} 分，共 ${run.totalScore} 分。在每小题给出的选项中，只有一项是符合题目要求的。`
        : `本题共 ${run.count} 小题，共 ${run.totalScore} 分。在每小题给出的选项中，只有一项是符合题目要求的。`;
    } else if (run.section.includes('多选')) {
      ruleDesc = uniformScore
        ? `本题共 ${run.count} 小题，每小题 ${uniformScore} 分，共 ${run.totalScore} 分。在每小题给出的选项中，有多项符合题目要求。全部选对的得 ${uniformScore} 分，部分选对的得部分分，有选错的得 0 分。`
        : `本题共 ${run.count} 小题，共 ${run.totalScore} 分。全部选对得满分，部分选对得部分分，有选错得 0 分。`;
    } else if (run.section.includes('填空')) {
      ruleDesc = uniformScore
        ? `本题共 ${run.count} 小题，每小题 ${uniformScore} 分，共 ${run.totalScore} 分。`
        : `本题共 ${run.count} 小题，共 ${run.totalScore} 分。`;
    } else if (run.section.includes('解答')) {
      ruleDesc = `本题共 ${run.count} 小题，共 ${run.totalScore} 分。解答应写出文字说明、证明过程或演算步骤。`;
    }
    return `${cn}、${run.section}：${ruleDesc}`;
  }

  function reorderComposedQuestion(fromIdx, toIdx) {
    const p = state.composedPaper;
    if (!p || !Array.isArray(p.questions)) return;
    if (!Number.isInteger(fromIdx) || !Number.isInteger(toIdx)) return;
    if (fromIdx < 0 || toIdx < 0 || fromIdx >= p.questions.length || toIdx >= p.questions.length || fromIdx === toIdx) return;

    const [moved] = p.questions.splice(fromIdx, 1);
    p.questions.splice(toIdx, 0, moved);
    recomputeComposedPaperMeta();
    renderComposedPaper();
    showToast(`已将第 ${fromIdx + 1} 题移动至第 ${toIdx + 1} 题`, 'info', 1800);
  }

  function updateComposedQuestionScore(idx, rawVal) {
    const p = state.composedPaper;
    if (!Number.isInteger(idx) || !p || !Array.isArray(p.questions) || !p.questions[idx]) return;
    const val = Math.max(1, Math.min(50, parseInt(rawVal, 10) || 5));
    const q = p.questions[idx];
    q.score = val;
    recomputeComposedPaperMeta();

    // Update DOM score input, question meta badge, and section headers in-place (preserving focus, scroll, and KaTeX)
    const container = document.getElementById('composed-questions-list');
    if (!container) return;
    const scoreInput = container.querySelector(`input[data-action="composer-score-change"][data-index="${idx}"]`);
    if (scoreInput && String(scoreInput.value) !== String(val)) {
      scoreInput.value = String(val);
    }
    const qMeta = container.querySelector(`[data-role="composer-q-meta"][data-index="${idx}"]`);
    if (qMeta) {
      qMeta.textContent = `(${val}分 · ${q.section || '试题'} · 来源: ${q.paper_name || ''})`;
    }
    const secRuns = computeContiguousSections(p.questions);
    container.querySelectorAll('.exam-section-header[data-section-start]').forEach(hdr => {
      const startIdx = Number(hdr.dataset.sectionStart);
      const run = secRuns.get(startIdx);
      if (!run) return;
      const textEl = hdr.firstElementChild;
      if (textEl) textEl.textContent = formatComposerSectionHeading(run);
    });
  }

  function removeComposedQuestion(idx) {
    const p = state.composedPaper;
    if (!Number.isInteger(idx) || !p || !Array.isArray(p.questions) || !p.questions[idx]) return;
    const removed = p.questions.splice(idx, 1)[0];
    recomputeComposedPaperMeta();
    renderComposedPaper();
    showToast(`已从当前卷面移除 ${removed.uid}`, 'info', 2000);
  }

  async function swapComposedQuestion(idx) {
    const p = state.composedPaper;
    if (!Number.isInteger(idx) || !p || !Array.isArray(p.questions) || !p.questions[idx]) return;
    const currentQ = p.questions[idx];
    const targetUid = currentQ.uid;
    if (!targetUid || state.swappingUids.has(targetUid)) return;

    const targetPaper = p;
    const targetGen = state.composeGeneration;
    let slotKey = composerSlotMap.get(currentQ);
    if (!slotKey) {
      slotKey = `slot_${++_composerSlotSeq}`;
      composerSlotMap.set(currentQ, slotKey);
    }
    if (!state.composerSwapExcluded[slotKey]) state.composerSwapExcluded[slotKey] = [];
    if (!state.composerSwapExcluded[slotKey].includes(targetUid)) {
      state.composerSwapExcluded[slotKey].push(targetUid);
    }

    const excludeSet = new Set([
      ...p.questions.map(q => q.uid),
      ...state.composerSwapExcluded[slotKey]
    ]);
    const excludeParam = Array.from(excludeSet).slice(0, 60).join(',');

    state.swappingUids.add(targetUid);
    try {
      const res = await fetch(`/api/question/similar?uid=${encodeURIComponent(targetUid)}&exclude=${encodeURIComponent(excludeParam)}`);
      const data = await readJsonErrorBody(res);
      if (!res.ok || !data.question) {
        throw new Error(data.error || '暂未找到更多同考点备选试题');
      }
      if (state.composedPaper !== targetPaper || state.composeGeneration !== targetGen) {
        return;
      }
      const liveIdx = targetPaper.questions.findIndex(q => q.uid === targetUid);
      if (liveIdx === -1) {
        return;
      }
      const liveQ = targetPaper.questions[liveIdx];
      const nextQ = {
        ...data.question,
        score: Number(liveQ.score) || Number(data.question.score) || 5,
        exam_index: liveIdx + 1
      };
      composerSlotMap.set(nextQ, slotKey);
      targetPaper.questions[liveIdx] = nextQ;
      // Clear any previous student answer for the replaced slot
      delete state.quiz.composer.answers[targetUid];
      recomputeComposedPaperMeta();
      renderComposedPaper();
      showToast(`第 ${liveIdx + 1} 题已更换为【${nextQ.paper_name} · ${nextQ.uid}】`, 'success');
    } catch (err) {
      if (state.composedPaper !== targetPaper || state.composeGeneration !== targetGen) return;
      console.warn('Swap question failed:', err);
      showToast(`换题失败：${err.message}`, 'warning');
    } finally {
      state.swappingUids.delete(targetUid);
    }
  }

  function setPaperViewMode(mode) {
    state.paperViewMode = mode;
    const btnStudent = document.getElementById('view-mode-student');
    const btnTeacher = document.getElementById('view-mode-teacher');

    if (btnStudent && btnTeacher) {
      if (mode === 'student') {
        btnStudent.className = 'px-2.5 py-1 rounded text-xs font-semibold bg-blue-600 text-white transition-all';
        btnTeacher.className = 'px-2.5 py-1 rounded text-xs font-semibold text-slate-600 hover:bg-slate-100 transition-all';
      } else {
        btnTeacher.className = 'px-2.5 py-1 rounded text-xs font-semibold bg-blue-600 text-white transition-all';
        btnStudent.className = 'px-2.5 py-1 rounded text-xs font-semibold text-slate-600 hover:bg-slate-100 transition-all';
      }
    }
    updateComposerStatsUI();
    renderComposedPaper();
  }

  /**
   * Computes contiguous section runs so non-adjacent reordered sections
   * NEVER emit inflated global counts or wrong per-question arithmetic!
   */
  function computeContiguousSections(questions) {
    const runs = [];
    for (let i = 0; i < questions.length; i++) {
      const sec = questions[i].section || '试题';
      const sc = Number(questions[i].score) || 5;
      const last = runs[runs.length - 1];
      if (last && last.section === sec) {
        last.count += 1;
        last.totalScore += sc;
        last.scores.add(sc);
      } else {
        runs.push({ startIndex: i, section: sec, count: 1, totalScore: sc, scores: new Set([sc]) });
      }
    }
    const byStart = new Map();
    runs.forEach((r, idx) => byStart.set(r.startIndex, { ...r, orderIdx: idx }));
    return byStart;
  }

  function isSubjectiveQuestion(q) {
    return Boolean(
      q &&
      q.section &&
      (q.section.includes('解答') || q.section.includes('综合') || q.section.includes('证明') || q.section.includes('作图') || q.section.includes('附加'))
    );
  }

  function renderStudentAnswerBlankHtml(q, isStudent, context = 'composer') {
    if (!isStudent || !isSubjectiveQuestion(q)) return '';
    if (context === 'reader') {
      return '<div class="student-answer-blank my-3 border border-slate-200 rounded p-2 text-slate-300 text-[10px] h-32 flex items-end justify-end font-sans">请在此处书写详细解答推导步骤</div>';
    }
    return '<div class="student-answer-blank my-3 border border-slate-200 rounded p-2 text-slate-300 text-[10px] h-28 flex items-end justify-end">请在此处书写解答步骤</div>';
  }

  function renderPaperAnswerSolutionBoxHtml(q, context, isStudent) {
    const qState = state.quiz[context];
    const gradedItem = qState?.graded ? qState.results?.perQuestion?.[q.uid] : null;
    if (isStudent && !gradedItem) return '';

    const gradeRibbon = gradedItem ? renderSingleQuestionGradeRibbon(gradedItem) : '';
    const catText = escapeHtml(q.category || q.primary_category || '');
    const diffText = escapeHtml(q.difficulty || '');

    if (context === 'reader') {
      const ansHtml = renderAnswerTextHtml(q.answer, '详见以下解答步骤');
      return `
        <div class="mt-3 p-4 bg-amber-50/80 border border-amber-200 rounded-xl text-xs space-y-1.5 font-serif text-slate-800">
          ${gradeRibbon}
          <div class="font-bold text-amber-900 flex flex-wrap items-center justify-between gap-2">
            <span>【参考答案】<span class="font-mono text-amber-800 text-sm ml-1">${ansHtml}</span></span>
            <span class="text-amber-700 font-sans text-[11px]">考查：${catText} · 难度：${diffText}</span>
          </div>
          <div class="pt-1 border-t border-amber-200/70">${renderSolutionContent(q.solution, q.answer)}</div>
        </div>
      `;
    }

    const ansHtml = renderAnswerTextHtml(q.answer, '详见以下解答推导');
    return `
      <div class="mt-3 p-3 bg-amber-50/70 border border-amber-200 rounded-lg text-xs space-y-1.5 font-serif text-slate-800">
        ${gradeRibbon}
        <div class="font-bold text-amber-900">【参考答案】<span class="font-mono text-amber-800">${ansHtml}</span> （考查模块：${catText} · 难度：${diffText}）</div>
        <div class="pt-1 border-t border-amber-200/60">${renderSolutionContent(q.solution, q.answer)}</div>
      </div>
    `;
  }

  function renderComposedPaper() {
    const container = document.getElementById('composed-questions-list');
    const quizBar = document.getElementById('composer-quiz-bar');
    if (!container) return;

    if (!state.composedPaper || !Array.isArray(state.composedPaper.questions) || state.composedPaper.questions.length === 0) {
      if (quizBar) quizBar.classList.add('hidden');
      container.innerHTML = `
        <div class="text-center py-12 text-slate-400">
          <i data-lucide="file-plus" class="w-10 h-10 mx-auto stroke-1 mb-2"></i>
          <p class="text-sm">试卷篮为空，请点击上方“新高考19题标准卷”、“小题限时练”或在“单题检索”中添加试题！</p>
        </div>
      `;
      refreshIcons();
      return;
    }

    updateComposerStatsUI();
    renderQuizControlBar('composer', state.composedPaper.questions, state.paperViewMode === 'student');

    const paper = state.composedPaper;
    const secRuns = computeContiguousSections(paper.questions);
    const totalQs = paper.questions.length;
    const isStudent = state.paperViewMode === 'student';

    let html = '';
    paper.questions.forEach((q, idx) => {
      const run = secRuns.get(idx);
      if (run) {
        html += `
          <div class="exam-section-header pt-4 pb-2 border-b-2 border-slate-800/80 mb-3" data-section-start="${idx}">
            <div class="font-bold text-slate-900 text-sm font-serif">${escapeHtml(formatComposerSectionHeading(run))}</div>
          </div>
        `;
      }

      const uidAttr = escapeAttr(q.uid);
      const inWb = state.wrongbook.some(w => w.uid === q.uid);
      const optionsHtml = renderPaperOptionsHtml(q, 'composer', isStudent);
      const imagesHtml = renderExtraImagesHtml(q, {
        wrapperClass: 'flex flex-wrap justify-center gap-3 py-2',
        imgClass: 'max-h-44 object-contain rounded border border-slate-200 p-1 bg-white'
      });
      const teacherBox = renderPaperAnswerSolutionBoxHtml(q, 'composer', isStudent);
      const studentBlank = renderStudentAnswerBlankHtml(q, isStudent, 'composer');

      html += `
        <div class="exam-problem-item composer-draggable ${isStudent ? 'student-item' : 'teacher-item'} space-y-2 pb-4 border-b border-slate-100 last:border-b-0 rounded-lg px-1" draggable="true" data-index="${idx}">
          <div class="exam-problem-header flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center space-x-2 font-bold text-slate-900 text-sm font-serif">
              <span class="no-print drag-handle text-slate-400 hover:text-blue-600" title="按住拖拽排序" aria-label="拖拽排序">
                <i data-lucide="grip-vertical" class="w-4 h-4"></i>
              </span>
              <span>${idx + 1}.</span>
              <span class="text-xs font-normal text-slate-500 font-sans" data-role="composer-q-meta" data-index="${idx}">(${escapeHtml(q.score || 5)}分 · ${escapeHtml(q.section || '试题')} · 来源: ${escapeHtml(q.paper_name)})</span>
            </div>

            <!-- Composer Power Controls (.no-print) -->
            <div class="no-print flex flex-wrap items-center gap-1.5 text-[11px] font-sans">
              <label class="inline-flex items-center space-x-1 bg-slate-50 border border-slate-200 rounded px-1.5 py-0.5 text-slate-600">
                <span>分值</span>
                <input type="number" min="1" max="50" value="${escapeAttr(q.score || 5)}" data-action="composer-score-change" data-index="${idx}" aria-label="修改第 ${idx + 1} 题分值" class="w-11 text-center font-mono font-bold text-blue-700 bg-white border border-slate-200 rounded px-1 py-0.5">
              </label>
              <button type="button" data-action="composer-move-up" data-index="${idx}" ${idx === 0 ? 'disabled' : ''} aria-label="上移第 ${idx + 1} 题" title="上移" class="p-1 rounded border border-slate-200 bg-white hover:bg-slate-100 text-slate-600 ${idx === 0 ? 'opacity-30 cursor-not-allowed' : ''}">
                <i data-lucide="arrow-up" class="w-3.5 h-3.5"></i>
              </button>
              <button type="button" data-action="composer-move-down" data-index="${idx}" ${idx === totalQs - 1 ? 'disabled' : ''} aria-label="下移第 ${idx + 1} 题" title="下移" class="p-1 rounded border border-slate-200 bg-white hover:bg-slate-100 text-slate-600 ${idx === totalQs - 1 ? 'opacity-30 cursor-not-allowed' : ''}">
                <i data-lucide="arrow-down" class="w-3.5 h-3.5"></i>
              </button>
              <button type="button" data-action="composer-swap" data-index="${idx}" title="同考点同难度换一题" class="px-2 py-1 rounded border border-indigo-200 bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-semibold flex items-center space-x-1">
                <i data-lucide="refresh-cw" class="w-3 h-3"></i>
                <span>换一题</span>
              </button>
              <button type="button" data-action="toggle-wrongbook" data-uid="${uidAttr}" data-source="composer" title="加入或移出错题本" class="px-2 py-1 rounded border ${inWb ? 'border-rose-300 bg-rose-50 text-rose-700' : 'border-slate-200 bg-white hover:bg-rose-50 text-slate-600'}">
                <i data-lucide="${inWb ? 'bookmark-check' : 'bookmark-plus'}" class="w-3 h-3 inline"></i>
              </button>
              <button type="button" data-action="composer-remove" data-index="${idx}" aria-label="移除第 ${idx + 1} 题" title="移除本题" class="p-1 rounded border border-rose-200 bg-white hover:bg-rose-50 text-rose-600">
                <i data-lucide="trash-2" class="w-3.5 h-3.5"></i>
              </button>
            </div>
          </div>

          <div class="question-body whitespace-pre-wrap text-sm font-serif text-slate-800 leading-relaxed">${formatMathHtml(q.body)}</div>
          ${optionsHtml}
          ${imagesHtml}
          ${studentBlank}
          ${teacherBox}
        </div>
      `;
    });

    container.innerHTML = html;
    renderMath(container);
    refreshIcons();
  }

  function printPaper() {
    window.print();
  }

  // ====================================================================
  // 10. Interactive Student Quiz Engine & 120-Min Countdown Timer (Phase 4)
  // ====================================================================

  function parseObjectiveAnswer(ansStr) {
    if (!ansStr) return null;
    let s = String(ansStr)
      .replace(/\\text\{([^}]*)\}/g, '$1')
      .replace(/\\mathrm\{([^}]*)\}/g, '$1')
      .replace(/\\\(|\\\)|\$|\\quad|\\,|\\;/g, '')
      .replace(/答案[：:]?|选|故选|[。.,，、\s()（）]/g, '')
      .toUpperCase();
    if (/^[A-H]{1,6}$/.test(s)) {
      return Array.from(new Set(s.split(''))).sort().join('');
    }
    return null;
  }

  function isMultiChoiceQuestion(q) {
    if (!q) return false;
    if ((q.section || '').includes('多选')) return true;
    const parsed = parseObjectiveAnswer(q.answer);
    return Boolean(parsed && parsed.length > 1);
  }

  function formatCountdown(totalSec) {
    const clamped = Math.max(0, Math.floor(totalSec));
    const h = Math.floor(clamped / 3600);
    const m = Math.floor((clamped % 3600) / 60);
    const s = clamped % 60;
    const pad = n => String(n).padStart(2, '0');
    return `${pad(h)}:${pad(m)}:${pad(s)}`;
  }

  function getContextQuestions(context) {
    if (context === 'reader') return state.currentReaderPaper?.questions || [];
    if (context === 'composer') return state.composedPaper?.questions || [];
    return [];
  }

  function renderPaperOptionsHtml(q, context, isStudent) {
    if (!Array.isArray(q.options) || q.options.length === 0) return '';
    const qState = state.quiz[context];
    const picked = qState.answers[q.uid] || [];
    const gradedItem = qState.graded ? qState.results?.perQuestion?.[q.uid] : null;
    const correctLetters = gradedItem ? gradedItem.correct.split('') : [];
    const isMulti = isMultiChoiceQuestion(q);
    const uidAttr = escapeAttr(q.uid);

    return `
      <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 pt-2 text-xs">
        ${q.options.map((opt, oIdx) => {
          const letter = String.fromCharCode(65 + oIdx);
          const isPicked = picked.includes(letter);
          let stateCls = 'bg-slate-50/70 border-slate-200/90';

          if (isStudent && gradedItem) {
            const isCorrectOpt = correctLetters.includes(letter);
            if (isPicked && isCorrectOpt) stateCls = 'option-correct';
            else if (isPicked && !isCorrectOpt) stateCls = 'option-wrong';
            else if (!isPicked && isCorrectOpt) stateCls = 'option-missed';
          } else if (isStudent && isPicked) {
            stateCls = 'option-selected';
          }

          const clickableAttr = (isStudent && !qState.graded)
            ? `data-action="select-option" data-context="${context}" data-uid="${uidAttr}" data-letter="${letter}" role="${isMulti ? 'checkbox' : 'radio'}" aria-checked="${isPicked ? 'true' : 'false'}" tabindex="0"`
            : '';

          return `
            <div ${clickableAttr} data-opt-key="${context}:${uidAttr}:${letter}" class="option-tile ${isStudent && !qState.graded ? 'quiz-clickable' : ''} ${stateCls} p-2.5 border rounded-lg flex items-start space-x-2 font-serif">
              <span class="w-5 h-5 ${isMulti ? 'rounded' : 'rounded-full'} ${isPicked ? 'bg-blue-600 text-white' : 'bg-slate-200/80 text-slate-700'} font-mono font-bold text-[11px] flex items-center justify-center shrink-0 mt-0.5">${letter}</span>
              <span class="flex-1">${formatMathHtml(opt)}</span>
            </div>
          `;
        }).join('')}
      </div>
    `;
  }

  function renderSingleQuestionGradeRibbon(item) {
    if (!item) return '';
    if (item.status === 'correct') {
      return `<div class="font-sans font-bold text-emerald-700">✓ 回答正确！本题得 ${item.earned} / ${item.maxScore} 分（你的选择：${escapeHtml(item.picked)}）</div>`;
    }
    if (item.status === 'partial') {
      return `<div class="font-sans font-bold text-amber-700">◐ 多选部分正确！本题得 ${item.earned} / ${item.maxScore} 分（你的选择：${escapeHtml(item.picked)} · 标准答案：${escapeHtml(item.correct)}）</div>`;
    }
    if (item.status === 'unanswered') {
      return `<div class="font-sans font-bold text-slate-600">○ 本题未作答（0 / ${item.maxScore} 分 · 标准答案：${escapeHtml(item.correct)}）</div>`;
    }
    return `<div class="font-sans font-bold text-rose-700">✗ 回答有误（0 / ${item.maxScore} 分 · 你的选择：${escapeHtml(item.picked)} · 标准答案：${escapeHtml(item.correct)}）</div>`;
  }

  function renderQuizControlBar(context, questions, isStudentMode) {
    const barId = context === 'reader' ? 'reader-quiz-bar' : 'composer-quiz-bar';
    const bar = document.getElementById(barId);
    if (!bar) return;

    if (!isStudentMode || !Array.isArray(questions) || questions.length === 0) {
      bar.classList.add('hidden');
      stopQuizTimer(context);
      return;
    }

    bar.classList.remove('hidden');
    const qState = state.quiz[context];
    const objectiveQs = questions.filter(q => Array.isArray(q.options) && q.options.length > 0 && parseObjectiveAnswer(q.answer));
    const answeredCount = objectiveQs.filter(q => (qState.answers[q.uid] || []).length > 0).length;

    const timeDanger = qState.secondsLeft <= 900 ? 'text-rose-600 font-black' : 'text-indigo-900 font-black';

    let gradingSummaryHtml = '';
    if (qState.graded && qState.results) {
      const r = qState.results;
      const pct = r.maxScore > 0 ? ((r.earnedScore / r.maxScore) * 100).toFixed(1) : '0.0';
      const elapsed = formatCountdown(qState.initialSeconds - qState.secondsLeft);
      gradingSummaryHtml = `
        <div class="mt-2.5 p-3 bg-white border border-indigo-200 rounded-xl flex flex-wrap items-center justify-between gap-3">
          <div class="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs">
            <span class="font-extrabold text-indigo-900 text-sm">📊 客观题判分成绩：<span class="text-blue-600 text-base font-mono">${r.earnedScore}</span> / ${r.maxScore} 分（正确率 ${pct}%）</span>
            <span class="text-emerald-700 font-semibold">全对 ${r.correctCount}</span>
            ${r.partialCount > 0 ? `<span class="text-amber-700 font-semibold">部分对 ${r.partialCount}</span>` : ''}
            <span class="text-rose-600 font-semibold">错题 ${r.wrongCount}</span>
            <span class="text-slate-500">未答 ${r.unansweredCount}</span>
            <span class="text-slate-500 font-mono">用时 ${elapsed}</span>
          </div>
          <div class="flex items-center gap-2">
            ${r.wrongUids.length > 0 ? `
              <button type="button" data-action="add-quiz-wrongs" data-context="${context}" class="px-3 py-1.5 bg-rose-600 hover:bg-rose-700 text-white rounded-lg font-bold shadow-sm flex items-center space-x-1">
                <i data-lucide="bookmark-plus" class="w-3.5 h-3.5"></i>
                <span>将本次 ${r.wrongUids.length} 道错题收入错题本</span>
              </button>
            ` : `<span class="text-emerald-700 font-bold">🎉 客观题全部正确！</span>`}
          </div>
        </div>
      `;
    }

    bar.innerHTML = `
      <div class="flex flex-wrap items-center justify-between gap-3">
        <div class="flex flex-wrap items-center gap-2 sm:gap-3">
          <div class="flex items-center space-x-1.5 bg-white border border-indigo-200 px-3 py-1.5 rounded-lg shadow-sm">
            <i data-lucide="timer" class="w-4 h-4 text-indigo-600"></i>
            <span class="text-slate-500">模考倒计时:</span>
            <span id="${context}-timer-display" class="font-mono text-sm ${timeDanger}">${formatCountdown(qState.secondsLeft)}</span>
          </div>
          <button type="button" data-action="timer-toggle" data-context="${context}" class="px-2.5 py-1.5 bg-white hover:bg-indigo-100 border border-indigo-200 text-indigo-800 rounded-lg font-semibold">
            ${qState.running ? '⏸ 暂停' : '▶ 开始计时'}
          </button>
          <button type="button" data-action="timer-reset" data-context="${context}" class="px-2 py-1.5 bg-white hover:bg-slate-100 border border-slate-200 text-slate-600 rounded-lg">
            重置
          </button>
          <span class="text-indigo-900 font-medium">
            可判分选择题：已作答 <strong id="${context}-answered-count" class="font-mono text-blue-700">${answeredCount}</strong> / ${objectiveQs.length} 题
            <span class="text-slate-500 hidden sm:inline">（点击选项卡片直接作答）</span>
          </span>
        </div>

        <div class="flex items-center gap-2">
          ${!qState.graded ? `
            <button type="button" data-action="grade-quiz" data-context="${context}" ${objectiveQs.length === 0 ? 'disabled' : ''} class="px-3.5 py-1.5 bg-blue-600 hover:bg-blue-700 text-white rounded-lg font-bold shadow-sm flex items-center space-x-1 ${objectiveQs.length === 0 ? 'opacity-40 cursor-not-allowed' : ''}">
              <i data-lucide="check-square" class="w-3.5 h-3.5"></i>
              <span>交卷判分</span>
            </button>
          ` : ''}
          <button type="button" data-action="reset-quiz" data-context="${context}" class="px-3 py-1.5 bg-white hover:bg-slate-100 border border-slate-200 text-slate-700 rounded-lg font-medium">
            重新作答
          </button>
        </div>
      </div>
      ${gradingSummaryHtml}
    `;
    refreshIcons();
  }

  function handleQuizOptionClick(context, uid, letter) {
    const qState = state.quiz[context];
    if (!qState || qState.graded) return;
    const questions = getContextQuestions(context);
    const q = questions.find(item => item.uid === uid);
    if (!q) return;

    const isMulti = isMultiChoiceQuestion(q);
    const current = qState.answers[uid] || [];
    let next;

    if (isMulti) {
      next = current.includes(letter) ? current.filter(l => l !== letter) : [...current, letter].sort();
    } else {
      next = (current.length === 1 && current[0] === letter) ? [] : [letter];
    }
    qState.answers[uid] = next;

    // Fast in-place DOM highlight update (no full KaTeX re-render lag!)
    const allLetters = q.options.map((_, i) => String.fromCharCode(65 + i));
    allLetters.forEach(lt => {
      const optKey = `${context}:${uid}:${lt}`;
      const tile = (typeof CSS !== 'undefined' && typeof CSS.escape === 'function')
        ? document.querySelector(`[data-opt-key="${CSS.escape(optKey)}"]`)
        : Array.from(document.querySelectorAll('[data-opt-key]')).find(el => el.dataset?.optKey === optKey);
      if (!tile) return;
      const picked = next.includes(lt);
      tile.classList.toggle('option-selected', picked);
      tile.setAttribute('aria-checked', picked ? 'true' : 'false');
      const badge = tile.querySelector('span:first-child');
      if (badge) {
        badge.className = `w-5 h-5 ${isMulti ? 'rounded' : 'rounded-full'} ${picked ? 'bg-blue-600 text-white' : 'bg-slate-200/80 text-slate-700'} font-mono font-bold text-[11px] flex items-center justify-center shrink-0 mt-0.5`;
      }
    });

    // Update live answered counter
    const objectiveQs = questions.filter(it => Array.isArray(it.options) && it.options.length > 0 && parseObjectiveAnswer(it.answer));
    const answeredCount = objectiveQs.filter(it => (qState.answers[it.uid] || []).length > 0).length;
    const counterEl = document.getElementById(`${context}-answered-count`);
    if (counterEl) counterEl.textContent = answeredCount;
  }

  function stopQuizTimer(context) {
    const qState = state.quiz[context];
    if (!qState) return;
    if (qState.timerId) {
      clearInterval(qState.timerId);
      qState.timerId = null;
    }
    qState.running = false;
  }

  function toggleQuizTimer(context) {
    const qState = state.quiz[context];
    if (!qState) return;
    if (qState.running) {
      stopQuizTimer(context);
    } else {
      if (qState.secondsLeft <= 0) qState.secondsLeft = qState.initialSeconds;
      qState.running = true;
      qState.timerId = setInterval(() => {
        qState.secondsLeft = Math.max(0, qState.secondsLeft - 1);
        const disp = document.getElementById(`${context}-timer-display`);
        if (disp) {
          disp.textContent = formatCountdown(qState.secondsLeft);
          if (qState.secondsLeft <= 900) {
            disp.classList.add('text-rose-600');
            disp.classList.remove('text-indigo-900');
          }
        }
        if (qState.secondsLeft === 0) {
          stopQuizTimer(context);
          showToast('模考倒计时结束！请点击“交卷判分”核对答案。', 'warning', 5000);
          renderQuizControlBar(context, getContextQuestions(context), true);
        }
      }, 1000);
    }
    renderQuizControlBar(context, getContextQuestions(context), true);
  }

  function resetQuizTimer(context) {
    const qState = state.quiz[context];
    if (!qState) return;
    stopQuizTimer(context);
    qState.secondsLeft = qState.initialSeconds;
    renderQuizControlBar(context, getContextQuestions(context), true);
  }

  function gradeQuiz(context) {
    const qState = state.quiz[context];
    const questions = getContextQuestions(context);
    if (!qState || questions.length === 0) return;

    stopQuizTimer(context);
    let earnedScore = 0;
    let maxScore = 0;
    let correctCount = 0;
    let partialCount = 0;
    let wrongCount = 0;
    let unansweredCount = 0;
    const wrongUids = [];
    const perQuestion = {};

    questions.forEach(q => {
      if (!Array.isArray(q.options) || q.options.length === 0) return;
      const correct = parseObjectiveAnswer(q.answer);
      if (!correct) return;

      const score = Number(q.score) || 5;
      maxScore += score;
      const pickedArr = (qState.answers[q.uid] || []).slice().sort();
      const picked = pickedArr.join('');

      let status = 'wrong';
      let earned = 0;
      if (!picked) {
        status = 'unanswered';
        unansweredCount++;
        wrongUids.push(q.uid);
      } else if (picked === correct) {
        status = 'correct';
        earned = score;
        correctCount++;
      } else if (correct.length > 1 && pickedArr.every(ch => correct.includes(ch))) {
        status = 'partial';
        earned = Math.max(1, Math.round((score * pickedArr.length) / correct.length));
        partialCount++;
        wrongUids.push(q.uid);
      } else {
        status = 'wrong';
        wrongCount++;
        wrongUids.push(q.uid);
      }
      earnedScore += earned;
      perQuestion[q.uid] = { status, earned, maxScore: score, picked: picked || '未选', correct };
    });

    qState.graded = true;
    qState.results = {
      earnedScore,
      maxScore,
      correctCount,
      partialCount,
      wrongCount,
      unansweredCount,
      totalObjective: Object.keys(perQuestion).length,
      wrongUids,
      perQuestion
    };

    if (context === 'reader') renderReaderPaperContent();
    else renderComposedPaper();

    showToast(`判分完成！客观题得分 ${earnedScore} / ${maxScore} 分`, earnedScore === maxScore && maxScore > 0 ? 'success' : 'info', 4000);
  }

  function resetQuizAttempt(context, shouldRender = true, customInitialSeconds = null) {
    stopQuizTimer(context);
    const secs = customInitialSeconds || state.quiz[context]?.initialSeconds || 7200;
    state.quiz[context] = createEmptyQuizState(secs);
    if (shouldRender) {
      if (context === 'reader') renderReaderPaperContent();
      else renderComposedPaper();
    }
  }

  function addQuizWrongsToWrongbook(context) {
    const qState = state.quiz[context];
    const questions = getContextQuestions(context);
    const wrongUids = qState?.results?.wrongUids || [];
    if (wrongUids.length === 0) return;

    let added = 0;
    wrongUids.forEach(uid => {
      if (state.wrongbook.some(w => w.uid === uid)) return;
      const q = questions.find(item => item.uid === uid);
      if (!q) return;
      state.wrongbook.unshift({
        ...compressQuestionForStorage(q),
        reason: '未分类',
        note: `模考自测错题（我的选择：${qState.results.perQuestion[uid]?.picked || '未选'}）`,
        addedAt: new Date().toISOString().slice(0, 10)
      });
      added++;
    });

    persistWrongbook();
    updateWrongbookBadges();
    showToast(added > 0 ? `已将 ${added} 道错题收入个人错题本！` : '本次错题均已在错题本中', added > 0 ? 'success' : 'info');
  }

  // ====================================================================
  // 11. Wrong-Question Notebook (Phase 4)
  // ====================================================================

  function updateWrongbookBadges() {
    const cnt = state.wrongbook.length;
    const top = document.getElementById('wrongbook-badge-top');
    const mob = document.getElementById('wrongbook-badge-mobile');
    if (top) top.textContent = cnt;
    if (mob) mob.textContent = cnt;
  }

  function findQuestionAcrossState(uid, source) {
    if (source === 'reader' && state.currentReaderPaper?.questions) {
      const f = state.currentReaderPaper.questions.find(q => q.uid === uid);
      if (f) return f;
    }
    if (source === 'composer' && state.composedPaper?.questions) {
      const f = state.composedPaper.questions.find(q => q.uid === uid);
      if (f) return f;
    }
    return state.questions.find(q => q.uid === uid)
      || state.currentReaderPaper?.questions?.find(q => q.uid === uid)
      || state.composedPaper?.questions?.find(q => q.uid === uid)
      || state.basket.find(q => q.uid === uid)
      || state.wrongbook.find(q => q.uid === uid)
      || null;
  }

  function toggleWrongbookByUid(uid, source = 'explorer') {
    const idx = state.wrongbook.findIndex(w => w.uid === uid);
    if (idx >= 0) {
      state.wrongbook.splice(idx, 1);
      showToast(`已从错题本移出 [${uid}]`, 'info', 2000);
    } else {
      const q = findQuestionAcrossState(uid, source);
      if (!q) {
        showToast('未找到试题信息，无法收藏', 'warning');
        return;
      }
      state.wrongbook.unshift({
        ...compressQuestionForStorage(q),
        reason: '未分类',
        note: '',
        addedAt: new Date().toISOString().slice(0, 10)
      });
      showToast(`已收录 [${uid}] 到个人错题本！`, 'success', 2200);
    }
    persistWrongbook();
    updateWrongbookBadges();
    if (source === 'explorer') renderQuestionsList();
    if (source === 'reader') renderReaderPaperContent();
    if (source === 'composer') renderComposedPaper();
    if (state.currentTab === 'wrongbook') renderWrongbook();
  }

  function getFilteredWrongbook() {
    const cat = document.getElementById('wrongbook-filter-category')?.value || '全部';
    const reason = document.getElementById('wrongbook-filter-reason')?.value || '全部';
    const kw = (document.getElementById('wrongbook-filter-keyword')?.value || '').trim().toLowerCase();

    return state.wrongbook.filter(item => {
      if (cat !== '全部' && (item.category || '') !== cat) return false;
      if (reason !== '全部' && (item.reason || '未分类') !== reason) return false;
      if (kw) {
        const hay = `${item.uid} ${item.paper_name} ${item.body} ${item.note} ${item.category}`.toLowerCase();
        if (!hay.includes(kw)) return false;
      }
      return true;
    });
  }

  function renderWrongbook() {
    const statsStrip = document.getElementById('wrongbook-stats-strip');
    const listEl = document.getElementById('wrongbook-list');
    if (!listEl) return;

    if (statsStrip) {
      const counts = { total: state.wrongbook.length };
      WRONG_REASONS.forEach(r => { counts[r] = 0; });
      state.wrongbook.forEach(w => {
        const r = WRONG_REASONS.includes(w.reason) ? w.reason : '未分类';
        counts[r] = (counts[r] || 0) + 1;
      });
      statsStrip.innerHTML = `
        <div class="bg-slate-50 border border-slate-200 rounded-xl p-2.5 text-center">
          <div class="text-slate-500 text-[11px]">错题总数</div>
          <div class="text-lg font-black text-slate-900 font-mono">${counts.total}</div>
        </div>
        <div class="bg-rose-50 border border-rose-200 rounded-xl p-2.5 text-center">
          <div class="text-rose-700 text-[11px]">概念不清</div>
          <div class="text-lg font-black text-rose-700 font-mono">${counts['概念不清']}</div>
        </div>
        <div class="bg-amber-50 border border-amber-200 rounded-xl p-2.5 text-center">
          <div class="text-amber-700 text-[11px]">计算失误</div>
          <div class="text-lg font-black text-amber-700 font-mono">${counts['计算失误']}</div>
        </div>
        <div class="bg-blue-50 border border-blue-200 rounded-xl p-2.5 text-center">
          <div class="text-blue-700 text-[11px]">审题偏差</div>
          <div class="text-lg font-black text-blue-700 font-mono">${counts['审题偏差']}</div>
        </div>
        <div class="bg-purple-50 border border-purple-200 rounded-xl p-2.5 text-center">
          <div class="text-purple-700 text-[11px]">思路受阻</div>
          <div class="text-lg font-black text-purple-700 font-mono">${counts['思路受阻']}</div>
        </div>
      `;
    }

    const filtered = getFilteredWrongbook();
    if (filtered.length === 0) {
      listEl.innerHTML = `
        <div class="bg-white rounded-2xl border border-slate-200 p-12 text-center text-slate-400 space-y-2">
          <i data-lucide="bookmark-check" class="w-12 h-12 mx-auto stroke-1"></i>
          <div class="text-sm font-semibold text-slate-600">${state.wrongbook.length === 0 ? '个人错题本还是空的' : '当前筛选条件下暂无错题'}</div>
          <p class="text-xs">在「单题检索」、「整卷浏览」或模考「交卷判分」中点击“收错题本”，即可沉淀你的专属错题档案。</p>
        </div>
      `;
      refreshIcons();
      return;
    }

    listEl.innerHTML = filtered.map(item => {
      const uidAttr = escapeAttr(item.uid);
      const optsHtml = (Array.isArray(item.options) && item.options.length > 0)
        ? `<div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-2 pt-2 text-xs">
            ${item.options.map((opt, oIdx) => `
              <div class="p-2 border border-slate-200 rounded-lg bg-slate-50 font-serif">
                <strong class="font-mono">${String.fromCharCode(65 + oIdx)}.</strong> ${formatMathHtml(opt)}
              </div>
            `).join('')}
          </div>`
        : '';

      return `
        <article class="bg-white rounded-2xl border border-slate-200 p-4 sm:p-5 shadow-sm space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-2 text-xs">
            <div class="flex flex-wrap items-center gap-1.5">
              <span class="font-mono font-bold text-slate-900 bg-slate-100 px-2 py-0.5 rounded">${escapeHtml(item.uid)}</span>
              <span class="bg-blue-100/80 text-blue-900 px-2 py-0.5 rounded font-semibold">${escapeHtml(item.paper_name)}</span>
              <span class="bg-indigo-50 text-indigo-700 px-2 py-0.5 rounded font-semibold">${escapeHtml(item.category)}</span>
              <span class="text-slate-400">收录于 ${escapeHtml(item.addedAt)}</span>
            </div>
            <div class="flex items-center gap-2">
              <label class="flex items-center space-x-1 text-[11px] text-slate-600">
                <span>错因:</span>
                <select data-action="wrongbook-reason" data-uid="${uidAttr}" aria-label="选择错因标签" class="px-2 py-1 border border-slate-200 rounded-lg bg-slate-50 text-xs font-semibold text-rose-700">
                  ${WRONG_REASONS.map(r => `<option value="${escapeAttr(r)}" ${item.reason === r ? 'selected' : ''}>${escapeHtml(r)}</option>`).join('')}
                </select>
              </label>
              <button type="button" data-action="remove-wrongbook" data-uid="${uidAttr}" aria-label="移出错题本" class="p-1.5 text-rose-500 hover:bg-rose-50 rounded-lg">
                <i data-lucide="trash-2" class="w-4 h-4"></i>
              </button>
            </div>
          </div>

          <div class="question-body whitespace-pre-wrap text-sm font-serif text-slate-800 leading-relaxed">${formatMathHtml(item.body)}</div>
          ${optsHtml}

          <div class="bg-amber-50/50 border border-amber-200/70 rounded-xl p-3 space-y-1.5 text-xs">
            <label for="wb-note-${uidAttr}" class="font-bold text-amber-900 block">📝 个人反思与防错笔记（自动保存）：</label>
            <textarea id="wb-note-${uidAttr}" data-action="wrongbook-note" data-uid="${uidAttr}" rows="2" placeholder="记录卡壳步骤、核心转化思路或易错计算点..." class="w-full text-xs bg-white border border-amber-200 rounded-lg p-2 focus:ring-2 focus:ring-amber-400">${escapeHtml(item.note)}</textarea>
          </div>

          <div id="wb-sol-${uidAttr}" class="hidden border-t border-slate-100 pt-3 space-y-2 text-xs">
            <div class="bg-amber-50/80 border border-amber-200 rounded-lg p-2.5">
              <strong class="text-amber-900">【参考答案】</strong>
              <span class="font-mono text-amber-800">${item.answer ? formatMathHtml(item.answer) : '详见解析'}</span>
            </div>
            <div class="bg-slate-50 border border-slate-200 rounded-lg p-3 font-serif">
              ${renderSolutionContent(item.solution, item.answer)}
            </div>
          </div>

          <div class="flex items-center justify-between pt-2 border-t border-slate-100 text-xs">
            <button type="button" data-action="toggle-wb-solution" data-uid="${uidAttr}" class="px-3 py-1.5 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg font-medium flex items-center space-x-1">
              <i data-lucide="eye" class="w-3.5 h-3.5"></i>
              <span>展开/收起答案与解析</span>
            </button>
            <button type="button" data-action="open-adaptor" data-uid="${uidAttr}" class="px-2.5 py-1.5 bg-indigo-50 hover:bg-indigo-100 text-indigo-700 rounded-lg font-medium flex items-center space-x-1">
              <i data-lucide="wand-2" class="w-3.5 h-3.5"></i>
              <span>举一反三变式</span>
            </button>
          </div>
        </article>
      `;
    }).join('');

    renderMath(listEl);
    refreshIcons();
  }

  function updateWrongbookReason(uid, reason) {
    const item = state.wrongbook.find(w => w.uid === uid);
    if (!item) return;
    item.reason = WRONG_REASONS.includes(reason) ? reason : '未分类';
    persistWrongbook();
    renderWrongbook();
    showToast(`已将 ${uid} 归类为【${item.reason}】`, 'info', 1800);
  }

  function updateWrongbookNote(uid, note) {
    const item = state.wrongbook.find(w => w.uid === uid);
    if (!item) return;
    item.note = String(note || '').slice(0, 2000);
    persistWrongbook();
  }

  function removeWrongbookItem(uid) {
    state.wrongbook = state.wrongbook.filter(w => w.uid !== uid);
    persistWrongbook();
    updateWrongbookBadges();
    renderWrongbook();
    showToast(`已移出错题 [${uid}]`, 'info', 2000);
  }

  function toggleWrongbookSolution(uid) {
    const el = document.getElementById(`wb-sol-${uid}`);
    if (!el) return;
    el.classList.toggle('hidden');
    if (!el.classList.contains('hidden')) renderMath(el);
  }

  function composeFromWrongbook() {
    const list = getFilteredWrongbook();
    if (list.length === 0) {
      showToast('当前没有可用于组卷的错题，请先添加错题或放宽筛选', 'warning');
      return;
    }
    const sorted = [...list].sort((a, b) => sectionSortKey(a.section) - sectionSortKey(b.section));
    buildAndLoadComposedPaper({
      paper_title: `个人高频错题专项巩固训练卷（共${sorted.length}题）`,
      preset: 'wrongbook_review',
      time_minutes: Math.max(30, Math.min(120, sorted.length * 8)),
      questions: sorted
    });
    switchTab('composer', true);
    showToast(`已一键生成错题巩固卷（${sorted.length}题 / ${state.composedPaper.total_score}分），可直接在线重刷或打印！`, 'success');
  }

  function exportWrongbookJson() {
    if (state.wrongbook.length === 0) {
      showToast('错题本为空，无需导出', 'warning');
      return;
    }
    const payload = {
      schema: 'gaokao_math_wrongbook_v1',
      exported_at: new Date().toISOString(),
      count: state.wrongbook.length,
      items: state.wrongbook
    };
    const dateStr = new Date().toISOString().slice(0, 10);
    downloadTextFile(`gaokao_wrongbook_${dateStr}.json`, JSON.stringify(payload, null, 2), 'application/json;charset=utf-8');
    showToast(`已导出 ${state.wrongbook.length} 道错题备份文件`, 'success');
  }

  function handleWrongbookImportFile(e) {
    const file = e.target?.files?.[0];
    if (!file) return;
    const MAX_IMPORT_BYTES = 5 * 1024 * 1024;
    if (file.size > MAX_IMPORT_BYTES) {
      showToast('导入失败：文件大小不能超过 5 MB', 'error');
      e.target.value = '';
      return;
    }
    const reader = new FileReader();
    reader.onerror = () => {
      showToast('导入失败：读取文件时发生错误', 'error');
      e.target.value = '';
    };
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result || ''));
        const rawItems = Array.isArray(parsed)
          ? parsed
          : (parsed && typeof parsed === 'object' && Array.isArray(parsed.items) ? parsed.items : null);
        if (!rawItems) throw new Error('JSON 格式不符合错题本结构');
        const valid = normalizeStoredWrongbook(rawItems);
        let imported = 0;
        valid.forEach(item => {
          if (!state.wrongbook.some(existing => existing.uid === item.uid)) {
            state.wrongbook.push(item);
            imported++;
          }
        });
        persistWrongbook();
        updateWrongbookBadges();
        renderWrongbook();
        showToast(`导入成功：新增 ${imported} 道错题（共 ${state.wrongbook.length} 道）`, 'success');
      } catch (err) {
        showToast(`导入失败：${err.message}`, 'error');
      } finally {
        e.target.value = '';
      }
    };
    reader.readAsText(file, 'utf-8');
  }

  // ====================================================================
  // 12. Clean XeLaTeX & Markdown Export Utilities (Phase 2 Fix!)
  // ====================================================================

  function escapeLatexPlainSegment(text) {
    return String(text || '')
      .replace(/%/g, '\\%')
      .replace(/#/g, '\\#')
      .replace(/_/g, '\\_');
  }

  function escapeLatexPreservingMath(str) {
    const tokens = tokenizeMathSegments(String(str || ''));
    return tokens.map(tok => (tok.type === 'math' ? tok.value : escapeLatexPlainSegment(tok.value))).join('');
  }

  function htmlTableToLatex(tableHtml) {
    const rows = [];
    const trRegex = /<tr[^>]*>([\s\S]*?)<\/tr>/gi;
    let trMatch;
    let maxCols = 0;
    while ((trMatch = trRegex.exec(tableHtml)) !== null) {
      const cells = [];
      const tdRegex = /<(?:td|th)[^>]*>([\s\S]*?)<\/(?:td|th)>/gi;
      let tdMatch;
      while ((tdMatch = tdRegex.exec(trMatch[1])) !== null) {
        const rawCell = decodeBasicEntities(tdMatch[1].replace(/<[^>]+>/g, '').replace(/&nbsp;/gi, ' ')).trim();
        cells.push(escapeLatexPreservingMath(rawCell));
      }
      if (cells.length > 0) {
        if (cells.length > maxCols) maxCols = cells.length;
        rows.push(cells);
      }
    }
    if (rows.length === 0 || maxCols === 0) return '\n% [题中表格数据]\n';
    const colSpec = '|' + Array(maxCols).fill('c').join('|') + '|';
    let out = `\n\\begin{center}\n\\begin{tabular}{${colSpec}}\n\\hline\n`;
    rows.forEach(r => {
      while (r.length < maxCols) r.push('');
      out += r.join(' & ') + ' \\\\ \\hline\n';
    });
    out += `\\end{tabular}\n\\end{center}\n`;
    return out;
  }

  function htmlTableToMarkdown(tableHtml) {
    const rows = [];
    const trRegex = /<tr[^>]*>([\s\S]*?)<\/tr>/gi;
    let trMatch;
    let maxCols = 0;
    while ((trMatch = trRegex.exec(tableHtml)) !== null) {
      const cells = [];
      const tdRegex = /<(?:td|th)[^>]*>([\s\S]*?)<\/(?:td|th)>/gi;
      let tdMatch;
      while ((tdMatch = tdRegex.exec(trMatch[1])) !== null) {
        const rawCell = decodeBasicEntities(tdMatch[1].replace(/<[^>]+>/g, '').replace(/&nbsp;/gi, ' ')).trim().replace(/\|/g, '\\|');
        cells.push(rawCell);
      }
      if (cells.length > 0) {
        if (cells.length > maxCols) maxCols = cells.length;
        rows.push(cells);
      }
    }
    if (rows.length === 0 || maxCols === 0) return '';
    const normRows = rows.map(r => {
      const copy = [...r];
      while (copy.length < maxCols) copy.push('');
      return `| ${copy.join(' | ')} |`;
    });
    const sep = `| ${Array(maxCols).fill('---').join(' | ')} |`;
    return `\n\n${normRows[0]}\n${sep}\n${normRows.slice(1).join('\n')}\n\n`;
  }

  function stripHtmlToLatex(html) {
    if (!html) return '';
    let s = String(html);
    // Convert tables first (whether wrapped in overflow-x-auto or bare <table>)
    s = s.replace(/<div[^>]*>\s*(<table[\s\S]*?<\/table>)\s*<\/div>/gi, (_, tbl) => htmlTableToLatex(tbl));
    s = s.replace(/<table[\s\S]*?<\/table>/gi, (tbl) => htmlTableToLatex(tbl));
    // Standard graphicx width=0.75\textwidth (NO undefined adjustbox max width!)
    s = s.replace(/<img[^>]*src=["']\/?(?:img|img_repaint)\/([^"']+)["'][^>]*>/gi, '\n\\begin{center}\\includegraphics[width=0.75\\textwidth]{$1}\\end{center}\n');
    s = s.replace(/<img[^>]*src=["']([^"']+)["'][^>]*>/gi, '\n% [附图: $1]\n');
    s = s.replace(/<br\s*\/?>/gi, '\n\n');
    s = s.replace(/<\/(?:p|div|li)>/gi, '\n\n');
    s = s.replace(/<[^>]+>/g, '');
    s = decodeBasicEntities(s).replace(/&nbsp;/gi, ' ');
    s = escapeLatexPreservingMath(s);
    return s.replace(/\n{3,}/g, '\n\n').trim();
  }

  function stripHtmlToMarkdown(html) {
    if (!html) return '';
    let s = String(html);
    s = s.replace(/<div[^>]*>\s*(<table[\s\S]*?<\/table>)\s*<\/div>/gi, (_, tbl) => htmlTableToMarkdown(tbl));
    s = s.replace(/<table[\s\S]*?<\/table>/gi, (tbl) => htmlTableToMarkdown(tbl));
    s = s.replace(/<img[^>]*src=["']([^"']+)["'][^>]*>/gi, '\n\n![题图]($1)\n\n');
    s = s.replace(/<(?:b|strong)[^>]*>([\s\S]*?)<\/(?:b|strong)>/gi, '**$1**');
    s = s.replace(/<br\s*\/?>/gi, '\n\n');
    s = s.replace(/<\/(?:p|div|li)>/gi, '\n\n');
    s = s.replace(/<[^>]+>/g, '');
    s = decodeBasicEntities(s).replace(/&nbsp;/gi, ' ');
    return s.replace(/\n{3,}/g, '\n\n').trim();
  }

  function buildLatexPreamble(title, dateExpr) {
    const safeTitle = escapeLatexPreservingMath(title);
    return [
      `% 高考数学真题库与组卷系统导出源码 (XeLaTeX / ctex 标准格式)`,
      `% 推荐编译引擎: XeLaTeX / LuaLaTeX`,
      ``,
      `\\documentclass[11pt,a4paper]{ctexart}`,
      `\\usepackage{amsmath,amssymb,amsfonts,bm}`,
      `\\usepackage{graphicx}`,
      `\\usepackage{enumitem}`,
      `\\usepackage{geometry}`,
      `\\geometry{left=2cm,right=2cm,top=2cm,bottom=2cm}`,
      ``,
      `% 常用数学集合与符号宏定义（确保与系统 KaTeX 公式 100% 兼容）`,
      `\\providecommand{\\R}{\\mathbb{R}}`,
      `\\providecommand{\\Z}{\\mathbb{Z}}`,
      `\\providecommand{\\N}{\\mathbb{N}}`,
      `\\providecommand{\\e}{\\mathrm{e}}`,
      `\\providecommand{\\bs}{\\boldsymbol}`,
      ``,
      `\\title{\\textbf{${safeTitle}}}`,
      `\\author{中国高考数学真题全景题库系统}`,
      `\\date{${dateExpr}}`,
      ``,
      `\\begin{document}`,
      `\\maketitle`,
      ``
    ].join('\n');
  }

  function formatQuestionBodyToLatex(q) {
    let out = stripHtmlToLatex(q.body);
    const extras = getExtraImages(q);
    if (extras.length > 0) {
      out += '\n' + extras.map(img => {
        const clean = String(img.path).replace(/^\/?(?:img|img_repaint)\//i, '');
        return `\\begin{center}\\includegraphics[width=0.75\\textwidth]{${clean}}\\end{center}`;
      }).join('\n');
    }
    return out;
  }

  function formatQuestionBodyToMarkdown(q) {
    let out = stripHtmlToMarkdown(q.body);
    const extras = getExtraImages(q);
    if (extras.length > 0) {
      out += '\n\n' + extras.map(img => `![题图](/${String(img.path).replace(/^\/+/, '')})`).join('\n\n');
    }
    return out;
  }

  function buildPaperLatexDocument({ title, dateExpr = '\\today', questions = [], includeSolutions = false }) {
    let tex = buildLatexPreamble(title, dateExpr);

    (questions || []).forEach((q, idx) => {
      tex += `\\subsection*{第 ${idx + 1} 题 (${q.score || 5}分 · ${escapeLatexPlainSegment(q.section || '试题')})}\n`;
      tex += `${formatQuestionBodyToLatex(q)}\n\n`;
      if (Array.isArray(q.options) && q.options.length > 0) {
        tex += `\\begin{enumerate}[label=(\\Alph*)]\n`;
        q.options.forEach(opt => {
          tex += `  \\item ${stripHtmlToLatex(opt)}\n`;
        });
        tex += `\\end{enumerate}\n\n`;
      }
      if (includeSolutions) {
        if (q.answer) tex += `\\paragraph{【参考答案】} ${stripHtmlToLatex(q.answer)}\n\n`;
        if (q.solution) tex += `\\paragraph{【详细解析】}\n${stripHtmlToLatex(q.solution)}\n\n`;
      }
    });

    tex += `\\end{document}\n`;
    return tex;
  }

  function buildPaperMarkdownDocument({
    title,
    timeMinutes = 120,
    totalScore = 150,
    modeLabel = '',
    questions = [],
    includeSolutions = false,
    answerLabel = '【参考答案】',
    solutionLabel = '【详细解析】'
  }) {
    const modeMeta = modeLabel ? ` ｜ 模式：${modeLabel}` : '';
    let md = `# ${title}\n\n考试时间：${timeMinutes || 120}分钟 ｜ 试卷满分：${totalScore}分${modeMeta}\n\n---\n\n`;

    (questions || []).forEach((q, idx) => {
      md += `### 第 ${idx + 1} 题 (${q.score || 5}分 · ${q.section || '试题'})\n\n${formatQuestionBodyToMarkdown(q)}\n\n`;
      if (Array.isArray(q.options) && q.options.length > 0) {
        q.options.forEach((opt, oIdx) => {
          md += `- **${String.fromCharCode(65 + oIdx)}.** ${stripHtmlToMarkdown(opt)}\n`;
        });
        md += `\n`;
      }
      if (includeSolutions) {
        if (q.answer) md += `> **${answerLabel}** ${stripHtmlToMarkdown(q.answer)}\n>\n`;
        if (q.solution) {
          const solLines = stripHtmlToMarkdown(q.solution).split('\n').map(l => `> ${l}`).join('\n');
          md += `> **${solutionLabel}**\n${solLines}\n\n`;
        }
      }
      md += `---\n\n`;
    });

    return md;
  }

  function exportPaperLatex() {
    if (!state.composedPaper || !state.composedPaper.questions?.length) {
      showToast('当前没有可导出的试卷内容', 'warning');
      return;
    }
    const p = state.composedPaper;
    const tex = buildPaperLatexDocument({
      title: p.paper_title,
      dateExpr: '\\today',
      questions: p.questions,
      includeSolutions: state.paperViewMode === 'teacher'
    });
    downloadTextFile(`${p.paper_title}.tex`, tex);
    showToast('已导出 XeLaTeX 源码 (.tex)', 'success');
  }

  function exportPaperMarkdown() {
    if (!state.composedPaper || !state.composedPaper.questions?.length) {
      showToast('当前没有可导出的试卷内容', 'warning');
      return;
    }
    const p = state.composedPaper;
    const modeLabel = state.paperViewMode === 'teacher' ? '教师解析版' : '学生模考版';
    const md = buildPaperMarkdownDocument({
      title: p.paper_title,
      timeMinutes: p.time_minutes || 120,
      totalScore: p.total_score,
      modeLabel,
      questions: p.questions,
      includeSolutions: state.paperViewMode === 'teacher',
      answerLabel: '【参考答案】',
      solutionLabel: '【详细解析】'
    });
    downloadTextFile(`${p.paper_title}.md`, md, 'text/markdown;charset=utf-8');
    showToast('已导出纯净 Markdown 试卷 (.md)', 'success');
  }

  function copyQuestionLatex(uid) {
    const q = findQuestionAcrossState(uid, 'explorer');
    if (!q) return;
    let snippet = `% ${q.paper_name} (${q.uid})\n\\begin{problem}\n${formatQuestionBodyToLatex(q)}\n`;
    if (Array.isArray(q.options) && q.options.length > 0) {
      snippet += `\\choices\n` + q.options.map(o => `    {${stripHtmlToLatex(o)}}`).join('\n') + `\n`;
    }
    snippet += `\\end{problem}\n`;
    if (q.answer) snippet += `\\begin{answer}\n${stripHtmlToLatex(q.answer)}\n\\end{answer}\n`;
    if (q.solution) snippet += `\\begin{solution}\n${stripHtmlToLatex(q.solution)}\n\\end{solution}\n`;

    copyToClipboard(snippet, `试题 [${uid}] 纯净 LaTeX 已复制到剪贴板！`);
  }

  function copyQuestionMarkdown(uid) {
    const q = findQuestionAcrossState(uid, 'explorer');
    if (!q) return;
    let md = `### ${q.paper_name} - 第 ${q.question_number} 题 (${q.uid})\n\n**题干**：\n${formatQuestionBodyToMarkdown(q)}\n\n`;
    if (Array.isArray(q.options) && q.options.length > 0) {
      q.options.forEach((opt, idx) => {
        md += `- **${String.fromCharCode(65 + idx)}.** ${stripHtmlToMarkdown(opt)}\n`;
      });
      md += `\n`;
    }
    if (q.answer) md += `**参考答案**：${stripHtmlToMarkdown(q.answer)}\n\n`;
    if (q.solution) md += `**详细解答**：\n${stripHtmlToMarkdown(q.solution)}\n\n`;

    copyToClipboard(md, `试题 [${uid}] 纯净 Markdown 已复制到剪贴板！`);
  }

  // ====================================================================
  // 13. Curated Mother Questions & Problem Adaptor Studio (Phase 0 & 2 Fixes!)
  // ====================================================================

  const CURATED_MOTHER_QUESTIONS = [
    {
      uid: 'GK-2024-new_gaokao_paper_1-18',
      paper_name: '2024年普通高等学校招生全国统一考试数学卷（新高考I卷）',
      track: '新高考',
      section: '解答题',
      category: '函数与导数',
      subtags: ['函数与导数', '中心对称', '导数单调性', '不等式恒成立', '参数范围'],
      difficulty: '压轴',
      score: 17,
      options: [],
      images: [],
      body: '已知函数 $f(x)=\\ln\\frac{x}{2-x}+ax+b(x-1)^3$（$x\\in(0,2)$）。<br>(1) 若 $b=0$ 且 $f\'(x)\\ge 0$，求 $a$ 的最小值；<br>(2) 证明：曲线 $y=f(x)$ 关于点 $(1,a)$ 中心对称；<br>(3) 若 $f(x)>-2$ 当且仅当 $1<x<2$，求 $b$ 的取值范围。',
      answer: '(1) $a$ 的最小值为 $-2$；<br>(2) 证明详见解析；<br>(3) $b$ 的取值范围是 $\\left[-\\frac{2}{3}, +\\infty\\right)$。',
      solution: '【详细解析与分步推导】<br><b>(1) 第一问：</b><br>当 $b=0$ 时，$f(x)=\\ln x - \\ln(2-x) + ax$。<br>求导得 $f\'(x)=\\frac{1}{x}+\\frac{1}{2-x}+a = \\frac{2}{x(2-x)}+a$。<br>因为 $x\\in(0,2)$，由基本不等式 $x(2-x)\\le \\left(\\frac{x+2-x}{2}\\right)^2 = 1$（当且仅当 $x=1$ 时取等号），所以 $\\frac{2}{x(2-x)}$ 在 $(0,2)$ 上的最小值为 $2$。<br>要使 $f\'(x)\\ge 0$ 恒成立，只需 $2+a\\ge 0 \\implies a\\ge -2$。故 $a$ 的最小值为 $-2$。<br><br><b>(2) 第二问：</b><br>证明曲线关于点 $(1,a)$ 中心对称，只需证对任意 $x\\in(0,2)$，有 $f(x)+f(2-x)=2a$。<br>$f(2-x) = \\ln\\frac{2-x}{x} + a(2-x) + b(1-x)^3 = -\\ln\\frac{x}{2-x} + 2a - ax - b(x-1)^3$。<br>两式相加得 $f(x)+f(2-x) = 2a$ 恒成立。<br>故曲线 $y=f(x)$ 关于点 $(1,a)$ 中心对称。<br><br><b>(3) 第三问：</b><br>由 (2) 知曲线关于 $(1,a)$ 中心对称，且 $f(1)=a$。因为 $f(x)>-2$ 当且仅当 $1<x<2$，由函数连续性及中心对称性知必有 $f(1)=-2$，即 $a=-2$。<br>此时 $f(x)=\\ln\\frac{x}{2-x}-2x+b(x-1)^3$。<br>令 $t=x-1\\in(-1,1)$，则 $g(t)=f(t+1)+2 = \\ln\\frac{1+t}{1-t}-2t+bt^3$。<br>易知 $g(t)$ 为 $(-1,1)$ 上的奇函数，原条件等价于当 $t\\in(0,1)$ 时 $g(t)>0$ 恒成立。<br>求导得 $g\'(t)=\\frac{2}{1-t^2}-2+3bt^2 = t^2\\left(\\frac{2}{1-t^2}+3b\\right)$。<br>因为当 $t\\in(0,1)$ 时，$\\frac{2}{1-t^2} > 2$：<br>① 若 $2+3b \\ge 0$，即 $b \\ge -\\frac{2}{3}$，则对任意 $t\\in(0,1)$，都有 $\\frac{2}{1-t^2}+3b > 2+3b \\ge 0$，从而 $g\'(t) > 0$，$g(t)$ 在 $[0,1)$ 上严格单调递增，故 $g(t) > g(0) = 0$ 在 $(0,1)$ 上恒成立，结合奇函数性质知当 $t\\in(-1,0]$ 时 $g(t)\\le 0$，满足充要条件；<br>② 若 $b < -\\frac{2}{3}$，则 $2+3b < 0$，令 $t_0 = \\sqrt{1+\\frac{2}{3b}}\\in(0,1)$，当 $t\\in(0,t_0)$ 时 $\\frac{2}{1-t^2}+3b < 0 \\implies g\'(t) < 0$，此时 $g(t) < g(0) = 0$，与题设矛盾。<br>综上，$b$ 的取值范围是 $\\left[-\\frac{2}{3}, +\\infty\\right)$。',
      variants: {
        param: {
          tag: '同构变式：区间与系数变换',
          intent: '保持分式对数与奇次多项式的对称复合结构，将区间变换为 $(0, 4)$，考查基本不等式求导数最值与端点二阶导保号性。',
          body: '已知函数 $f(x) = \\ln\\frac{x}{4-x} + ax + b(x-2)^3$（$x\\in(0,4)$）。<br>(1) 若 $b=0$ 且 $f\'(x)\\ge 0$ 在 $(0,4)$ 上恒成立，求实数 $a$ 的最小值；<br>(2) 证明：曲线 $y=f(x)$ 关于点 $(2, 2a)$ 中心对称；<br>(3) 若 $a=-1$，且 $f(x)>-2$ 当且仅当 $2<x<4$，求 $b$ 的取值范围。',
          answer: '(1) $a$ 的最小值为 $-1$；<br>(2) 证明详见解析；<br>(3) $b\\in \\left[-\\frac{1}{12}, +\\infty\\right)$。',
          solution: '【分步解析】<br>(1) 当 $b=0$ 时，$f\'(x)=\\frac{4}{x(4-x)}+a$。由基本不等式 $x(4-x)\\le 4$，得 $\\frac{4}{x(4-x)}\\ge 1$，故 $a\\ge -1$，最小值为 $-1$。<br>(2) 对任意 $x\\in(0,4)$，计算 $f(x)+f(4-x) = 4a$ 恒成立，故对称中心为 $(2, 2a)$。<br>(3) 当 $a=-1$ 时，$f(2)=2a=-2$。令 $t=x-2\\in(-2,2)$，$g(t)=f(t+2)+2 = \\ln\\frac{2+t}{2-t}-t+bt^3$。<br>求导得 $g\'(t)=\\frac{4}{4-t^2}-1+3bt^2 = t^2\\left(\\frac{1}{4-t^2}+3b\\right)$。<br>在 $t\\in(0,2)$ 上 $\\frac{1}{4-t^2} > \\frac{1}{4}$，仿母题讨论可得充要条件为 $\\frac{1}{4}+3b \\ge 0 \\iff b \\ge -\\frac{1}{12}$，即 $b\\in\\left[-\\frac{1}{12}, +\\infty\\right)$。'
        },
        inverse: {
          tag: '逆向探究：由对称性与单调性反求参数',
          intent: '逆向设问：已知函数图象具有特定的中心对称点且导函数具有指定切线斜率，反求未知系数 $a, c$，考查逆向推导与充要性验证。',
          body: '已知函数 $f(x) = \\ln\\frac{x}{2-x} + ax + c$（$x\\in(0,2)$）的图象关于点 $(1, 3)$ 中心对称，且当 $x=1$ 时曲线 $y=f(x)$ 的切线斜率为 $1$。<br>(1) 求实数 $a, c$ 的值；<br>(2) 求证：函数 $f(x)$ 在 $(0,2)$ 上为严格增函数。',
          answer: '(1) $a = -1, c = 4$；<br>(2) 证明详见解析。',
          solution: '【逆向分步解析】<br>(1) 由对称中心为 $(1, 3)$ 得 $f(1)=3$。求导得 $f\'(x)=\\frac{2}{x(2-x)}+a$，由 $f\'(1) = 2 + a = 1 \\implies a = -1$。代入 $f(1) = -1 + c = 3 \\implies c = 4$。<br>(2) 当 $a=-1$ 时，$f\'(x) = \\frac{2}{x(2-x)} - 1$。因为 $x\\in(0,2)$ 时 $0 < x(2-x) \\le 1$，所以 $\\frac{2}{x(2-x)}\\ge 2 > 1$，故 $f\'(x) \\ge 1 > 0$，函数在 $(0,2)$ 上严格单调递增。'
        },
        context: {
          tag: '情境建模：通信信道非线性失真与传输增益',
          intent: '将分式对数非线性函数映射至现代光纤通信信道动态响应模型，考查实际工程阈值的数学建模能力。',
          body: '在高速光通信模块中，光敏放大器的输出响应电压 $V(t)$ 与输入归一化光功率 $t\\in(0,2)$ 满足关系：$V(t) = \\ln\\frac{t}{2-t} - kt$（$k>0$ 为信道动态增益衰减系数）。<br>(1) 若放大器工作在无失真单调放大区（即对任意 $t\\in(0,2)$ 均有 $V\'(t)\\ge 0$），求增益衰减系数 $k$ 允许的最大值；<br>(2) 当 $k=1$ 时，求放大器在工作区间 $[\\frac{1}{2}, \\frac{3}{2}]$ 上的输出电压动态范围。',
          answer: '(1) $k$ 的最大值为 $2$；<br>(2) 动态范围为 $2\\ln 3 - 1$。',
          solution: '【工程建模分步解析】<br>(1) 求导得 $V\'(t) = \\frac{2}{t(2-t)} - k$。由于 $t(2-t)\\le 1$，$\\frac{2}{t(2-t)}\\ge 2$，要使 $V\'(t)\\ge 0$ 恒成立，需 $2-k\\ge 0 \\implies k\\le 2$，最大值为 $2$。<br>(2) 当 $k=1$ 时，$V\'(t) = \\frac{2}{t(2-t)} - 1 \\ge 1 > 0$，函数在 $[\\frac{1}{2}, \\frac{3}{2}]$ 上严格单调递增。故最小值为 $V(1/2) = -\\ln 3 - 1/2$，最大值为 $V(3/2) = \\ln 3 - 3/2$，动态范围为 $V(3/2)-V(1/2) = 2\\ln 3 - 1$。'
        },
        extension: {
          tag: '高阶拓展：导数单调性与迭代数列收敛速度',
          intent: '新高考19题压轴模式：将中心对称函数转化为不动点迭代动力系统，探究数列收敛与等比变换通项。',
          body: '已知函数 $f(x) = \\ln\\frac{x}{2-x} - 2x$（$x\\in(0,2)$）。<br>(1) 证明：$f(x)$ 在 $(0,2)$ 上单调递增，且有唯一零点 $x=1$；<br>(2) 设数列 $\\{x_n\\}$ 满足 $x_1\\in(0,1)$，$x_{n+1} = \\frac{x_n}{2-x_n}$（$n\\in\\mathbb{N}^*$），证明：数列 $\\{x_n\\}$ 严格单调递减且通项公式为 $x_n = \\frac{x_1}{(1-x_1)2^{n-1} + x_1}$；<br>(3) 证明：对任意正整数 $n$，都有 $\\frac{1}{2} x_n < x_{n+1} < x_n$。',
          answer: '(1)(2)(3) 证明详见解析。',
          solution: '【压轴拓展解析】<br>(1) $f\'(x) = \\frac{2}{x(2-x)} - 2 = \\frac{2(x-1)^2}{x(2-x)} \\ge 0$，仅在 $x=1$ 处导数为 0，故严格单调递增，且 $f(1)=0$ 为唯一零点。<br>(2) 取倒数变形：$\\frac{1}{x_{n+1}} = \\frac{2-x_n}{x_n} = \\frac{2}{x_n} - 1$。两边减 1 得 $\\frac{1}{x_{n+1}} - 1 = 2\\left(\\frac{1}{x_n} - 1\\right)$。故数列 $\\left\\{\\frac{1}{x_n}-1\\right\\}$ 为公比为 2 的等比数列，$\\frac{1}{x_n}-1 = \\left(\\frac{1}{x_1}-1\\right)2^{n-1}$，整理得 $x_n = \\frac{x_1}{(1-x_1)2^{n-1} + x_1}$。<br>(3) 因为 $x_1\\in(0,1)$，由通项知 $x_n\\in(0,1)$，故 $1 < 2-x_n < 2$，从而 $\\frac{1}{2} < \\frac{1}{2-x_n} < 1$，两边同乘 $x_n > 0$ 即得 $\\frac{1}{2}x_n < x_{n+1} < x_n$。'
        }
      }
    },
    {
      uid: 'GK-2024-new_gaokao_paper_1-16',
      paper_name: '2024年普通高等学校招生全国统一考试数学卷（新高考I卷）',
      track: '新高考',
      section: '解答题',
      category: '平面解析几何',
      subtags: ['平面解析几何', '椭圆标准方程', '离心率', '弦长公式', '三角形面积'],
      difficulty: '中档',
      score: 15,
      options: [],
      images: [],
      body: '已知 $A(0,3)$，$P\\left(3,\\frac{3}{2}\\right)$ 都在椭圆 $C:\\frac{x^2}{a^2}+\\frac{y^2}{b^2}=1$（$a>b>0$）上。<br>(1) 求 $C$ 的离心率；<br>(2) 过 $P$ 的直线 $l$ 交 $C$ 于另一点 $B$，且 $\\triangle ABP$ 的面积为 $9$，求 $l$ 的方程。',
      answer: '(1) 离心率 $e=\\frac{1}{2}$；<br>(2) 直线 $l$ 的方程为 $3x-2y-6=0$ 或 $x-2y=0$（即 $y=\\frac{3}{2}x-3$ 或 $y=\\frac{1}{2}x$）。',
      solution: '【详细解析与分步推导】<br><b>(1) 第一问：</b><br>将 $A(0,3)$ 代入椭圆方程得 $\\frac{0}{a^2}+\\frac{9}{b^2}=1 \\implies b^2=9$。<br>将 $P\\left(3, \\frac{3}{2}\\right)$ 代入得 $\\frac{9}{a^2}+\\frac{9/4}{9}=1 \\implies \\frac{9}{a^2}+\\frac{1}{4}=1 \\implies a^2=12$。<br>所以 $c = \\sqrt{a^2-b^2} = \\sqrt{12-9} = \\sqrt{3}$。<br>椭圆离心率 $e = \\frac{c}{a} = \\frac{\\sqrt{3}}{2\\sqrt{3}} = \\frac{1}{2}$。<br><br><b>(2) 第二问：</b><br>椭圆方程为 $\\frac{x^2}{12}+\\frac{y^2}{9}=1$，即 $3x^2+4y^2=36$。<br>先求直线 $AP$ 的方程与长度：$k_{AP} = \\frac{3/2 - 3}{3 - 0} = -\\frac{1}{2}$，故直线 $AP$ 的方程为 $x+2y-6=0$，且 $|AP| = \\sqrt{(3-0)^2 + (3/2-3)^2} = \\frac{3\\sqrt{5}}{2}$。<br>设点 $B(x_0, y_0)$ 到直线 $AP$ 的距离为 $d$，由 $S_{\\triangle ABP} = \\frac{1}{2}|AP|\\cdot d = 9$，得 $d = \\frac{18}{\\frac{3\\sqrt{5}}{2}} = \\frac{12}{\\sqrt{5}}$。<br>由点到直线距离公式得 $|x_0+2y_0-6| = 12$，即 $x_0+2y_0 = 18$（与椭圆无交点）或 $x_0+2y_0 = -6$。<br>将 $x_0 = -2y_0-6$ 代入 $3x_0^2+4y_0^2=36$ 得 $2y_0^2+9y_0+9=0 \\implies (y_0+3)(2y_0+3)=0$，解得 $B(0,-3)$ 或 $B\\left(-3, -\\frac{3}{2}\\right)$。<br>故直线 $l$ 的方程为 $3x-2y-6=0$ 或 $x-2y=0$。',
      variants: {
        param: {
          tag: '同构变式：参数变换与面积定值',
          intent: '保持椭圆焦点在 $x$ 轴并过两定点的几何骨架，变换尺度参数与面积约束，检验平行线距离法求三角形面积。',
          body: '已知椭圆 $C:\\frac{x^2}{a^2}+\\frac{y^2}{b^2}=1$（$a>b>0$）过点 $A(0,6)$ 和点 $P(6, 3)$。<br>(1) 求椭圆 $C$ 的标准方程及离心率；<br>(2) 过点 $P$ 作直线 $l$ 交椭圆于另一点 $B$，使 $\\triangle ABP$ 的面积为 $36$，求直线 $l$ 的方程。',
          answer: '(1) 方程为 $\\frac{x^2}{48}+\\frac{y^2}{36}=1$，$e=\\frac{1}{2}$；<br>(2) 直线 $l$ 的方程为 $3x-2y-12=0$ 或 $x-2y=0$。',
          solution: '【分步解析】<br>(1) 将 $A(0,6)$ 代入得 $b^2=36$；将 $P(6,3)$ 代入得 $\\frac{36}{a^2}+\\frac{9}{36}=1 \\implies a^2=48$。故椭圆方程为 $\\frac{x^2}{48}+\\frac{y^2}{36}=1$，离心率 $e=\\frac{1}{2}$。<br>(2) 直线 $AP$ 的方程为 $x+2y-12=0$，$|AP|=3\\sqrt{5}$。由 $S_{\\triangle ABP}=36$ 得 $|x_0+2y_0-12|=24$，结合椭圆边界得 $x_0+2y_0=-12$，联立解得 $B(0,-6)$ 或 $B(-6,-3)$，直线 $l$ 的方程为 $3x-2y-12=0$ 或 $x-2y=0$。'
        },
        inverse: {
          tag: '逆向探究：由面积极值反求椭圆动点位置',
          intent: '逆向设问：已知固定弦 $AP$，探究椭圆上动点 $B$ 使得 $\\triangle ABP$ 面积取得最大值时的坐标与切线斜率。',
          body: '已知椭圆 $C:\\frac{x^2}{12}+\\frac{y^2}{9}=1$ 上两点 $A(0,3)$，$P\\left(3,\\frac{3}{2}\\right)$。若点 $B$ 是椭圆 $C$ 下半部分上的动点，求 $\\triangle ABP$ 面积的最大值及此时点 $B$ 的坐标。',
          answer: '最大面积为 $3\\sqrt{3}+\\frac{9}{2}$，此时点 $B\\left(-\\sqrt{3}, -\\frac{3\\sqrt{3}}{2}\\right)$。',
          solution: '【逆向分步解析】<br>直线 $AP$ 的方程为 $x+2y-6=0$，弦长 $|AP|=\\sqrt{3^2+(-\\frac{3}{2})^2}=\\frac{3\\sqrt{5}}{2}$。<br>设与直线 $AP$ 平行的椭圆下侧切线为 $x+2y+m=0$（$m>0$）。将 $x=-2y-m$ 代入 $3x^2+4y^2=36$，整理得 $16y^2+12my+3m^2-36=0$。<br>令判别式 $\\Delta = (12m)^2 - 4\\times 16(3m^2-36) = -48m^2 + 2304 = 0$，解得 $m^2=48$，因 $m>0$，故 $m=4\\sqrt{3}$。<br>此时切点 $B(x_0, y_0)$ 满足 $y_0 = -\\frac{12m}{2\\times 16} = -\\frac{3m}{8} = -\\frac{3\\sqrt{3}}{2}$，$x_0 = -2y_0 - m = 3\\sqrt{3} - 4\\sqrt{3} = -\\sqrt{3}$，即 $B\\left(-\\sqrt{3}, -\\frac{3\\sqrt{3}}{2}\\right)$（验算：$\\frac{3}{12}+\\frac{27/4}{9}=\\frac{1}{4}+\\frac{3}{4}=1$，在椭圆上）。<br>最大距离 $d_{\\max} = \\frac{|-4\\sqrt{3}-6|}{\\sqrt{1^2+2^2}} = \\frac{6+4\\sqrt{3}}{\\sqrt{5}}$，故最大面积 $S_{\\max} = \\frac{1}{2}\\cdot\\frac{3\\sqrt{5}}{2}\\cdot\\frac{6+4\\sqrt{3}}{\\sqrt{5}} = \\frac{3}{4}(6+4\\sqrt{3}) = 3\\sqrt{3}+\\frac{9}{2}$。'
        },
        context: {
          tag: '情境建模：雷达测控基站与椭圆搜索截面',
          intent: '将平面圆锥曲线弦长与面积问题引入地面双基站雷达协同探测区面积评估，强化几何直观。',
          body: '在区域防空雷达网中，主雷达站 $A$ 位于坐标 $(0,3)$，副雷达站 $P$ 位于 $(3, 1.5)$（单位：十公里）。监测目标 $B$ 运行在椭圆轨道 $C: \\frac{x^2}{12}+\\frac{y^2}{9}=1$ 上。当两雷达站与目标点 $B$ 构成的三角形侦测区面积恰好为 $9$（百平方公里）时，求副雷达站 $P$ 指向目标点 $B$ 的视线直线方程。',
          answer: '视线直线 $PB$ 的方程为 $3x-2y-6=0$ 或 $x-2y=0$。',
          solution: '【雷达测控建模】将雷达站坐标与椭圆轨道方程联立，由母题第 (2) 问平行线距离法求得目标点 $B$ 坐标为 $(0,-3)$ 或 $(-3,-1.5)$，对应视线方程为 $3x-2y-6=0$ 或 $x-2y=0$。'
        },
        extension: {
          tag: '高阶拓展：动弦中点轨迹与定值性质',
          intent: '新高考压轴拓展模式：探究过椭圆上定点弦的中点轨迹方程，考查点差法与参数消元。',
          body: '在椭圆 $C: \\frac{x^2}{12}+\\frac{y^2}{9}=1$ 中，过点 $P\\left(3, \\frac{3}{2}\\right)$ 作动弦 $MN$。<br>(1) 求动弦 $MN$ 的中点 $Q$ 的轨迹方程；<br>(2) 若点 $B_1(0,-3), B_2\\left(-3,-\\frac{3}{2}\\right)$，证明：$\\triangle AB_1P$ 与 $\\triangle AB_2P$ 面积相等且 $B_1B_2 \\parallel AP$。',
          answer: '(1) 轨迹方程为 $\\frac{(x-3/2)^2}{3} + \\frac{(y-3/4)^2}{9/4} = 1$（除去点 $P$）；<br>(2) 证明详见解析。',
          solution: '【高阶解析几何拓展】(1) 设 $M(x_1, y_1), N(x_2, y_2)$，中点 $Q(x,y)$。由点差法化简得 $3x(x-3)+4y(y-3/2)=0$，配方得 $\\frac{(x-3/2)^2}{3}+\\frac{(y-3/4)^2}{9/4}=1$。<br>(2) 计算斜率 $k_{B_1B_2} = -\\frac{1}{2} = k_{AP}$，故 $B_1B_2 \\parallel AP$，同底等高面积相等。'
        }
      }
    },
    {
      uid: 'GK-2024-new_gaokao_paper_1-17',
      paper_name: '2024年普通高等学校招生全国统一考试数学卷（新高考I卷）',
      track: '新高考',
      section: '解答题',
      category: '立体几何与空间向量',
      subtags: ['立体几何与空间向量', '线面平行', '线面垂直', '二面角', '空间直角坐标系'],
      difficulty: '中档',
      score: 15,
      options: [],
      images: [],
      body: '四棱锥 $P-ABCD$ 中，$PA\\perp$ 底面 $ABCD$，且 $PA=AC=2$，$BC=1$，$AB=\\sqrt{3}$。<br>(1) 若 $AD\\perp PB$，证明 $AD\\parallel$ 平面 $PBC$；<br>(2) 若 $AD\\perp DC$，且二面角 $A-CP-D$ 的正弦值为 $\\frac{\\sqrt{42}}{7}$，求 $AD$。',
      answer: '(1) 证明详见解析；<br>(2) $AD = \\sqrt{3}$。',
      solution: '【详细解析与分步推导】<br><b>(1) 第一问：</b><br>因为 $PA\\perp$ 底面 $ABCD$，所以 $PA\\perp AD$。又 $AD\\perp PB$，$PA\\cap PB=P$，故 $AD\\perp$ 平面 $PAB$，从而 $AD\\perp AB$。在 $\\triangle ABC$ 中，$AB^2+BC^2=4=AC^2$，故 $BC\\perp AB$。在同一平面内 $AD\\parallel BC$，又 $AD\\not\\subset$ 平面 $PBC$，故 $AD\\parallel$ 平面 $PBC$。<br><br><b>(2) 第二问：</b><br>设 $AD=t\\in(0,2)$，则 $DC=\\sqrt{4-t^2}$。以 $D$ 为原点建系得平面 $ACP$ 法向量 $\\boldsymbol{n}_1=(\\sqrt{4-t^2}, t, 0)$，平面 $CPD$ 法向量 $\\boldsymbol{n}_2=(2, 0, -t)$。由 $|\\cos\\langle\\boldsymbol{n}_1, \\boldsymbol{n}_2\\rangle|=\\frac{\\sqrt{4-t^2}}{\\sqrt{4+t^2}}=\\frac{\\sqrt{7}}{7}$，解得 $t^2=3 \\implies AD=\\sqrt{3}$。',
      variants: {
        param: {
          tag: '同构变式：底面尺度调整与二面角余弦求解',
          intent: '保持直四棱锥与直角三角形底面结构，给定 $AD$ 长度求二面角余弦值，考查空间直角坐标系与法向量运算。',
          body: '四棱锥 $P-ABCD$ 中，$PA\\perp$ 平面 $ABCD$，$PA=AC=2$，$BC=1$，$AB=\\sqrt{3}$。<br>(1) 若 $AD\\perp PB$，证明：$AD\\parallel BC$；<br>(2) 若 $AD\\perp CD$ 且 $AD=\\sqrt{2}$，求二面角 $A-CP-D$ 的余弦值。',
          answer: '(1) 证明见解析；<br>(2) 二面角 $A-CP-D$ 的余弦值为 $\\frac{\\sqrt{3}}{3}$。',
          solution: '【分步解析】<br>(1) 仿母题证得 $AD\\perp AB$ 且 $BC\\perp AB$，故 $AD\\parallel BC$。<br>(2) 当 $AD=t=\\sqrt{2}$ 时，由母题法向量公式得 $|\\cos\\theta| = \\frac{\\sqrt{4-t^2}}{\\sqrt{4+t^2}} = \\frac{\\sqrt{2}}{\\sqrt{6}} = \\frac{\\sqrt{3}}{3}$。'
        },
        inverse: {
          tag: '逆向探究：已知二面角反求几何体高',
          intent: '将“已知几何尺寸求二面角”逆转为“已知二面角大小，反求侧棱 $PA$ 的高度”，考查三垂线定理与空间向量。',
          body: '四棱锥 $P-ABCD$ 中，$PA\\perp$ 底面 $ABCD$，$AD\\perp CD$，$AC=2$，$AD=\\sqrt{3}$。若二面角 $P-CD-A$ 的平面角大小为 $60^\\circ$，求侧棱 $PA$ 的长。',
          answer: '$PA = 3$。',
          solution: '【逆向分步解析】由三垂线定理知 $PD\\perp CD$，故 $\\angle PDA = 60^\\circ$，在 $\\text{Rt}\\triangle PAD$ 中，$PA = AD\\tan 60^\\circ = \\sqrt{3}\\times\\sqrt{3} = 3$。'
        },
        context: {
          tag: '情境建模：现代立体光伏屋顶采光倾角',
          intent: '将四棱锥模型映射为节能建筑多面采光顶棚结构，计算太阳能电池板安装平面的法向量夹角。',
          body: '某绿色科技园区展厅顶部为四棱锥 $P-ABCD$ 钢结构模型。底面 $ABCD$ 为水平采光面，$PA\\perp$ 底面，测得 $PA=AC=2\\text{m}, BC=1\\text{m}, AB=\\sqrt{3}\\text{m}$。工程规范要求侧面 $PCD$ 与水平底面的夹角余弦值在 $[0.5, 0.7]$ 区间内。当 $AD=\\sqrt{2}\\text{m}$ 且 $AD\\perp CD$ 时，检验该设计是否符合工程要求。',
          answer: '符合工程要求（夹角余弦值为 $\\frac{\\sqrt{3}}{3} \\approx 0.577\\in [0.5, 0.7]$）。',
          solution: '【工程采光建模】$\\angle PDA$ 为所求二面角平面角，$PD=\\sqrt{6}$，故 $\\cos\\angle PDA = \\frac{\\sqrt{2}}{\\sqrt{6}} = \\frac{\\sqrt{3}}{3}\\approx 0.577\\in[0.5,0.7]$，符合规范。'
        },
        extension: {
          tag: '高阶拓展：外接球半径与体积最值探究',
          intent: '增加外接球探究：考查共斜边直角三角形外接球模型与表面积计算。',
          body: '在原四棱锥 $P-ABCD$ 中，$PA\\perp$ 底面 $ABCD$，$PA=AC=2, BC=1, AB=\\sqrt{3}$，且 $AD\\perp DC, AD=\\sqrt{3}$：<br>(1) 证明：$P, A, B, C, D$ 五点在同一球面上；<br>(2) 求该四棱锥 $P-ABCD$ 外接球的表面积。',
          answer: '(1) 证明详见解析；<br>(2) 外接球表面积为 $8\\pi$。',
          solution: '【外接球高阶拓展】(1) 取 $PC$ 中点 $O$，易证 $\\triangle PAC, \\triangle PBC, \\triangle PDC$ 均以 $PC$ 为斜边，五点共球。<br>(2) $PC=\\sqrt{8}=2\\sqrt{2}$，半径 $R=\\sqrt{2}$，表面积 $S=4\\pi R^2=8\\pi$。'
        }
      }
    },
    {
      uid: 'GK-2024-new_gaokao_paper_1-19',
      paper_name: '2024年普通高等学校招生全国统一考试数学卷（新高考I卷）',
      track: '新高考',
      section: '解答题',
      category: '数列',
      subtags: ['创新数列', '可分数列', '整除性', '数学归纳法', '组合构造'],
      difficulty: '压轴',
      score: 17,
      options: [],
      images: [],
      body: '设 $m$ 为正整数，数列 $a_1, a_2, \\dots, a_{4m+2}$ 是公差不为 $0$ 的等差数列。若从中删去两项 $a_i$ 和 $a_j$（$i<j$）后剩余的 $4m$ 项可被平均分为 $m$ 组，且每组的 $4$ 个数都能构成等差数列，则称数列 $a_1, a_2, \\dots, a_{4m+2}$ 是 $(i,j)$-可分数列。<br>(1) 写出所有的 $(i,j)$（$1\\le i<j\\le 6$），使数列 $a_1, a_2, \\dots, a_6$ 是 $(i,j)$-可分数列；<br>(2) 当 $m\\ge 3$ 时，证明：数列 $a_1, a_2, \\dots, a_{4m+2}$ 是 $(2,13)$-可分数列；<br>(3) 从 $1, 2, \\dots, 4m+2$ 中一次任取两个数 $i$ 和 $j$（$i<j$），记数列 $a_1, a_2, \\dots, a_{4m+2}$ 是 $(i,j)$-可分数列的概率为 $P_m$，证明：$P_m > \\frac{1}{8}$。',
      answer: '(1) $(1,2)$，$(1,6)$，$(5,6)$；<br>(2) 证明详见解析；<br>(3) 证明详见解析。',
      solution: '【详细解析与分步推导】<br><b>(1) 第一问：</b>所有满足条件的 $(i,j)$ 为 $(1,2)$，$(1,6)$，$(5,6)$。<br><b>(2) 第二问：</b>当 $m=3$ 时，删去 $2, 13$ 后剩余 $12$ 个数分为 $\\{1,4,7,10\\}, \\{3,6,9,12\\}, \\{5,8,11,14\\}$；当 $m>3$ 时，后续 $4(m-3)$ 项按连续 $4$ 项分组即可。<br><b>(3) 第三问：</b>计入 $i=4u+1, j=4v+2$ 及交错分组数对，总可分数对数 $N_m \\ge m^2+2m+1 > \\frac{(2m+1)(4m+1)}{8}$，故 $P_m > \\frac{1}{8}$。',
      variants: {
        param: {
          tag: '同构变式：低阶可分结构探究',
          intent: '将数列规模设定为 $10$ 项（$m=2$），探究删去两项后分为两组等差数列的所有可能解，训练分类讨论枚举。',
          body: '设数列 $a_1, a_2, \\dots, a_{10}$ 是公差不为 0 的等差数列。若删去两项 $a_i, a_j$（$i<j$）后剩余 8 项可分为两组每组 4 个数均成等差数列，称其为 $(i,j)$-可分数列。<br>(1) 验证 $(2, 9)$ 是否为可分数对；<br>(2) 若划分的两组公差均等于原数列公差，求所有可能的数对 $(i,j)$。',
          answer: '(1) 是可分数对；<br>(2) $(1,2), (1,6), (1,10), (5,6), (5,10), (9,10)$。',
          solution: '【分步解析】<br>(1) 删去 $2, 9$ 后可分为 $\\{1,3,5,7\\}$ 和 $\\{4,6,8,10\\}$，公差均为 $2$，是可分数对。<br>(2) 删去项必满足 $i\\in\\{1,5,9\\}, j\\in\\{2,6,10\\}$ 且 $i<j$，共 $6$ 对。'
        },
        inverse: {
          tag: '逆向探究：已知可分性求下标同余约束',
          intent: '逆向设计：给定删去位置 $(1, j)$，逆推剩余元素能划分为连续 $4$ 项等差子集时 $j$ 必须满足的模 $4$ 同余条件。',
          body: '设数列 $a_1, a_2, \\dots, a_{4m+2}$ 为 $(1, j)$-可分数列，且删去 $a_1, a_j$ 后剩余的 $4m$ 项恰好可划分为 $m$ 个公差均等于原数列公差 $d$ 的 4 元等差子集。求证：$j \\equiv 2 \\pmod 4$。',
          answer: '证明详见解析。',
          solution: '【逆向分步解析】不妨设 $a_k=k$。每个连续 $4$ 元子集之和 $\\equiv 2 \\pmod 4$，$m$ 组之和 $\\equiv 2m \\pmod 4$。全数列和 $\\equiv 2m+3 \\pmod 4$，删去 $1$ 和 $j$ 后得 $2m+2-j \\equiv 2m \\pmod 4 \\implies j \\equiv 2 \\pmod 4$。'
        },
        context: {
          tag: '情境建模：分布式节点任务分片分组',
          intent: '将创新数列的可分划分映射为分布式网络计算节点的无碰撞均匀任务分发，强化离散应用。',
          body: '在某分布式共识网络中，共有 $4m+2$ 个按顺序编号的验证节点。隔离 2 个故障信标节点后，剩余 $4m$ 个节点必须均分为 $m$ 个验证分片，且每个分片内的 4 个节点编号成等差数列。针对 $m=3$（共 14 个节点），若 2 号与 13 号节点被隔离，请给出一种合法的 3 分片节点分配方案。',
          answer: '分片一 $\\{1,4,7,10\\}$，分片二 $\\{3,6,9,12\\}$，分片三 $\\{5,8,11,14\\}$。',
          solution: '【分片建模】按模 $3$ 同余类分为 $\\{1,4,7,10\\}, \\{3,6,9,12\\}, \\{5,8,11,14\\}$，每组公差均为 $3$。'
        },
        extension: {
          tag: '高阶拓展：三元等差子集可分性',
          intent: '将 $4$ 元等差子集推广为 $3$ 元等差子集（$3m+2$ 项数列），探究可分数对的构造规律。',
          body: '设 $m$ 为正整数，数列 $1, 2, \\dots, 3m+2$ 中删去两项 $i, j$（$i<j$）后，若剩余 $3m$ 项可分为 $m$ 组且每组 3 个数都成等差数列，则称其为 $(i,j)$-三元可分数列。<br>(1) 当 $m=1$ 时，写出所有使 $1,2,3,4,5$ 为 $(i,j)$-三元可分数列的数对 $(i,j)$；<br>(2) 证明：对任意正整数 $m$，凡满足 $i=3u+1, j=3v+2$（$0\\le u\\le v\\le m$）的数对 $(i,j)$ 均为三元可分数对。',
          answer: '(1) $(1,2), (1,5), (4,5), (2,4)$；<br>(2) 证明详见解析。',
          solution: '【高阶拓展】(1) 共 $4$ 对：$(1,2), (1,5), (4,5), (2,4)$。<br>(2) 删去 $i,j$ 后三段长度分别为 $3u, 3(v-u), 3(m-v)$，均为 $3$ 的倍数，每连续 $3$ 项分组即可。'
        }
      }
    },
    {
      uid: 'GK-2023-new_gaokao_paper_1-21',
      paper_name: '2023年普通高等学校招生全国统一考试数学卷（新高考I卷）',
      track: '新高考',
      section: '解答题',
      category: '概率与统计',
      subtags: ['全概率公式', '马尔可夫链', '二项分布', '数学期望', '递推数列'],
      difficulty: '压轴',
      score: 12,
      options: [],
      images: [],
      body: '甲乙两人投篮，每次由其中一人投篮，规则如下：若命中则此人继续投篮，若未命中则换为对方投篮。无论之前投篮情况如何，甲每次投篮的命中率均为 $0.6$，乙每次投篮的命中率均为 $0.8$。由抽签确定第一次投篮的人选，第一次投篮的人是甲，乙的概率各为 $0.5$。<br>(1) 求第二次投篮的人是乙的概率；<br>(2) 求第 $i$ 次投篮的人是甲的概率；<br>(3) 记前 $n$ 次投篮中甲投篮的次数为 $Y$，求 $E(Y)$。',
      answer: '(1) $0.6$；<br>(2) $P(A_i) = \\frac{1}{3} + \\frac{1}{6}\\left(\\frac{2}{5}\\right)^{i-1}$；<br>(3) $E(Y) = \\frac{n}{3} + \\frac{5}{18}\\left[1 - \\left(\\frac{2}{5}\\right)^n\\right]$。',
      solution: '【详细解析与分步推导】<br><b>(1) 第一问：</b>$P(\\overline{A_2}) = 0.5\\times 0.4 + 0.5\\times 0.8 = 0.6$。<br><b>(2) 第二问：</b>$P(A_i) = 0.4 P(A_{i-1}) + 0.2$，构造等比数列得 $P(A_i) = \\frac{1}{3} + \\frac{1}{6}\\left(\\frac{2}{5}\\right)^{i-1}$。<br><b>(3) 第三问：</b>由期望线性性 $E(Y) = \\sum_{i=1}^n P(A_i) = \\frac{n}{3} + \\frac{5}{18}\\left[1 - \\left(\\frac{2}{5}\\right)^n\\right]$。',
      variants: {
        param: {
          tag: '同构变式：概率参数与初始条件调整',
          intent: '调整甲乙命中率参数（甲 $0.7$，乙 $0.5$），考查状态转移方程推导与通项求解。',
          body: '甲乙两人轮流投篮，规则相同。甲每次命中率为 $0.7$，乙每次命中率为 $0.5$。第一次由甲投篮的概率为 $0.6$。<br>(1) 求第二次投篮人是甲的概率；<br>(2) 求第 $n$ 次投篮人是甲的概率通项。',
          answer: '(1) $P(A_2) = 0.62$；<br>(2) $P(A_n) = \\frac{5}{8} - \\frac{1}{40}(0.2)^{n-1}$。',
          solution: '【分步解析】转移关系 $P(A_n) = 0.7 P(A_{n-1}) + 0.5(1-P(A_{n-1})) = 0.2 P(A_{n-1}) + 0.5$，不动点为 $\\frac{5}{8}$，从而 $P(A_n) = \\frac{5}{8} - \\frac{1}{40}(0.2)^{n-1}$。'
        },
        inverse: {
          tag: '逆向探究：由稳态极限概率反求单次命中率',
          intent: '逆向设问：已知长期投篮中两人所占比例的极限分布（稳态），反求选手的命中率参数关系。',
          body: '甲乙两人依相同换人规则投篮。已知甲的命中率为 $p_1$（$0<p_1<1$），乙的命中率为 $p_2$（$0<p_2<1$）。若长期投篮后甲投篮的极限概率为 $\\frac{1}{4}$，求 $p_1$ 与 $p_2$ 满足的代数关系式。',
          answer: '$3p_2 - p_1 = 2$（即 $1 - p_1 = 3(1 - p_2)$，甲失误率与乙失误率之比为 $3:1$）。',
          solution: '【逆向分步推导】<br>令稳态极限概率 $\\pi_1 = \\frac{1}{4}$，由状态转移稳态方程 $\\pi_1 = \\pi_1 p_1 + (1-\\pi_1)(1-p_2)$，整理得 $\\pi_1(1-p_1) = (1-\\pi_1)(1-p_2)$。<br>代入 $\\pi_1 = \\frac{1}{4}$ 得 $\\frac{1}{4}(1-p_1) = \\frac{3}{4}(1-p_2) \\implies 1 - p_1 = 3(1-p_2) \\implies 3p_2 - p_1 = 2$。<br>其直观含义为：甲的失误率 $1-p_1$ 与乙的失误率 $1-p_2$ 之比为 $3:1$。'
        },
        context: {
          tag: '情境建模：网络通信主备服务器主从热备切换',
          intent: '将状态转移模型映射为云计算主备集群心跳检测与负载处理转移机制，考查实际应用。',
          body: '某云计算中心设有主节点 A 与从节点 B。每个周期由当前承载节点处理任务，若任务处理成功则继续由其处理，若超时失败则切换至另一节点。已知 A 处理成功率为 $0.9$，B 处理成功率为 $0.95$。初始时 A, B 承载概率各为 $0.5$。<br>(1) 计算第 2 个周期由主节点 A 处理任务的概率；<br>(2) 评估系统运行足够长时间后，主节点 A 承受的平均负载比例。',
          answer: '(1) 概率为 $0.475$；<br>(2) 平均负载比例为 $\\frac{1}{3}$。',
          solution: '【主从热备建模解析】状态转移递推式 $P(A_n) = 0.85 P(A_{n-1}) + 0.05$，故 $P(A_2) = 0.475$，稳态极限比为 $\\frac{0.05}{1-0.85} = \\frac{1}{3}$。'
        },
        extension: {
          tag: '高阶拓展：三人轮换状态转移与马尔可夫链',
          intent: '新高考19题压轴模式：将两人对抗扩展为三人轮流博弈，考查三阶状态转移与对称稳态。',
          body: '甲、乙、丙三人依规则投篮：命中者继续投，未命中则等可能轮换至另两人中的一人。设甲命中率 $0.6$，乙、丙命中率均为 $0.8$。<br>(1) 设第 $n$ 次由甲投篮的概率为 $p_n$，证明：$p_{n+1} = 0.5 p_n + 0.1$（$n\\in\\mathbb{N}^*$）；<br>(2) 若第一次由甲投篮，求 $p_n$ 的通项公式及 $\\lim_{n\\to\\infty} p_n$。',
          answer: '(1) 证明见解析；<br>(2) $p_n = \\frac{1}{5} + \\frac{4}{5}\\left(\\frac{1}{2}\\right)^{n-1}$，$\\lim_{n\\to\\infty} p_n = \\frac{1}{5}$。',
          solution: '【马尔可夫转移高阶拓展】(1) $p_{n+1} = 0.6p_n + 0.2\\times 0.5(1-p_n) = 0.5p_n + 0.1$。<br>(2) 构造 $p_{n+1}-\\frac{1}{5} = \\frac{1}{2}\\left(p_n-\\frac{1}{5}\\right)$，结合 $p_1=1$ 得 $p_n = \\frac{1}{5} + \\frac{4}{5}\\left(\\frac{1}{2}\\right)^{n-1}$，极限为 $\\frac{1}{5}$。'
        }
      }
    },
    {
      uid: 'GK-2024-new_gaokao_paper_1-15',
      paper_name: '2024年普通高等学校招生全国统一考试数学卷（新高考I卷）',
      track: '新高考',
      section: '解答题',
      category: '三角函数与解三角形',
      subtags: ['正弦定理', '余弦定理', '三角恒等变换', '三角形面积', '边角互化'],
      difficulty: '基础',
      score: 13,
      options: [],
      images: [],
      body: '记 $\\triangle ABC$ 的内角 $A, B, C$ 的对边分别为 $a, b, c$，已知 $\\sin C = \\sqrt{2}\\cos B$，$a^2+b^2-c^2=\\sqrt{2}ab$。<br>(1) 求 $B$；<br>(2) 若 $\\triangle ABC$ 的面积为 $3+\\sqrt{3}$，求 $c$。',
      answer: '(1) $B = \\frac{\\pi}{3}$；<br>(2) $c = 2\\sqrt{2}$。',
      solution: '【详细解析与分步推导】<br><b>(1) 第一问：</b>由余弦定理 $\\cos C = \\frac{\\sqrt{2}}{2} \\implies C = \\frac{\\pi}{4}$，代入得 $\\cos B = \\frac{1}{2} \\implies B = \\frac{\\pi}{3}$。<br><b>(2) 第二问：</b>$A = \\frac{5\\pi}{12}$，由正弦定理 $a = \\frac{\\sqrt{3}+1}{2}c$，代入面积公式 $\\frac{3+\\sqrt{3}}{8}c^2 = 3+\\sqrt{3} \\implies c = 2\\sqrt{2}$。',
      variants: {
        param: {
          tag: '同构变式：角参数微调与外接圆半径求解',
          intent: '保持余弦定理求角与正弦定理面积公式联立模型，调整正弦比例关系，考查基础边角代换。',
          body: '在 $\\triangle ABC$ 中，$a,b,c$ 分别为角 $A,B,C$ 的对边。已知 $a^2+b^2-c^2=ab$，且 $\\sin C = \\sqrt{3}\\cos A$。<br>(1) 求角 $A$ 和角 $C$；<br>(2) 若 $\\triangle ABC$ 的面积为 $\\frac{\\sqrt{3}}{2}$，求边 $c$ 及外接圆半径 $R$。',
          answer: '(1) $C = \\frac{\\pi}{3}, A = \\frac{\\pi}{3}$；<br>(2) $c = \\sqrt{2}$，外接圆半径 $R = \\frac{\\sqrt{6}}{3}$。',
          solution: '【分步解析】<br>(1) $\\cos C = \\frac{1}{2} \\implies C = \\frac{\\pi}{3}$，进而 $\\cos A = \\frac{1}{2} \\implies A = \\frac{\\pi}{3}$。<br>(2) 等边三角形面积 $\\frac{\\sqrt{3}}{4}c^2 = \\frac{\\sqrt{3}}{2} \\implies c = \\sqrt{2}$，$R = \\frac{c}{2\\sin C} = \\frac{\\sqrt{6}}{3}$。'
        },
        inverse: {
          tag: '逆向探究：已知面积与余弦定理项反求内角',
          intent: '将“已知角度求面积”逆转为“已知三角形面积与余弦定理项之比，反求特定角”。',
          body: '在 $\\triangle ABC$ 中，已知面积 $S = \\frac{\\sqrt{3}}{2}$，且 $a^2+b^2-c^2 = 2$。求角 $C$ 的大小。',
          answer: '角 $C = \\frac{\\pi}{3}$。',
          solution: '【逆向分步推导】由 $ab\\sin C = \\sqrt{3}$ 与 $ab\\cos C = 1$ 相除得 $\\tan C = \\sqrt{3}$，故 $C = \\frac{\\pi}{3}$。'
        },
        context: {
          tag: '情境建模：无人机航测两岸基准点测距',
          intent: '将解三角形模型融入无人机森林火灾侦测航线角与基线测距，考查几何应用素养。',
          body: '某林业无人机巡护航线中，观测站 $A, B$ 位于地面两端，无人机位于空域 $C$ 点。测得视线夹角满足 $\\cos C = \\frac{\\sqrt{2}}{2}$，地面两站间距 $c = 2\\sqrt{2}\\text{km}$，且两观测站视线张角满足 $\\sin C = \\sqrt{2}\\cos B$。<br>(1) 确定无人机与地面站点构成的 $\\triangle ABC$ 各内角大小；<br>(2) 计算航测三角侦测覆盖区域的面积。',
          answer: '(1) $B = 60^\\circ, C = 45^\\circ, A = 75^\\circ$；<br>(2) 侦测覆盖面积为 $(3+\\sqrt{3})\\text{km}^2$。',
          solution: '【无人机航测建模】$C=45^\\circ, B=60^\\circ, A=75^\\circ$，由正弦定理求得 $a=\\sqrt{6}+\\sqrt{2}$，面积 $S = 3+\\sqrt{3}$。'
        },
        extension: {
          tag: '高阶拓展：角平分线长与等面积分割法',
          intent: '引入内角平分线长求解，考查等面积分割法与三角恒等变换。',
          body: '在原 $\\triangle ABC$ 条件下（$\\sin C = \\sqrt{2}\\cos B, a^2+b^2-c^2=\\sqrt{2}ab$，面积为 $3+\\sqrt{3}$）：<br>(1) 求角 $B$ 与边 $c$；<br>(2) 设角 $B$ 的平分线交 $AC$ 于点 $D$，求线段 $BD$ 的长。',
          answer: '(1) $B = \\frac{\\pi}{3}, c = 2\\sqrt{2}$；<br>(2) $BD = 2\\sqrt{2}$。',
          solution: '【角平分线高阶拓展】利用等面积分割法 $3+\\sqrt{3} = \\frac{1}{2}(a+c)\\cdot BD\\cdot\\sin\\frac{B}{2} = \\frac{\\sqrt{6}(1+\\sqrt{3})}{4}BD$，解得 $BD = 2\\sqrt{2}$。'
        }
      }
    }
  ];

  function loadCuratedAdaptation(idx) {
    ++state.requestSeq.adaptor;
    if (state.controllers.adaptor) {
      state.controllers.adaptor.abort();
      state.controllers.adaptor = null;
    }
    const item = CURATED_MOTHER_QUESTIONS[idx] || CURATED_MOTHER_QUESTIONS[0];
    state.currentAdaptorMother = item;

    for (let i = 0; i < CURATED_MOTHER_QUESTIONS.length; i++) {
      const btn = document.getElementById(`curated-btn-${i}`);
      if (!btn) continue;
      if (i === idx) {
        btn.className = 'curated-btn px-2.5 py-1.5 bg-indigo-50 text-indigo-700 border border-indigo-200 rounded-lg font-semibold transition-all shadow-sm';
      } else {
        btn.className = 'curated-btn px-2.5 py-1.5 bg-slate-100 hover:bg-indigo-50 hover:text-indigo-700 border border-slate-200 rounded-lg text-slate-700 font-medium transition-all';
      }
    }
    renderMotherAndVariant();
  }

  async function loadCustomUidAdaptation() {
    const input = document.getElementById('adaptor-custom-uid');
    const uid = input ? input.value.trim() : '';
    if (!uid) {
      showToast('请输入需要改编的试题 UID（例如 GK-2026-national_paper_1-19）', 'warning');
      return;
    }
    await openAdaptorForQuestion(uid);
  }

  async function openAdaptorForQuestion(uid, preloadedQ = null) {
    const reqId = ++state.requestSeq.adaptor;
    if (state.controllers.adaptor) {
      state.controllers.adaptor.abort();
      state.controllers.adaptor = null;
    }

    closeFullPaperModal();
    switchTab('adaptor', true);

    const curatedIdx = CURATED_MOTHER_QUESTIONS.findIndex(m => m.uid === uid);
    if (curatedIdx !== -1) {
      loadCuratedAdaptation(curatedIdx);
      return;
    }

    let q = preloadedQ || findQuestionAcrossState(uid, 'explorer');
    if (!q) {
      const controller = new AbortController();
      state.controllers.adaptor = controller;
      try {
        const res = await fetch(`/api/question?uid=${encodeURIComponent(uid)}`, { signal: controller.signal });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        q = await res.json();
      } catch (err) {
        if (err.name === 'AbortError' || controller.signal.aborted || reqId !== state.requestSeq.adaptor) return;
        console.warn('Failed to fetch single question for adaptor:', err);
      }
      if (reqId !== state.requestSeq.adaptor) return;
    }

    if (!q || !q.uid) {
      showToast(`未能载入试题 [${uid}]，请检查题号输入是否准确`, 'error');
      return;
    }

    // Deselect curated highlights
    for (let i = 0; i < CURATED_MOTHER_QUESTIONS.length; i++) {
      const btn = document.getElementById(`curated-btn-${i}`);
      if (btn) btn.className = 'curated-btn px-2.5 py-1.5 bg-slate-100 hover:bg-indigo-50 hover:text-indigo-700 border border-slate-200 rounded-lg text-slate-700 font-medium transition-all';
    }

    state.currentAdaptorMother = buildDynamicMotherAndVariants(q);
    renderMotherAndVariant();
  }

  /**
   * Builds structured adaptation templates from DB `q.adaptation`
   * (adaptable_parameters, variation_strategies, core_invariants, sample_derivative_direction)
   * without EVER slicing raw HTML/LaTeX mid-token!
   */
  function buildDynamicMotherAndVariants(q) {
    const cat = q.category || q.primary_category || '函数与导数';
    const isChoice = Array.isArray(q.options) && q.options.length > 0;
    const bodyText = q.body || '';
    const adapt = (q.adaptation && typeof q.adaptation === 'object') ? q.adaptation : {};
    const params = Array.isArray(adapt.adaptable_parameters) ? adapt.adaptable_parameters : [];
    const strategies = Array.isArray(adapt.variation_strategies) ? adapt.variation_strategies : [];
    const invariants = Array.isArray(adapt.core_invariants) ? adapt.core_invariants : [];
    const sampleDir = adapt.sample_derivative_direction || '';

    const paramListText = params.length > 0 ? params.join('、') : '关键系数、区间端点或目标约束';
    const invText = invariants.length > 0 ? `核心不变量：${invariants.join('；')}。` : '';
    const s0 = strategies[0] || `保持【${cat}】核心数学骨架不变，微调 ${paramListText}，检验通性通法的运算稳健度。`;
    const s1 = strategies[1] || `逆向设问：将原题求解目标转化为已知条件，反求 ${params[0] || '关键待定参数'} 的取值范围或充要条件。`;
    const s2 = strategies[2] || `情境迁移：保持核心不变量，将【${cat}】抽象模型嵌入测量、优化或工程数据背景。`;

    return {
      uid: q.uid,
      paper_name: q.paper_name || '高考数学真题',
      track: q.track || '新高考',
      section: q.section || (isChoice ? '单选题' : '解答题'),
      category: cat,
      subtags: Array.isArray(q.subtags) && q.subtags.length > 0 ? q.subtags : [cat],
      difficulty: q.difficulty || '中档',
      score: Number(q.score) || (isChoice ? 5 : 12),
      body: bodyText,
      options: Array.isArray(q.options) ? q.options : [],
      images: Array.isArray(q.images) ? q.images : [],
      answer: q.answer || '详见解析',
      solution: q.solution || '暂无详细解答。',
      adaptation: adapt,
      variants: {
        param: {
          tag: '结构化变式：参数与系数变换',
          intent: `${s0}${invText ? ' ' + invText : ''}${sampleDir ? ' 建议方向：' + sampleDir : ''}`,
          body: `<b>【参数变式模板 — 可直接下方编辑】</b><br>${bodyText}<br><br><b>【结构化改编指引】</b>建议优先替换：${escapeHtml(paramListText)}，保持核心解题通法不变并重新核算答案。`,
          answer: q.answer || '请结合新参数重新求解并填入参考答案。',
          solution: `【分步推导指引】沿用母题【${cat}】核心通性通法，将调整后的参数代入验证临界条件与符号。`
        },
        inverse: {
          tag: '结构化变式：条件与结论逆转',
          intent: `${s1}${invText ? ' ' + invText : ''}`,
          body: `<b>【逆向设问模板 — 可直接下方编辑】</b><br>${bodyText}<br><br><b>【逆向改编任务】</b>将上述原题的结论作为已知条件，尝试反求题干中「${escapeHtml(params[0] || '待定参数')}」的充要取值范围。`,
          answer: '请根据逆向充要条件填入反求结果。',
          solution: `【逆向推导指引】建立结论到参数的等价充要方程，注意检验端点值与必要不充分陷阱。`
        },
        context: {
          tag: '结构化变式：模型外推与情境迁移',
          intent: `${s2}`,
          body: `<b>【情境迁移模板 — 可直接下方编辑】</b><br>结合某工程测量/数据分析实际情境，其核心数学关系抽象如下：<br>${bodyText}<br><br><b>【建模设问】</b>请结合题设约束完成数学建模与指标论证。`,
          answer: q.answer || '请结合情境单位补充最终结论。',
          solution: `【建模解析指引】将实际背景量抽象为标准数学变量，应用母题【${cat}】核心模型推导并还原实际意义。`
        },
        extension: {
          tag: '结构化变式：阶梯拔高与追问拓展',
          intent: `新高考压轴拓展：在母题基础上叠加一层推广或一般化设问。${sampleDir ? ' 题库推荐方向：' + sampleDir : ''}`,
          body: `<b>【高阶拓展模板 — 可直接下方编辑】</b><br>${bodyText}<br><br><b>【拓展追问】</b>在完成原题基础上，尝试将特殊常数一般化为参数，或探究结论在极限/高维情形下的推广性质。`,
          answer: '请补充拓展问的证明要点或一般化结论。',
          solution: `【高阶拓展指引】结合分类讨论、构造辅助对象或数学归纳法完成一般化证明。`
        }
      }
    };
  }

  function renderMotherAndVariant() {
    const mother = state.currentAdaptorMother;
    if (!mother) return;

    const uidEl = document.getElementById('adaptor-orig-uid');
    if (uidEl) uidEl.textContent = mother.uid;
    const paperEl = document.getElementById('adaptor-orig-paper');
    if (paperEl) paperEl.textContent = `来源试卷：${mother.paper_name || '高考数学真题'} · ${mother.section || '试题'}`;

    const origBodyEl = document.getElementById('adaptor-orig-body');
    if (origBodyEl) {
      origBodyEl.innerHTML = formatMathHtml(mother.body);
      renderMath(origBodyEl);
    }

    // Render mother.options (Phase 2 fix!)
    const origOptsEl = document.getElementById('adaptor-orig-options');
    if (origOptsEl) {
      if (Array.isArray(mother.options) && mother.options.length > 0) {
        origOptsEl.classList.remove('hidden');
        origOptsEl.innerHTML = `
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 pt-1 text-xs">
            ${mother.options.map((opt, idx) => `
              <div class="p-2 bg-white border border-slate-200 rounded-lg font-serif flex items-start space-x-1.5">
                <strong class="font-mono text-slate-700">${String.fromCharCode(65 + idx)}.</strong>
                <span class="flex-1">${formatMathHtml(opt)}</span>
              </div>
            `).join('')}
          </div>
        `;
        renderMath(origOptsEl);
      } else {
        origOptsEl.classList.add('hidden');
        origOptsEl.innerHTML = '';
      }
    }

    // Render mother.images (Phase 2 fix!)
    const origImgsEl = document.getElementById('adaptor-orig-images');
    if (origImgsEl) {
      const imgsHtml = renderExtraImagesHtml(mother, {
        wrapperClass: 'flex flex-wrap gap-3 justify-center py-2',
        imgClass: 'max-h-40 object-contain rounded border border-slate-200 p-1 bg-white',
        alt: '母题附图',
        lazy: false
      });
      if (imgsHtml) {
        origImgsEl.classList.remove('hidden');
        origImgsEl.innerHTML = imgsHtml;
      } else {
        origImgsEl.classList.add('hidden');
        origImgsEl.innerHTML = '';
      }
    }

    // Tags
    const origTagsEl = document.getElementById('adaptor-orig-tags');
    if (origTagsEl) {
      origTagsEl.innerHTML = `
        <span class="bg-indigo-50 text-indigo-700 px-2 py-0.5 rounded font-semibold">${escapeHtml(mother.category)}</span>
        <span class="bg-amber-50 text-amber-700 px-1.5 py-0.5 rounded font-medium">${escapeHtml(mother.difficulty)} (${escapeHtml(mother.score)}分)</span>
        ${(mother.subtags || []).map(t => `<span class="bg-slate-100 text-slate-700 px-1.5 py-0.5 rounded">${escapeHtml(t)}</span>`).join('')}
      `;
    }

    // Structured DB adaptation metadata card (Phase 2 overhaul!)
    const structEl = document.getElementById('adaptor-structured-params');
    if (structEl) {
      const adapt = mother.adaptation;
      const hasStruct = adapt && (
        (Array.isArray(adapt.adaptable_parameters) && adapt.adaptable_parameters.length > 0) ||
        (Array.isArray(adapt.variation_strategies) && adapt.variation_strategies.length > 0) ||
        (Array.isArray(adapt.core_invariants) && adapt.core_invariants.length > 0)
      );
      if (hasStruct) {
        structEl.classList.remove('hidden');
        structEl.innerHTML = `
          <div class="font-bold text-indigo-900 flex items-center space-x-1.5">
            <i data-lucide="cpu" class="w-3.5 h-3.5 text-indigo-600"></i>
            <span>题库结构化改编参数（DB 知识图谱提取）</span>
          </div>
          ${Array.isArray(adapt.adaptable_parameters) && adapt.adaptable_parameters.length > 0 ? `
            <div>
              <div class="text-[11px] font-semibold text-slate-600 mb-1">可变参数与槽位：</div>
              <div class="flex flex-wrap gap-1">${adapt.adaptable_parameters.map(p => `<span class="bg-blue-50 text-blue-800 px-2 py-0.5 rounded text-[11px]">${formatMathHtml(p)}</span>`).join('')}</div>
            </div>
          ` : ''}
          ${Array.isArray(adapt.core_invariants) && adapt.core_invariants.length > 0 ? `
            <div>
              <div class="text-[11px] font-semibold text-slate-600 mb-1">核心数学不变量：</div>
              <div class="flex flex-wrap gap-1">${adapt.core_invariants.map(inv => `<span class="bg-emerald-50 text-emerald-800 px-2 py-0.5 rounded text-[11px]">${formatMathHtml(inv)}</span>`).join('')}</div>
            </div>
          ` : ''}
          ${Array.isArray(adapt.variation_strategies) && adapt.variation_strategies.length > 0 ? `
            <div>
              <div class="text-[11px] font-semibold text-slate-600 mb-1">推荐变式方向：</div>
              <ul class="list-disc list-inside space-y-0.5 text-[11px] text-slate-700">
                ${adapt.variation_strategies.map(st => `<li>${formatMathHtml(st)}</li>`).join('')}
              </ul>
            </div>
          ` : ''}
        `;
        renderMath(structEl);
      } else {
        structEl.classList.add('hidden');
        structEl.innerHTML = '';
      }
    }

    const ansEl = document.getElementById('adaptor-orig-answer');
    const solEl = document.getElementById('adaptor-orig-solution');
    if (ansEl) {
      ansEl.innerHTML = formatMathHtml(mother.answer || '详见解析');
      renderMath(ansEl);
    }
    if (solEl) {
      solEl.innerHTML = formatMathHtml(mother.solution || '详见解答推导。');
      renderMath(solEl);
    }

    renderCurrentVariant();
    refreshIcons();
  }

  function selectAdaptationStrategy(strategy) {
    state.currentStrategy = strategy;
    const strategies = ['param', 'inverse', 'context', 'extension'];
    const labels = {
      param: '当前策略：参数与系数变式',
      inverse: '当前策略：条件与结论逆转',
      context: '当前策略：模型外推与情境迁移',
      extension: '当前策略：阶梯拔高与追问拓展'
    };

    const badge = document.getElementById('current-strategy-badge');
    if (badge) badge.textContent = labels[strategy] || '';

    strategies.forEach(s => {
      const btn = document.getElementById(`strategy-btn-${s}`);
      if (!btn) return;
      const firstDiv = btn.querySelector('div:first-child');
      if (s === strategy) {
        btn.className = 'strategy-btn active p-2.5 rounded-lg border text-left transition-all bg-white border-indigo-500 shadow-sm';
        if (firstDiv) firstDiv.className = 'font-bold text-indigo-900';
      } else {
        btn.className = 'strategy-btn p-2.5 rounded-lg border text-left transition-all bg-slate-50/80 border-slate-200 hover:bg-white text-slate-700';
        if (firstDiv) firstDiv.className = 'font-bold text-slate-800';
      }
    });

    renderCurrentVariant();
  }

  function renderCurrentVariant() {
    const mother = state.currentAdaptorMother;
    if (!mother) return;

    const strategy = state.currentStrategy || 'param';
    const rawVariant = (mother.variants && mother.variants[strategy]) || {
      tag: '精编变式',
      intent: '保持核心通性通法，进行科学变式设计。',
      body: mother.body,
      answer: mother.answer,
      solution: mother.solution
    };
    const variant = { ...rawVariant };
    state.currentVariant = variant;

    const tagEl = document.getElementById('adaptor-variant-tag');
    if (tagEl) tagEl.textContent = variant.tag;

    // Phase 2 fix: sanitize AND call renderMath on #adaptor-intent-box!
    const intentBox = document.getElementById('adaptor-intent-box');
    if (intentBox) {
      intentBox.innerHTML = `<strong>🎯 命题改编意图：</strong>${formatMathHtml(variant.intent)}`;
      renderMath(intentBox);
    }

    renderVariantPreviewBox(variant.body, variant.answer, variant.solution);

    const bIn = document.getElementById('edit-variant-body');
    const aIn = document.getElementById('edit-variant-answer');
    const sIn = document.getElementById('edit-variant-solution');
    if (bIn) bIn.value = variant.body || '';
    if (aIn) aIn.value = variant.answer || '';
    if (sIn) sIn.value = variant.solution || '';
  }

  function renderVariantPreviewBox(body, answer, solution) {
    const prevBox = document.getElementById('adaptor-preview-box');
    if (!prevBox) return;
    prevBox.innerHTML = `
      <div class="space-y-3 font-serif">
        <div class="whitespace-pre-wrap text-slate-900 font-medium leading-relaxed">${formatMathHtml(body)}</div>
        <div class="p-3 bg-amber-50/80 rounded-lg border border-amber-200/80 text-xs">
          <strong class="text-amber-900">变式参考答案：</strong>
          <span class="font-mono text-amber-800 ml-1">${formatMathHtml(answer)}</span>
        </div>
        <div class="p-3 bg-slate-50 rounded-lg border border-slate-200/80 text-xs leading-relaxed text-slate-700">
          <strong class="text-slate-900 block mb-1">分步推导解析：</strong>
          <div class="whitespace-pre-wrap">${formatMathHtml(solution)}</div>
        </div>
      </div>
    `;
    renderMath(prevBox);
  }

  function updateVariantPreviewFromEdit() {
    const body = document.getElementById('edit-variant-body')?.value || '';
    const answer = document.getElementById('edit-variant-answer')?.value || '';
    const solution = document.getElementById('edit-variant-solution')?.value || '';

    if (state.currentVariant) {
      state.currentVariant.body = body;
      state.currentVariant.answer = answer;
      state.currentVariant.solution = solution;
    }
    renderVariantPreviewBox(body, answer, solution);
  }

  function addCurrentVariantToBasket() {
    const mother = state.currentAdaptorMother;
    const variant = state.currentVariant;
    if (!mother || !variant) {
      showToast('暂无生成的变式题目，请先选择母题与策略！', 'warning');
      return;
    }

    const newUid = `GK-ADAPT-${String(mother.uid).replace(/^GK-/, '')}-${state.currentStrategy.toUpperCase()}`;
    if (state.basket.some(it => it.uid === newUid)) {
      showToast('该变式试题已存在于试卷篮中！', 'info');
      return;
    }

    // Phase 2 fix: preserve mother's section, options, track, images!
    const item = compressQuestionForStorage({
      uid: newUid,
      paper_name: `精编变式改编卷 (${variant.tag})`,
      track: mother.track || '新高考',
      section: mother.section || '解答题',
      body: variant.body,
      options: Array.isArray(mother.options) ? [...mother.options] : [],
      images: Array.isArray(mother.images) ? [...mother.images] : [],
      answer: variant.answer,
      solution: variant.solution,
      difficulty: mother.difficulty || '中档',
      score: Number(mother.score) || 15,
      category: mother.category || '函数与导数',
      subtags: mother.subtags || [],
      is_variant: true
    });

    state.basket.push(item);
    persistBasket();
    updateBasketUI();
    showToast(`变式试题 [${newUid}] 已加入试卷篮！可在“智能组卷”中排版或打印。`, 'success');
  }

  function copyVariantLatex() {
    const mother = state.currentAdaptorMother;
    const variant = state.currentVariant;
    if (!variant) return;

    const tex = [
      `% 高考数学精编变式试题: ${variant.tag}`,
      `% 母题来源: ${mother ? mother.uid : ''}`,
      `\\begin{problem}[${mother ? mother.score : 15}分]`,
      stripHtmlToLatex(variant.body),
      `\\end{problem}`,
      ``,
      `\\begin{answer}`,
      stripHtmlToLatex(variant.answer),
      `\\end{answer}`,
      ``,
      `\\begin{solution}`,
      stripHtmlToLatex(variant.solution),
      `\\end{solution}`
    ].join('\n');

    copyToClipboard(tex, '变式试题纯净 LaTeX 源码已复制到剪贴板！');
  }

  function copyVariantMarkdown() {
    const mother = state.currentAdaptorMother;
    const variant = state.currentVariant;
    if (!variant) return;

    const md = [
      `### 高考数学精编变式试题 (${variant.tag})`,
      `> 母题来源：${mother ? `${mother.paper_name} (${mother.uid})` : ''}`,
      ``,
      `**【变式题干】**：`,
      stripHtmlToMarkdown(variant.body),
      ``,
      `**【参考答案】**：`,
      stripHtmlToMarkdown(variant.answer),
      ``,
      `**【分步推导解析】**：`,
      stripHtmlToMarkdown(variant.solution)
    ].join('\n');

    copyToClipboard(md, '变式试题纯净 Markdown 已复制到剪贴板！');
  }

  function copyOrigLatex() {
    const mother = state.currentAdaptorMother;
    if (!mother) return;
    const tex = [
      `\\begin{problem}[${mother.score}分]`,
      formatQuestionBodyToLatex(mother),
      `\\end{problem}`,
      `\\begin{answer}`,
      stripHtmlToLatex(mother.answer),
      `\\end{answer}`,
      `\\begin{solution}`,
      stripHtmlToLatex(mother.solution),
      `\\end{solution}`
    ].join('\n');
    copyToClipboard(tex, `母题 [${mother.uid}] 纯净 LaTeX 已复制！`);
  }

  /**
   * Phase 0 Security & Rendering Fix:
   * - Popup blocker check `if (!w)` with toast warning
   * - Safe `formatMathHtml()` + `escapeHtml()` on ALL interpolated fields
   * - JSON.stringify(KATEX_OPTIONS) eliminates backslash-stripping bugs 100%!
   * - Real date via `new Date().toLocaleDateString('zh-CN')`
   */
  function printMotherVariantComparison() {
    const mother = state.currentAdaptorMother;
    const variant = state.currentVariant;
    if (!mother || !variant) return;

    const w = window.open('', '_blank');
    if (!w) {
      showToast('弹出窗口被浏览器拦截，请允许本站弹窗后重试导出讲义', 'warning', 4500);
      return;
    }

    const generatedDate = new Date().toLocaleDateString('zh-CN');
    const serializedKatexOpts = JSON.stringify(KATEX_OPTIONS).replace(/</g, '\\u003c');

    w.document.open();
    w.document.write(`<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8">
  <title>高考数学精编母题与变式对比研学讲义</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.css" crossorigin="anonymous">
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/katex.min.js" crossorigin="anonymous"><\/script>
  <script defer src="https://cdn.jsdelivr.net/npm/katex@0.16.11/dist/contrib/auto-render.min.js" crossorigin="anonymous"><\/script>
  <style>
    body { font-family: "Times New Roman", SimSun, serif; padding: 24px; color: #111; line-height: 1.7; }
    .header { text-align: center; border-bottom: 2px solid #000; padding-bottom: 12px; margin-bottom: 20px; }
    .grid { display: flex; gap: 24px; }
    .col { flex: 1; border: 1px solid #cbd5e1; border-radius: 8px; padding: 16px; background: #fafafa; }
    h1 { font-size: 20px; margin: 0; }
    h2 { font-size: 15px; border-bottom: 1px solid #ddd; padding-bottom: 6px; margin-top: 0; }
    .box { background: #fff; padding: 10px 12px; border: 1px solid #e2e8f0; margin-top: 10px; border-radius: 6px; }
    .pre-wrap { white-space: pre-wrap; }
    @media print { .col { background: #fff; } }
  </style>
</head>
<body>
  <div class="header">
    <h1>高考数学精编母题与变式对比研学讲义</h1>
    <p style="font-size:12px;color:#555;margin:4px 0 0 0;">考查核心：${escapeHtml(mother.category)} · 变式维度：${escapeHtml(variant.tag)} · 生成日期：${escapeHtml(generatedDate)}</p>
  </div>
  <div class="grid">
    <div class="col">
      <h2>【高考真题母题档案】 (${escapeHtml(mother.uid)})</h2>
      <p><strong>题干：</strong></p>
      <div class="pre-wrap">${formatMathHtml(mother.body)}</div>
      <div class="box">
        <p><strong>官方答案：</strong> ${formatMathHtml(mother.answer)}</p>
        <p><strong>详细解析：</strong></p>
        <div class="pre-wrap">${formatMathHtml(mother.solution)}</div>
      </div>
    </div>
    <div class="col">
      <h2>【精编变式训练题】 (${escapeHtml(variant.tag)})</h2>
      <p><strong>题干：</strong></p>
      <div class="pre-wrap">${formatMathHtml(variant.body)}</div>
      <div class="box">
        <p><strong>变式答案：</strong> ${formatMathHtml(variant.answer)}</p>
        <p><strong>分步推导与评分标准：</strong></p>
        <div class="pre-wrap">${formatMathHtml(variant.solution)}</div>
      </div>
    </div>
  </div>
  <script>
    window.addEventListener('load', function () {
      if (typeof window.renderMathInElement === 'function') {
        window.renderMathInElement(document.body, ${serializedKatexOpts});
      }
      setTimeout(function () { window.print(); }, 600);
    });
  <\/script>
</body>
</html>`);
    w.document.close();
  }

  // ====================================================================
  // 14. Analytics Dashboard Controller (Phase 4: Year Trends + 32-Province Heatmap)
  // ====================================================================

  function destroyAllCharts() {
    Object.keys(state.charts).forEach(k => {
      if (state.charts[k] && typeof state.charts[k].destroy === 'function') {
        state.charts[k].destroy();
      }
      delete state.charts[k];
    });
  }

  function getChartColors() {
    const isDark = document.documentElement.classList.contains('dark');
    return {
      text: isDark ? '#cbd5e1' : '#475569',
      grid: isDark ? '#334155' : '#f1f5f9',
      angle: isDark ? '#475569' : '#e2e8f0'
    };
  }

  function renderChartUnavailable(wrapId) {
    const wrap = document.getElementById(wrapId);
    if (!wrap) return;
    wrap.innerHTML = `
      <div class="h-full flex flex-col items-center justify-center text-center p-4 bg-slate-50 rounded-xl border border-dashed border-slate-300 text-xs text-slate-500">
        <p class="font-semibold text-slate-700 mb-1">图表引擎 Chart.js 暂未加载</p>
        <p>请检查外部 CDN 网络连接后刷新页面；下方数据表格与省市热力矩阵仍完整可用。</p>
      </div>
    `;
  }

  function setAnalyticsPerspective(role) {
    state.perspective = role;
    ['student', 'parent', 'teacher'].forEach(r => {
      const btn = document.getElementById(`perspective-btn-${r}`);
      if (!btn) return;
      btn.className = (r === role)
        ? 'px-3.5 py-1.5 rounded-lg text-xs font-bold transition-all bg-white text-slate-900 shadow-sm'
        : 'px-3.5 py-1.5 rounded-lg text-xs font-bold transition-all bg-white/10 hover:bg-white/20 text-slate-200';
    });
    renderPerspectiveContent();
  }

  function renderPerspectiveContent() {
    const container = document.getElementById('analytics-perspective-content');
    if (!container || !state.analyticsData) return;

    const guides = state.analyticsData.audience_guides || {};
    const currentRole = state.perspective || 'student';

    if (currentRole === 'student') {
      const d = guides.student || {};
      container.innerHTML = `
        <div class="space-y-4">
          <div class="flex items-center justify-between border-b border-slate-100 pb-3">
            <div>
              <h4 class="font-bold text-slate-900 text-sm">🎓 ${escapeHtml(d.title || '高三考生提分冲刺全景战术路线图')}</h4>
              <p class="text-xs text-slate-500 mt-0.5">根据个人当前模考分段，科学规划考场得分策略与二轮三轮攻坚目标</p>
            </div>
            <span class="bg-blue-50 text-blue-700 text-xs font-bold px-2 py-0.5 rounded shrink-0">靶向提分</span>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
            ${(d.stages || []).map((st, i) => `
              <div class="border border-slate-200 rounded-xl p-4 bg-slate-50/50 space-y-2">
                <div class="flex items-center justify-between">
                  <span class="font-bold text-blue-900 text-sm">${escapeHtml(st.target)}</span>
                  <span class="bg-white border border-slate-200 text-slate-600 px-1.5 py-0.5 rounded text-[10px]">阶梯目标 ${i + 1}</span>
                </div>
                <div class="text-slate-800 font-semibold bg-white p-2 rounded border border-slate-100">
                  🎯 抓分核心：<span class="text-blue-700">${escapeHtml(st.core_focus)}</span>
                </div>
                <p class="text-slate-600 leading-relaxed text-[11px] pt-1"><strong>执行战术：</strong>${escapeHtml(st.action_plan)}</p>
              </div>
            `).join('')}
          </div>
        </div>
      `;
    } else if (currentRole === 'parent') {
      const d = guides.parent || {};
      container.innerHTML = `
        <div class="space-y-4">
          <div class="flex items-center justify-between border-b border-slate-100 pb-3">
            <div>
              <h4 class="font-bold text-slate-900 text-sm">👨‍👩‍👧 ${escapeHtml(d.title || '考生家长高考数学陪考决策与认知指南')}</h4>
              <p class="text-xs text-slate-500 mt-0.5">理性看待新高考改革与模考成绩波动，赋能孩子心态调适与志愿选科</p>
            </div>
            <span class="bg-amber-50 text-amber-700 text-xs font-bold px-2 py-0.5 rounded shrink-0">陪考决策</span>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
            ${(d.points || []).map(pt => `
              <div class="border border-amber-200/80 rounded-xl p-4 bg-amber-50/30 space-y-2">
                <div class="font-bold text-amber-950 text-sm flex items-start space-x-1.5">
                  <span class="text-amber-600">❓</span>
                  <span>${escapeHtml(pt.q)}</span>
                </div>
                <div class="bg-white p-3 rounded-lg border border-amber-100 text-slate-700 text-[11px] leading-relaxed">
                  <strong class="text-amber-800 block mb-1">专家解读：</strong>${escapeHtml(pt.a)}
                </div>
              </div>
            `).join('')}
          </div>
        </div>
      `;
    } else {
      const d = guides.teacher || {};
      container.innerHTML = `
        <div class="space-y-4">
          <div class="flex items-center justify-between border-b border-slate-100 pb-3">
            <div>
              <h4 class="font-bold text-slate-900 text-sm">🧑‍🏫 ${escapeHtml(d.title || '高中数学教师命题研讨与二轮复习导向')}</h4>
              <p class="text-xs text-slate-500 mt-0.5">把握高考国家命题顶层设计理念，以科学变式与情境建模赋能课堂教学</p>
            </div>
            <span class="bg-emerald-50 text-emerald-700 text-xs font-bold px-2 py-0.5 rounded shrink-0">教研赋能</span>
          </div>
          <div class="grid grid-cols-1 md:grid-cols-3 gap-4 text-xs">
            ${(d.insights || []).map(ins => `
              <div class="border border-emerald-200/80 rounded-xl p-4 bg-emerald-50/30 space-y-2">
                <div class="font-bold text-emerald-950 text-sm flex items-start space-x-1.5">
                  <span class="text-emerald-600">💡</span>
                  <span>${escapeHtml(ins.focus)}</span>
                </div>
                <div class="bg-white p-3 rounded-lg border border-emerald-100 text-slate-700 text-[11px] leading-relaxed">
                  <strong class="text-emerald-800 block mb-1">教学策略建议：</strong>${escapeHtml(ins.desc)}
                </div>
              </div>
            `).join('')}
          </div>
        </div>
      `;
    }
  }

  async function loadAnalytics(force = false) {
    if (state.analyticsData && !force) {
      renderPerspectiveContent();
      renderAnalyticsCharts(state.analyticsData);
      return;
    }
    renderErrorBanner('analytics-error-banner', '');
    try {
      const res = await fetch('/api/stats');
      if (!res.ok) {
        const errBody = await readJsonErrorBody(res);
        throw new Error(errBody.error || `统计数据接口异常 (HTTP ${res.status})`);
      }
      const data = await res.json();
      if (!data || data.error) {
        throw new Error(data?.error || '统计数据格式错误');
      }
      // Phase 2 fix: ONLY cache valid non-error analytics data!
      state.analyticsData = data;
      renderPerspectiveContent();
      renderAnalyticsCharts(data);
    } catch (err) {
      console.error('Failed to load analytics stats:', err);
      renderErrorBanner('analytics-error-banner', `数据大屏加载失败：${err.message}`, 'retry-analytics');
    }
  }

  function setTrendEra(era) {
    state.trendEra = era;
    document.querySelectorAll('.trend-era-btn').forEach(btn => {
      const active = btn.dataset.era === era;
      btn.className = active
        ? 'trend-era-btn px-2 py-1 rounded-lg bg-blue-600 text-white font-semibold text-[11px]'
        : 'trend-era-btn px-2 py-1 rounded-lg bg-slate-100 text-slate-700 hover:bg-slate-200 text-[11px]';
    });
    if (state.analyticsData) renderYearTrendsChart(state.analyticsData);
  }

  function setTrendMode(mode) {
    state.trendMode = mode;
    const btnCat = document.getElementById('trend-mode-category');
    const btnDiff = document.getElementById('trend-mode-difficulty');
    if (btnCat && btnDiff) {
      btnCat.className = mode === 'category'
        ? 'px-2.5 py-1 rounded-md font-semibold bg-white text-blue-700 shadow-sm'
        : 'px-2.5 py-1 rounded-md font-semibold text-slate-600 hover:text-slate-900';
      btnDiff.className = mode === 'difficulty'
        ? 'px-2.5 py-1 rounded-md font-semibold bg-white text-blue-700 shadow-sm'
        : 'px-2.5 py-1 rounded-md font-semibold text-slate-600 hover:text-slate-900';
    }
    if (state.analyticsData) renderYearTrendsChart(state.analyticsData);
  }

  function renderYearTrendsChart(data) {
    const canvas = document.getElementById('chart-year-trends');
    if (!canvas) return;
    if (typeof window.Chart === 'undefined') {
      renderChartUnavailable('chart-year-trends-wrap');
      return;
    }

    const rawTrends = Array.isArray(data.year_trends) ? data.year_trends : [];
    const eraBounds = {
      'all': [1952, 2026],
      '2020-2026': [2020, 2026],
      '2010-2019': [2010, 2019],
      '2000-2009': [2000, 2009],
      '1952-1999': [1952, 1999]
    }[state.trendEra] || [1952, 2026];

    const filtered = rawTrends
      .filter(row => row.year >= eraBounds[0] && row.year <= eraBounds[1])
      .sort((a, b) => a.year - b.year);

    const labels = filtered.map(r => String(r.year));
    const colors = getChartColors();

    let datasets = [];
    let chartType = 'line';
    let stacked = false;

    if (state.trendMode === 'category') {
      const seriesDefs = [
        { key: '函数与导数', color: '#2563eb' },
        { key: '平面解析几何', color: '#7c3aed' },
        { key: '三角函数与解三角形', color: '#0891b2' },
        { key: '立体几何与空间向量', color: '#10b981' },
        { key: '概率与统计', color: '#f59e0b' },
        { key: '数列', color: '#ec4899' }
      ];
      datasets = seriesDefs.map(s => ({
        label: s.key,
        data: filtered.map(row => {
          const total = Math.max(1, Number(row.total) || 1);
          const cnt = Number(row.categories?.[s.key] || 0);
          return Number(((cnt / total) * 100).toFixed(1));
        }),
        rawCounts: filtered.map(row => Number(row.categories?.[s.key] || 0)),
        borderColor: s.color,
        backgroundColor: s.color + '22',
        borderWidth: 2,
        pointRadius: filtered.length > 25 ? 1.5 : 3.5,
        tension: 0.25,
        fill: false
      }));
    } else {
      chartType = 'bar';
      stacked = true;
      const diffDefs = [
        { key: '基础', color: '#10b981' },
        { key: '中档', color: '#f59e0b' },
        { key: '压轴', color: '#f43f5e' }
      ];
      datasets = diffDefs.map(d => ({
        label: d.key,
        data: filtered.map(row => {
          const total = Math.max(1, Number(row.total) || 1);
          const cnt = Number(row.difficulties?.[d.key] || 0);
          return Number(((cnt / total) * 100).toFixed(1));
        }),
        rawCounts: filtered.map(row => Number(row.difficulties?.[d.key] || 0)),
        backgroundColor: d.color,
        borderRadius: 2
      }));
    }

    if (state.charts.yearTrends) {
      state.charts.yearTrends.destroy();
    }

    state.charts.yearTrends = new window.Chart(canvas, {
      type: chartType,
      data: { labels, datasets },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        plugins: {
          legend: {
            position: 'bottom',
            labels: { boxWidth: 10, font: { size: 11 }, color: colors.text }
          },
          tooltip: {
            callbacks: {
              label: (ctx) => {
                const rawCnt = ctx.dataset.rawCounts ? ctx.dataset.rawCounts[ctx.dataIndex] : '';
                return `${ctx.dataset.label}: ${ctx.raw}% (${rawCnt}题)`;
              }
            }
          }
        },
        scales: {
          x: {
            stacked,
            grid: { display: false },
            ticks: { color: colors.text, maxRotation: 0, autoSkipPadding: 14 }
          },
          y: {
            stacked,
            min: 0,
            max: stacked ? 100 : undefined,
            grid: { color: colors.grid },
            ticks: {
              color: colors.text,
              callback: v => `${v}%`
            }
          }
        }
      }
    });
  }

  function jumpToProvincePapers(province) {
    if (!province) return;
    switchTab('papers', true);
    state.paperDecadeRange = null;
    setActiveDecadeButton('all');
    const yearEl = document.getElementById('paper-filter-year');
    const provEl = document.getElementById('paper-filter-province');
    const trackEl = document.getElementById('paper-filter-track');
    const kwEl = document.getElementById('paper-filter-keyword');
    if (yearEl) yearEl.value = '全部';
    if (trackEl) trackEl.value = '全部';
    if (kwEl) kwEl.value = '';
    if (provEl) provEl.value = province;
    filterPapersList();
    showToast(`已直达【${province}】历年完整真题套卷库`, 'success');
  }

  function renderProvinceDistribution(data) {
    const provList = Array.isArray(data.province_distribution) ? data.province_distribution : [];
    const gridEl = document.getElementById('province-heatmap-grid');
    const badgeEl = document.getElementById('province-count-badge');
    if (badgeEl && provList.length > 0) {
      badgeEl.textContent = `覆盖全国 ${provList.length} 个命题主体`;
    }

    if (gridEl && provList.length > 0) {
      const maxLog = Math.log10(Math.max(10, ...provList.map(p => Number(p.total_questions) || 1)));
      gridEl.innerHTML = provList.map(p => {
        const cnt = Number(p.total_questions) || 0;
        const ratio = Math.log10(Math.max(1, cnt)) / maxLog;
        let tileStyle = 'bg-blue-50 border-blue-200 text-blue-900';
        if (ratio >= 0.85) tileStyle = 'bg-blue-600 border-blue-700 text-white';
        else if (ratio >= 0.72) tileStyle = 'bg-blue-500 border-blue-600 text-white';
        else if (ratio >= 0.56) tileStyle = 'bg-blue-200 border-blue-300 text-blue-950';
        else if (ratio >= 0.40) tileStyle = 'bg-blue-100 border-blue-200 text-blue-900';

        const shortCatMap = {
          '函数与导数': '函数导数',
          '平面解析几何': '解析几何',
          '三角函数与解三角形': '三角函数',
          '立体几何与空间向量': '立体几何',
          '概率与统计': '概率统计',
          '平面向量与复数': '向量复数',
          '集合与常用逻辑用语': '集合逻辑',
          '初等代数与传统几何': '初等代数',
        };
        const topCatRaw = Array.isArray(p.top_categories) && p.top_categories[0] ? p.top_categories[0] : '';
        const topCat = shortCatMap[topCatRaw] || topCatRaw;
        return `
          <button type="button" data-action="jump-province" data-province="${escapeAttr(p.province)}"
                  class="province-tile ${tileStyle} border rounded-xl p-2.5 text-left flex flex-col justify-between space-y-1">
            <div class="flex items-center justify-between gap-1">
              <span class="font-extrabold text-xs truncate">${escapeHtml(p.province)}</span>
              <span class="font-mono font-bold text-[11px] opacity-90">${cnt.toLocaleString()}题</span>
            </div>
            <div class="text-[10px] opacity-80 truncate">${escapeHtml(p.year_span || '')}${topCat ? ' · ' + escapeHtml(topCat) : ''}</div>
          </button>
        `;
      }).join('');
    }

    const barCanvas = document.getElementById('chart-province-bar');
    if (!barCanvas) return;
    if (typeof window.Chart === 'undefined') {
      renderChartUnavailable('chart-province-bar-wrap');
      return;
    }

    const top15 = provList.slice(0, 15);
    const colors = getChartColors();
    if (state.charts.provinceBar) state.charts.provinceBar.destroy();

    state.charts.provinceBar = new window.Chart(barCanvas, {
      type: 'bar',
      data: {
        labels: top15.map(p => p.province),
        datasets: [{
          label: '收录真题数',
          data: top15.map(p => p.total_questions),
          backgroundColor: top15.map((_, i) => i === 0 ? '#1d4ed8' : (i < 5 ? '#3b82f6' : '#60a5fa')),
          borderRadius: 5
        }]
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        onClick: (_, elements) => {
          if (elements && elements.length > 0) {
            const prov = top15[elements[0].index]?.province;
            if (prov) jumpToProvincePapers(prov);
          }
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              label: ctx => `共 ${Number(ctx.raw).toLocaleString()} 道真题（点击直达套卷）`
            }
          }
        },
        scales: {
          x: { grid: { color: colors.grid }, ticks: { color: colors.text, font: { size: 10 } } },
          y: { grid: { display: false }, ticks: { color: colors.text, font: { size: 11 } } }
        }
      }
    });
  }

  function renderAnalyticsCharts(data) {
    renderYearTrendsChart(data);
    renderProvinceDistribution(data);

    const colors = getChartColors();

    // Chart: Pillars Score Bar (guarded against missing Chart.js!)
    const ctxPillars = document.getElementById('chart-pillars-score');
    if (ctxPillars) {
      if (typeof window.Chart === 'undefined') {
        renderChartUnavailable('chart-pillars-score-wrap');
      } else {
        if (state.charts.pillarsScore) state.charts.pillarsScore.destroy();
        const pillars = data.core_pillars || [
          { category: '函数与导数', avg_score: 27.5 },
          { category: '平面解析几何', avg_score: 24.9 },
          { category: '立体几何与空间向量', avg_score: 18 },
          { category: '概率与统计', avg_score: 18 },
          { category: '数列', avg_score: 12 },
          { category: '三角函数与解三角形', avg_score: 12 }
        ];
        const maxVal = Math.max(26, ...pillars.map(p => Number(p.avg_score) || 0) + 4);
        state.charts.pillarsScore = new window.Chart(ctxPillars, {
          type: 'bar',
          data: {
            labels: pillars.map(p => p.category),
            datasets: [{
              label: '平均试卷分值 (150分制)',
              data: pillars.map(p => p.avg_score),
              backgroundColor: ['#3b82f6', '#6366f1', '#10b981', '#f59e0b', '#ec4899', '#06b6d4'],
              borderRadius: 8
            }]
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: { display: false },
              tooltip: {
                callbacks: {
                  label: ctx => `高考考查分值: 约 ${ctx.raw} 分 (占卷面 ${((ctx.raw / 150) * 100).toFixed(1)}%)`
                }
              }
            },
            scales: {
              x: { grid: { display: false }, ticks: { color: colors.text } },
              y: { grid: { color: colors.grid }, max: Math.ceil(maxVal / 5) * 5, ticks: { stepSize: 5, color: colors.text } }
            }
          }
        });
      }
    }

    // Chart: Category Pie
    const ctxCat = document.getElementById('chart-category-pie');
    if (ctxCat) {
      if (typeof window.Chart === 'undefined') {
        renderChartUnavailable('chart-category-pie-wrap');
      } else {
        if (state.charts.catPie) state.charts.catPie.destroy();
        const cats = (data.category_deep_dive || []).slice(0, 8);
        state.charts.catPie = new window.Chart(ctxCat, {
          type: 'doughnut',
          data: {
            labels: cats.map(c => c.category),
            datasets: [{
              data: cats.map(c => c.total),
              backgroundColor: ['#3b82f6', '#6366f1', '#8b5cf6', '#ec4899', '#f59e0b', '#10b981', '#06b6d4', '#64748b']
            }]
          },
          options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
              legend: { position: 'right', labels: { boxWidth: 10, font: { size: 10 }, color: colors.text } }
            }
          }
        });
      }
    }

    // Populate Pillars Table (escaped!)
    const tableBody = document.getElementById('pillars-table-body');
    if (tableBody && Array.isArray(data.core_pillars)) {
      tableBody.innerHTML = data.core_pillars.map(p => `
        <tr class="hover:bg-slate-50 transition-colors">
          <td class="py-2.5 px-3 font-bold text-slate-900 whitespace-nowrap">${escapeHtml(p.category)}</td>
          <td class="py-2.5 px-3 font-mono font-bold text-blue-600 whitespace-nowrap">${escapeHtml(p.avg_score)} 分</td>
          <td class="py-2.5 px-3 text-slate-600">${escapeHtml(p.frequency)}</td>
          <td class="py-2.5 px-3 text-slate-700">
            <ul class="list-disc list-inside space-y-0.5">
              ${(p.core_methods || []).slice(0, 3).map(m => `<li>${escapeHtml(m)}</li>`).join('')}
            </ul>
          </td>
          <td class="py-2.5 px-3 text-rose-600 font-medium">${escapeHtml(p.pitfalls)}</td>
          <td class="py-2.5 px-3 text-emerald-700">${escapeHtml(p.recommendation)}</td>
        </tr>
      `).join('');
    }

    // Populate Eras cards
    const erasContainer = document.getElementById('eras-cards-container');
    if (erasContainer && Array.isArray(data.historical_eras)) {
      erasContainer.innerHTML = data.historical_eras.map((era, i) => `
        <div class="border border-slate-200 rounded-xl p-3 bg-slate-50/50 space-y-1.5">
          <div class="font-bold text-slate-900 text-xs flex items-center justify-between">
            <span>${escapeHtml(era.era)}</span>
            <span class="text-slate-400 font-normal">纪元 ${i + 1}</span>
          </div>
          <p class="text-slate-600 leading-relaxed text-[11px]">${escapeHtml(era.characteristics)}</p>
          <div class="pt-1 flex flex-wrap gap-1">
            ${(era.core_topics || []).map(t => `<span class="bg-blue-50 text-blue-700 px-1.5 py-0.5 rounded text-[10px]">${escapeHtml(t)}</span>`).join('')}
          </div>
        </div>
      `).join('');
    }

    // Populate Future Trends
    const futureContainer = document.getElementById('future-trends-container');
    if (futureContainer && Array.isArray(data.future_trends)) {
      futureContainer.innerHTML = data.future_trends.map(t => `
        <div class="border border-indigo-100 rounded-xl p-3.5 bg-indigo-50/30 space-y-1.5">
          <div class="font-bold text-indigo-950 text-xs flex items-center space-x-1.5">
            <span class="text-indigo-600 font-bold">•</span>
            <span>${escapeHtml(t.title)}</span>
          </div>
          <p class="text-slate-600 leading-relaxed text-[11px]">${escapeHtml(t.content)}</p>
        </div>
      `).join('');
    }

    renderProvincialProfile();
  }

  function renderProvincialProfile() {
    const selector = document.getElementById('provincial-selector');
    const provKey = selector ? selector.value : '新高考全国I卷';
    const profiles = state.analyticsData?.provincial_profiles || {};
    const currentProf = profiles[provKey] || profiles['新高考全国I卷'];
    if (!currentProf) return;

    const card = document.getElementById('provincial-detail-card');
    if (card) {
      card.innerHTML = `
        <div class="border border-slate-200 rounded-xl p-4 bg-slate-50/50 space-y-3">
          <div class="flex items-center justify-between gap-2">
            <h4 class="font-extrabold text-sm text-blue-800">${escapeHtml(currentProf.title)}</h4>
            <span class="bg-blue-100 text-blue-800 px-2 py-0.5 rounded text-[10px] font-bold shrink-0">地域特色画像</span>
          </div>
          <div class="bg-white p-3 rounded-lg border border-slate-200/80 text-xs text-slate-800 leading-relaxed font-serif">
            ${escapeHtml(currentProf.style)}
          </div>
          <div class="p-3 bg-amber-50/80 rounded-lg border border-amber-200/80 text-xs text-amber-950 space-y-1">
            <strong class="text-amber-900 block">💡 考生备考与得分抓手：</strong>
            <p class="leading-relaxed text-[11px]">${escapeHtml(currentProf.strategy)}</p>
          </div>
        </div>
      `;
    }

    const ctxRadar = document.getElementById('chart-provincial-radar');
    if (!ctxRadar) return;
    if (typeof window.Chart === 'undefined') {
      renderChartUnavailable('chart-provincial-radar-wrap');
      return;
    }

    const radarData = currentProf.radar || {};
    const labels = Object.keys(radarData);
    const values = Object.values(radarData);
    const colors = getChartColors();

    if (state.charts.provincialRadar) state.charts.provincialRadar.destroy();
    state.charts.provincialRadar = new window.Chart(ctxRadar, {
      type: 'radar',
      data: {
        labels,
        datasets: [{
          label: provKey,
          data: values,
          borderColor: '#2563eb',
          backgroundColor: 'rgba(37, 99, 235, 0.25)',
          borderWidth: 2,
          pointBackgroundColor: '#1d4ed8'
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        scales: {
          r: {
            ticks: { display: false },
            min: 60,
            max: 100,
            grid: { color: colors.angle },
            angleLines: { color: colors.angle },
            pointLabels: { font: { size: 10 }, color: colors.text }
          }
        },
        plugins: {
          legend: { position: 'bottom', labels: { boxWidth: 10, font: { size: 11 }, color: colors.text } }
        }
      }
    });
  }

  // ====================================================================
  // 15. Paper Archive & Full Paper Reader Modal
  // ====================================================================

  function setActiveDecadeButton(key) {
    document.querySelectorAll('.decade-btn').forEach(btn => {
      const isActive = btn.dataset.decadeKey === key;
      btn.className = isActive
        ? 'decade-btn px-2 py-1 bg-blue-600 text-white rounded-lg font-semibold text-[11px] transition-all'
        : 'decade-btn px-2 py-1 bg-slate-100 hover:bg-slate-200 text-slate-700 rounded-lg text-[11px] transition-all';
    });
  }

  function setPaperYearQuick(year) {
    state.paperDecadeRange = null;
    setActiveDecadeButton(String(year));
    const yearEl = document.getElementById('paper-filter-year');
    if (yearEl) yearEl.value = String(year);
    filterPapersList();
  }

  function setPaperDecadeQuick(minY, maxY, key) {
    state.paperDecadeRange = { min: minY, max: maxY };
    setActiveDecadeButton(key || `${minY}-${maxY}`);
    const yearEl = document.getElementById('paper-filter-year');
    if (yearEl) yearEl.value = '全部';
    // Preserves keyword, province, track! (Phase 2 fix!)
    filterPapersList();
  }

  async function handleQuickJump() {
    const reqId = ++state.requestSeq.quickJump;
    if (state.controllers.quickJump) {
      state.controllers.quickJump.abort();
    }
    const controller = new AbortController();
    state.controllers.quickJump = controller;

    const year = document.getElementById('quick-jump-year')?.value || '2026';
    const province = document.getElementById('quick-jump-province')?.value || '全国';

    try {
      const res = await fetch(`/api/papers?year=${encodeURIComponent(year)}&province=${encodeURIComponent(province)}`, { signal: controller.signal });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (reqId !== state.requestSeq.quickJump) return;
      if (Array.isArray(data.papers) && data.papers.length > 0) {
        openFullPaper(data.papers[0].paper_id, true);
      } else {
        switchTab('papers', true);
        state.paperDecadeRange = null;
        setActiveDecadeButton('');
        const yEl = document.getElementById('paper-filter-year');
        const pEl = document.getElementById('paper-filter-province');
        if (yEl) yEl.value = year;
        if (pEl) pEl.value = province;
        filterPapersList();
        showToast(`未精确匹配到 ${year}年 ${province}卷，已切换套卷库查看相关试卷`, 'info');
      }
    } catch (err) {
      if (err.name === 'AbortError' || controller.signal.aborted || reqId !== state.requestSeq.quickJump) return;
      console.error('Quick jump error:', err);
      showToast(`快速跳转失败：${err.message}`, 'error');
    }
  }

  async function filterPapersList() {
    const reqId = ++state.requestSeq.papers;
    if (state.controllers.papers) {
      state.controllers.papers.abort();
    }
    const controller = new AbortController();
    state.controllers.papers = controller;

    const spinner = document.getElementById('papers-loading-spinner');
    if (spinner) spinner.classList.remove('hidden');
    renderErrorBanner('papers-error-banner', '');

    const year = document.getElementById('paper-filter-year')?.value || '全部';
    const province = document.getElementById('paper-filter-province')?.value || '全部';
    const track = document.getElementById('paper-filter-track')?.value || '全部';
    const keyword = (document.getElementById('paper-filter-keyword')?.value || '').trim();

    const params = new URLSearchParams({
      year: state.paperDecadeRange ? '全部' : year,
      province,
      track,
      keyword
    });

    try {
      const res = await fetch(`/api/papers?${params.toString()}`, { signal: controller.signal });
      if (!res.ok) {
        const errBody = await readJsonErrorBody(res);
        throw new Error(errBody.error || `套卷列表加载异常 (HTTP ${res.status})`);
      }
      const data = await res.json();
      if (reqId !== state.requestSeq.papers) return;

      let papers = Array.isArray(data.papers) ? data.papers : [];
      if (state.paperDecadeRange) {
        const { min, max } = state.paperDecadeRange;
        papers = papers.filter(p => Number(p.year) >= min && Number(p.year) <= max);
      }
      state.papers = papers;
      const countEl = document.getElementById('papers-matched-count');
      if (countEl) countEl.textContent = papers.length;
      renderPaperCards(papers);
    } catch (err) {
      if (err.name === 'AbortError' || controller.signal.aborted || reqId !== state.requestSeq.papers) return;
      console.error('Failed to fetch papers list:', err);
      renderErrorBanner('papers-error-banner', `套卷库加载失败：${err.message}`, 'retry-papers');
    } finally {
      if (reqId === state.requestSeq.papers && spinner) {
        spinner.classList.add('hidden');
      }
    }
  }

  function renderPaperCards(papers) {
    const container = document.getElementById('papers-cards-grid');
    if (!container) return;

    if (!Array.isArray(papers) || papers.length === 0) {
      container.innerHTML = `
        <div class="col-span-full bg-white rounded-2xl border border-slate-200 p-12 text-center text-slate-400 space-y-2">
          <i data-lucide="folder-search" class="w-12 h-12 mx-auto stroke-1"></i>
          <div class="text-sm font-semibold text-slate-600">未找到符合条件的整套试卷</div>
          <p class="text-xs">请调整年份、省份或年代筛选条件。</p>
        </div>
      `;
      refreshIcons();
      return;
    }

    container.innerHTML = papers.map(p => {
      let trackBadge = '<span class="bg-slate-100 text-slate-700 px-2 py-0.5 rounded font-semibold text-[11px]">统考</span>';
      if (p.track === '新高考') trackBadge = '<span class="bg-indigo-100 text-indigo-800 px-2 py-0.5 rounded font-semibold text-[11px]">新高考</span>';
      else if (p.track === '文理同卷') trackBadge = '<span class="bg-purple-100 text-purple-800 px-2 py-0.5 rounded font-semibold text-[11px]">文理同卷</span>';
      else if (p.track === '理科') trackBadge = '<span class="bg-blue-100 text-blue-800 px-2 py-0.5 rounded font-semibold text-[11px]">理科</span>';
      else if (p.track === '文科') trackBadge = '<span class="bg-emerald-100 text-emerald-800 px-2 py-0.5 rounded font-semibold text-[11px]">文科</span>';
      else if (p.track === '春考') trackBadge = '<span class="bg-amber-100 text-amber-800 px-2 py-0.5 rounded font-semibold text-[11px]">春考</span>';

      const pName = p.paper_name || '';
      const pType = p.paper_type || '';
      const pidAttr = escapeAttr(p.paper_id);
      const isMemoir = pName.includes('回忆版') || pType.includes('回忆版');
      const isNewCurriculum = pName.includes('全国新课程卷');

      return `
        <article class="bg-white rounded-2xl border border-slate-200/90 hover:border-blue-400 hover:shadow-md transition-all p-5 flex flex-col justify-between space-y-3 group">
          <div class="space-y-2">
            <div class="flex items-center justify-between text-xs gap-2">
              <div class="flex items-center space-x-1.5 flex-wrap">
                <span class="font-mono font-black text-blue-600 bg-blue-50 px-2 py-0.5 rounded">${escapeHtml(p.year)}年</span>
                <span class="font-semibold text-slate-700 bg-slate-100 px-2 py-0.5 rounded">${escapeHtml(p.province || '')}</span>
                ${trackBadge}
              </div>
              <span class="text-slate-400 text-[11px] font-mono shrink-0">共 ${escapeHtml(p.total_questions)} 题 · ${escapeHtml(p.total_score || 150)}分</span>
            </div>

            <h3 class="font-black text-slate-900 text-base group-hover:text-blue-600 transition-colors flex items-center gap-1.5">
              <span class="line-clamp-1 min-w-0">${escapeHtml(pName)}</span>
              ${isMemoir ? '<span class="bg-amber-100 text-amber-800 text-[10px] font-bold px-1.5 py-0.5 rounded border border-amber-300 shrink-0">回忆版</span>' : ''}
              ${isNewCurriculum ? '<span class="bg-blue-100 text-blue-800 text-[10px] font-bold px-1.5 py-0.5 rounded border border-blue-300 shrink-0">七省共用</span>' : ''}
            </h3>

            <p class="text-xs text-slate-500 line-clamp-1">
              ${escapeHtml(pType)} · ${isMemoir ? '民间考场回忆版审校' : '权威真题文献档案'}
            </p>
          </div>

          <div class="pt-3 border-t border-slate-100 flex items-center justify-between gap-2 text-xs">
            <button type="button" data-action="open-paper" data-paper-id="${pidAttr}" class="flex-1 py-2 bg-blue-600 hover:bg-blue-700 text-white font-bold rounded-xl shadow-sm transition-all flex items-center justify-center space-x-1.5">
              <i data-lucide="book-open" class="w-3.5 h-3.5"></i>
              <span>整卷浏览与刷题</span>
            </button>

            <button type="button" data-action="share-paper" data-paper-id="${pidAttr}" aria-label="复制 ${escapeAttr(pName)} 分享链接" title="复制本卷分享链接" class="px-2.5 py-2 bg-slate-100 hover:bg-blue-100 hover:text-blue-700 text-slate-600 rounded-xl transition-all">
              <i data-lucide="share-2" class="w-3.5 h-3.5"></i>
            </button>

            <button type="button" data-action="add-paper-basket" data-paper-id="${pidAttr}" aria-label="将 ${escapeAttr(pName)} 全卷加入试卷篮" title="全卷加入试卷篮" class="px-3 py-2 bg-slate-100 hover:bg-amber-100 hover:text-amber-800 text-slate-700 font-semibold rounded-xl transition-all">
              <i data-lucide="shopping-cart" class="w-3.5 h-3.5"></i>
            </button>
          </div>
        </article>
      `;
    }).join('');

    refreshIcons();
  }

  function syncReaderModeUI() {
    const label = document.getElementById('reader-mode-label');
    if (label) {
      label.textContent = (state.readerMode === 'teacher')
        ? '切换学生模考版 (交互刷题)'
        : '切换教师解析版 (含参考答案)';
    }
  }

  async function openFullPaper(paperId, syncHash = true) {
    if (!paperId) return;
    const reqId = ++state.requestSeq.paperDetail;
    if (state.controllers.paperDetail) {
      state.controllers.paperDetail.abort();
    }
    const controller = new AbortController();
    state.controllers.paperDetail = controller;

    try {
      const res = await fetch(`/api/paper?id=${encodeURIComponent(paperId)}`, { signal: controller.signal });
      if (!res.ok) {
        const errBody = await readJsonErrorBody(res);
        throw new Error(errBody.error || `试卷详情加载失败 (HTTP ${res.status})`);
      }
      const data = await res.json();
      if (reqId !== state.requestSeq.paperDetail) return;
      if (!data.paper) {
        showToast('未找到该试卷详情！', 'warning');
        return;
      }

      state.currentReaderPaper = data;
      state.readerMode = 'teacher';
      // Phase 2 fix: always sync #reader-mode-label on reopen!
      syncReaderModeUI();
      resetQuizAttempt('reader', false, 7200);

      let noteHtml = '';
      const pName = data.paper.paper_name || '';
      const pProv = data.paper.province || '';
      const pId = data.paper.paper_id || '';
      const pTrack = data.paper.track || '';

      if (pProv.includes('上海') && (pName.includes('春') || pId.includes('spring'))) {
        noteHtml = '<div class="mt-2 w-full text-xs text-amber-200/90 bg-amber-950/60 border border-amber-500/40 rounded-lg px-3 py-1.5 font-sans">【编者注】本卷为上海春季高考民间教研回忆版真题，试题与解析已按学界公认版本严格审校核定。</div>';
      } else if (data.paper.year === 2003 && (pProv.includes('天津') || pId.includes('tianjin'))) {
        const duplicateNote = (pTrack.includes('文') || pId.includes('liberal'))
          ? '第2题与第4题内容相同系当年试卷印刷真实排版缺陷，本站忠实保留历史原貌。'
          : '';
        noteHtml = `<div class="mt-2 w-full text-xs text-blue-200/90 bg-blue-950/60 border border-blue-500/40 rounded-lg px-3 py-1.5 font-sans">【编者注】2003年天津市高考数学实为教育部考试中心命制之全国新课程卷（津晋赣鲁皖黑青七省市共用）。${duplicateNote}</div>`;
      }

      const titleEl = document.getElementById('reader-paper-title');
      if (titleEl) titleEl.textContent = pName;
      const metaEl = document.getElementById('reader-paper-meta');
      if (metaEl) {
        metaEl.innerHTML = `
          <span class="bg-slate-800 px-2 py-0.5 rounded font-mono text-blue-300">${escapeHtml(data.paper.year)}年</span>
          <span class="bg-slate-800 px-2 py-0.5 rounded text-slate-200">${escapeHtml(pProv)}</span>
          <span class="bg-slate-800 px-2 py-0.5 rounded text-amber-300 font-medium">${escapeHtml(pTrack)}</span>
          <span class="text-slate-400">共 ${escapeHtml(data.total_questions)} 题 · 满分 ${escapeHtml(data.total_score)} 分</span>
          ${noteHtml}
        `;
      }

      renderReaderPaperContent();
      document.getElementById('full-paper-modal')?.classList.remove('hidden');
      syncBodyScrollLock();
      if (syncHash) {
        updateUrlHash(`paper=${encodeURIComponent(pId)}`);
      }
      refreshIcons();
    } catch (err) {
      if (err.name === 'AbortError' || controller.signal.aborted || reqId !== state.requestSeq.paperDetail) return;
      console.error('Failed to load paper detail:', err);
      showToast(`加载试卷失败：${err.message}`, 'error');
    }
  }

  function toggleReaderMode() {
    state.readerMode = (state.readerMode === 'teacher') ? 'student' : 'teacher';
    syncReaderModeUI();
    renderReaderPaperContent();
  }

  function renderReaderPaperContent() {
    if (!state.currentReaderPaper) return;
    const data = state.currentReaderPaper;
    const p = data.paper;
    const container = document.getElementById('reader-paper-content');
    if (!container) return;

    const isStudent = state.readerMode === 'student';
    renderQuizControlBar('reader', data.questions || [], isStudent);

    let html = `
      <div class="text-center pb-6 border-b-2 border-slate-900 space-y-2">
        <div class="text-xs tracking-widest text-slate-500 font-semibold uppercase">普通高等学校招生全国统一考试</div>
        <h1 class="text-2xl sm:text-3xl font-black text-slate-900 tracking-tight font-serif">${escapeHtml(p.paper_name)}</h1>
        <div class="text-xs text-slate-600 flex flex-wrap items-center justify-center gap-4 pt-1 font-serif">
          <span>考试时间：120 分钟</span>
          <span>试卷满分：${escapeHtml(data.total_score)} 分</span>
          <span>命题类别：${escapeHtml(p.paper_type)}</span>
        </div>
        <div class="max-w-md mx-auto pt-3 grid grid-cols-3 gap-2 text-xs border border-dashed border-slate-300 p-2.5 rounded font-sans">
          <span>姓名：<span class="border-b border-slate-400 inline-block w-16 sm:w-20"></span></span>
          <span>准考证号：<span class="border-b border-slate-400 inline-block w-14 sm:w-20"></span></span>
          <span>座位号：<span class="border-b border-slate-400 inline-block w-10 sm:w-12"></span></span>
        </div>
      </div>
    `;

    (data.questions || []).forEach((q, idx) => {
      const uidAttr = escapeAttr(q.uid);
      const inBasket = state.basket.some(b => b.uid === q.uid);
      const inWb = state.wrongbook.some(w => w.uid === q.uid);
      const optionsHtml = renderPaperOptionsHtml(q, 'reader', isStudent);
      const imagesHtml = renderExtraImagesHtml(q, {
        wrapperClass: 'flex flex-wrap justify-center gap-4 py-2',
        imgClass: 'max-h-48 object-contain rounded border border-slate-200 p-1 bg-white'
      });
      const teacherBox = renderPaperAnswerSolutionBoxHtml(q, 'reader', isStudent);
      const studentBlank = renderStudentAnswerBlankHtml(q, isStudent, 'reader');

      html += `
        <div class="exam-problem-item ${isStudent ? 'student-item' : 'teacher-item'} space-y-2 pb-5 border-b border-slate-100 last:border-b-0">
          <div class="exam-problem-header flex flex-wrap items-center justify-between gap-2 font-sans">
            <div class="font-bold text-slate-900 text-sm font-serif">
              ${idx + 1}. <span class="text-xs font-normal text-slate-500 font-sans">(${escapeHtml(q.score || 5)}分 · ${escapeHtml(q.section)})</span>
            </div>
            <div class="no-print flex flex-wrap items-center gap-3 text-xs font-sans">
              <button type="button" data-action="toggle-wrongbook" data-uid="${uidAttr}" data-source="reader" class="${inWb ? 'text-rose-600 font-semibold' : 'text-slate-500 hover:text-rose-600'} hover:underline flex items-center space-x-1">
                <i data-lucide="${inWb ? 'bookmark-check' : 'bookmark-plus'}" class="w-3.5 h-3.5"></i>
                <span>${inWb ? '已在错题本' : '收错题本'}</span>
              </button>
              <button type="button" data-action="open-adaptor" data-uid="${uidAttr}" class="text-purple-600 hover:text-purple-700 hover:underline flex items-center space-x-1">
                <i data-lucide="wand-2" class="w-3.5 h-3.5"></i>
                <span>精编变式</span>
              </button>
              <button type="button" data-action="toggle-reader-single-basket" data-uid="${uidAttr}" id="reader-basket-btn-${uidAttr}" class="${inBasket ? 'text-emerald-600 font-semibold' : 'text-blue-600'} hover:underline flex items-center space-x-1">
                <i data-lucide="${inBasket ? 'check' : 'plus'}" class="w-3.5 h-3.5"></i>
                <span>${inBasket ? '已入篮' : '单题入篮'}</span>
              </button>
            </div>
          </div>
          <div class="question-body whitespace-pre-wrap text-sm font-serif text-slate-800 leading-relaxed">${formatMathHtml(q.body)}</div>
          ${optionsHtml}
          ${imagesHtml}
          ${studentBlank}
          ${teacherBox}
        </div>
      `;
    });

    container.innerHTML = html;
    renderMath(container);
    refreshIcons();
  }

  function toggleSingleBasketItem(uid) {
    if (!state.currentReaderPaper) return;
    const q = state.currentReaderPaper.questions.find(item => item.uid === uid);
    if (!q) return;

    const idx = state.basket.findIndex(b => b.uid === uid);
    let nowInBasket = false;
    if (idx >= 0) {
      state.basket.splice(idx, 1);
      showToast(`试题 [${uid}] 已从试卷篮移除`, 'info', 2000);
    } else {
      state.basket.push(compressQuestionForStorage(q));
      nowInBasket = true;
      showToast(`试题 [${uid}] 已加入试卷篮！`, 'success', 2000);
    }
    persistBasket();
    updateBasketUI();
    renderQuestionsList();

    // Phase 2 fix: immediately sync the button state inside #full-paper-modal!
    const btn = document.getElementById(`reader-basket-btn-${uid}`);
    if (btn) {
      btn.className = `${nowInBasket ? 'text-emerald-600 font-semibold' : 'text-blue-600'} hover:underline flex items-center space-x-1`;
      btn.innerHTML = `<i data-lucide="${nowInBasket ? 'check' : 'plus'}" class="w-3.5 h-3.5"></i><span>${nowInBasket ? '已入篮' : '单题入篮'}</span>`;
      refreshIcons();
    }
  }

  function closeFullPaperModal() {
    stopQuizTimer('reader');
    document.getElementById('full-paper-modal')?.classList.add('hidden');
    syncBodyScrollLock();
    if (window.location.hash.startsWith('#paper=')) {
      updateUrlHash(`tab=${state.currentTab}`);
    }
  }

  function addCurrentReaderPaperToBasket() {
    if (!state.currentReaderPaper) return;
    const questions = state.currentReaderPaper.questions || [];
    let added = 0;
    questions.forEach(q => {
      if (!state.basket.some(b => b.uid === q.uid)) {
        state.basket.push(compressQuestionForStorage(q));
        added++;
      }
    });
    persistBasket();
    updateBasketUI();
    renderQuestionsList();
    renderReaderPaperContent();
    showToast(added > 0 ? `已将整套试卷（共 ${added} 道新试题）加入试卷篮！` : '本卷全部试题均已在试卷篮中', added > 0 ? 'success' : 'info');
  }

  async function addEntirePaperToBasket(paperId) {
    if (!paperId || state.addingPapers.has(paperId)) return;
    state.addingPapers.add(paperId);
    try {
      const res = await fetch(`/api/paper?id=${encodeURIComponent(paperId)}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (!Array.isArray(data.questions)) return;
      let added = 0;
      data.questions.forEach(q => {
        if (!state.basket.some(b => b.uid === q.uid)) {
          state.basket.push(compressQuestionForStorage(q));
          added++;
        }
      });
      persistBasket();
      updateBasketUI();
      renderQuestionsList();
      const paperTitle = data.paper?.paper_name || '该试卷';
      showToast(`【${paperTitle}】已加入试卷篮（新增 ${added} 题）！`, 'success');
    } catch (err) {
      console.error('Failed to add paper to basket:', err);
      showToast(`全卷入篮失败：${err.message}`, 'error');
    } finally {
      state.addingPapers.delete(paperId);
    }
  }

  function printReaderPaper() {
    document.body.classList.add('printing-modal');
    window.print();
  }

  window.addEventListener('afterprint', () => {
    document.body.classList.remove('printing-modal');
  });

  function exportReaderPaperLatex() {
    if (!state.currentReaderPaper) return;
    const p = state.currentReaderPaper;
    const tex = buildPaperLatexDocument({
      title: p.paper.paper_name,
      dateExpr: `${p.paper.year}年`,
      questions: p.questions || [],
      includeSolutions: state.readerMode === 'teacher'
    });
    downloadTextFile(`${p.paper.paper_name}.tex`, tex);
    showToast('已导出整卷 XeLaTeX 源码 (.tex)', 'success');
  }

  function exportReaderPaperMarkdown() {
    if (!state.currentReaderPaper) return;
    const p = state.currentReaderPaper;
    const md = buildPaperMarkdownDocument({
      title: p.paper.paper_name,
      timeMinutes: 120,
      totalScore: p.total_score,
      modeLabel: '',
      questions: p.questions || [],
      includeSolutions: state.readerMode === 'teacher',
      answerLabel: '【答案】',
      solutionLabel: '【解析】'
    });
    downloadTextFile(`${p.paper.paper_name}.md`, md, 'text/markdown;charset=utf-8');
    showToast('已导出整卷纯净 Markdown (.md)', 'success');
  }

  // Expose minimal clean API on window for debugging & inspection
  window.GaokaoMathApp = {
    formatMathHtml,
    sanitizeHtmlFragment,
    switchTab,
    openFullPaper,
    buildPaperLatexDocument,
    buildPaperMarkdownDocument
  };

})(typeof window !== 'undefined' ? window : globalThis);

#!/usr/bin/env python3
"""
Stylus Material patch #2 (runs after patch.py; patch.py calls it automatically).

  - Search / replace bar in the editor top panel (new "Search" toolbar button)
  - Gboard / Android text-selection fixes for CodeMirror 5:
      * line numbers no longer end up in selection, Copy, Cut (numbers are drawn by CSS, not text)
      * Gboard Backspace / "Clear" on a selection no longer desyncs the editor display
      * Gboard Copy / Cut (text-editing panel) no longer adds blank lines: CodeMirror line DOM is retagged
        at build time so Gecko's IME text has exactly one newline per line (no gutter/number/pre extras)

Standalone: python patch2.py [repo]   (after patch.py)
"""
import re
import sys
from pathlib import Path

GBOARD_JS = r'''import {CodeMirror} from '@/cm';
import './gboard-fix.css';

const strip = el => {
  const t = el.textContent;
  if (t) {
    el.dataset.ln = t;
    el.textContent = '';
  }
};

const scan = node => {
  if (node.nodeType !== 1) return;
  if (node.classList.contains('CodeMirror-linenumber')) {
    strip(node);
  } else {
    for (const el of node.querySelectorAll('.CodeMirror-linenumber')) strip(el);
  }
};

CodeMirror.defineInitHook(cm => {
  const div = cm.display.lineDiv;
  new MutationObserver(list => {
    for (const m of list) {
      const t = m.target;
      if (t.nodeType === 1 && t.classList.contains('CodeMirror-linenumber')) strip(t);
      for (const n of m.addedNodes) scan(n);
    }
  }).observe(div, {childList: true, subtree: true});
  scan(div);
});

const cmOf = t => (t && t.nodeType === 1 ? t : t && t.parentElement)?.closest?.('.CodeMirror')?.CodeMirror;
const norm = s => s.replace(/[\s\u200b]/g, '');
const DELETE = /^delete(Content|Word|SoftLine|HardLine|Entire)/;
const HEAL = /^(delete|insertFromPaste|insertReplacement)/;
const timers = new WeakMap();
const pend = new WeakMap();
const cancelPend = cm => {
  const t = pend.get(cm);
  if (t) {
    clearTimeout(t);
    pend.delete(cm);
  }
};

addEventListener('beforeinput', e => {
  if (e.isComposing || !e.cancelable || !DELETE.test(e.inputType)) return;
  const cm = cmOf(e.target);
  if (!cm || cm.isReadOnly()) return;
  const sel = getSelection();
  if (!sel || sel.isCollapsed) return;
  try {
    cm.display.input.pollSelection?.();
  } catch {
    // ignore
  }
  if (cm.somethingSelected() && norm(cm.getSelection()) === norm(sel.toString())) {
    e.preventDefault();
    cancelPend(cm);
    pend.set(cm, setTimeout(() => {
      pend.delete(cm);
      if (cm.somethingSelected()) cm.replaceSelection('', null, '+delete');
    }, 90));
  }
}, true);

const onClip = e => {
  const cm = cmOf(e.target);
  if (!cm) return;
  try {
    cm.display.input.pollSelection?.();
  } catch {
    // ignore
  }
  if (!cm.somethingSelected()) return;
  const text = cm.getSelections().join('\n');
  try {
    e.clipboardData?.setData('text/plain', text);
  } catch {
    // ignore
  }
  e.preventDefault();
  // some Android builds drop clipboardData in selection-menu copy: write it directly too
  setTimeout(() => navigator.clipboard?.writeText(text).catch(() => {}), 0);
  if (e.type === 'cut') cm.replaceSelection('', null, 'cut');
};
addEventListener('copy', onClip, true);
addEventListener('cut', onClip, true);

const textOf = e => e.clipboardData?.getData('text/plain') || e.clipboardData?.getData('text') || '';

const lf = s => s.replace(/\r\n?/g, '\n');

let toastEl;
let toastTimer;
const pasted = text => {
  if (!toastEl) {
    toastEl = document.getElementById('md-snack');
    if (!toastEl) {
      toastEl = document.createElement('div');
      toastEl.id = 'md-snack';
      document.body.append(toastEl);
    }
  }
  toastEl.textContent = `Pasted ${lf(text).length} chars`;
  toastEl.classList.add('on');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toastEl.classList.remove('on'), 1800);
};

const put = (cm, text, origin) => {
  if (!text || cm.isReadOnly()) return;
  cm.replaceSelection(lf(text), 'end', origin);
  if (origin === 'paste') pasted(text);
};

const readClip = cm => {
  const fallback = () => {
    try {
      const ta = document.createElement('textarea');
      ta.style.cssText = 'position:fixed;left:-999px;top:0;opacity:0';
      document.body.append(ta);
      ta.focus();
      const ok = document.execCommand('paste');
      const v = ta.value;
      ta.remove();
      cm.focus();
      if (ok && v) put(cm, v, 'paste');
    } catch {
      // ignore
    }
  };
  try {
    navigator.clipboard.readText().then(t => (t ? put(cm, t, 'paste') : fallback()), fallback);
  } catch {
    fallback();
  }
};

addEventListener('paste', e => {
  const cm = cmOf(e.target);
  if (!cm) return;
  cancelPend(cm);
  if (cm.isReadOnly()) return;
  const text = textOf(e);
  if (text) {
    pasted(text);
    return;
  }
  e.preventDefault();
  e.stopImmediatePropagation();
  readClip(cm);
}, true);

// Gboard's Paste is an IME commit, not a "paste" event. Gecko then edits CodeMirror's DOM itself,
// which can eat line breaks and detach gutters (Node.removeChild error). Apply such commits to the
// document ourselves and rebuild the lines.
let ime;

addEventListener('compositionstart', e => {
  ime = null;
  const cm = cmOf(e.target);
  if (!cm) return;
  cancelPend(cm);
  if (cm.isReadOnly() || cm.getOption('inputStyle') !== 'contenteditable') return;
  const input = cm.display.input;
  if (input.readDOMTimeout != null) return;
  if (input.composing?.done) input.composing = null;
  try {
    input.pollSelection();
  } catch {
    // ignore
  }
  if (cm.listSelections().length > 1) return;
  const [from, to] = [cm.getCursor('from'), cm.getCursor('to')];
  ime = {cm, from, to, data: e.data, t: performance.now()};
}, true);

addEventListener('compositionend', e => {
  const c = ime;
  ime = null;
  const cm = cmOf(e.target);
  if (!c || c.cm !== cm) return;
  const text = lf(e.data || '');
  const changed = text !== lf(c.data || '');
  const bulk = changed && (text.includes('\n') || text.length > 30);
  // started and committed at once: Paste or a suggestion, not typing
  const paste = bulk || changed && text.length > 1 && performance.now() - c.t < 100;
  if (!paste && c.from.line === c.to.line) return;
  const input = cm.display.input;
  e.stopImmediatePropagation();
  input.composing = {data: text, done: false};
  setTimeout(() => {
    clearTimeout(input.readDOMTimeout);
    input.readDOMTimeout = null;
    input.composing = null;
    cm.operation(() => {
      cm.setSelection(c.from, c.to);
      cm.replaceSelection(text, 'end', paste ? 'paste' : '+input');
      cm.setOption('mode', cm.getOption('mode')); // redraws every line
    });
    cm.scrollIntoView(null, 80);
    if (bulk) pasted(text);
    else if (paste) {
      navigator.clipboard?.readText().then(t => lf(t) === text && pasted(text), () => {});
    }
  });
}, true);

addEventListener('beforeinput', e => {
  if (!/^insert/.test(e.inputType || '')) return;
  const cm0 = cmOf(e.target);
  if (cm0) cancelPend(cm0);
  if (e.isComposing || !e.cancelable || !/^(insertText|insertFromPaste|insertReplacementText)$/.test(e.inputType)) return;
  const cm = cm0;
  if (!cm || cm.isReadOnly() || !cm.somethingSelected()) return;
  const text = e.dataTransfer?.getData('text/plain') || e.data || '';
  e.preventDefault();
  if (text) put(cm, text, e.inputType === 'insertFromPaste' ? 'paste' : '+input');
  else if (e.inputType === 'insertFromPaste') readClip(cm);
}, true);

addEventListener('input', e => {
  if (e.isComposing || !HEAL.test(e.inputType || '')) return;
  const cm = cmOf(e.target);
  if (!cm) return;
  clearTimeout(timers.get(cm));
  timers.set(cm, setTimeout(() => cm.refresh(), 150));
}, true);
'''

GBOARD_CSS = r'''.CodeMirror-linenumber[data-ln]::before { content: attr(data-ln); }
.CodeMirror-gutters,
.CodeMirror-gutter-wrapper,
.CodeMirror-linenumber {
  -webkit-user-select: none !important;
  -moz-user-select: none !important;
  user-select: none !important;
}
'''

SEARCH_JS = r'''import {CodeMirror} from '@/cm';
import editor from './editor';
import './search-bar.css';

const ICON = {
  up: 'M7.41 15.41L12 10.83l4.59 4.58L18 14l-6-6-6 6z',
  down: 'M7.41 8.59L12 13.17l4.59-4.58L18 10l-6 6-6-6z',
  swap: 'M6.99 11L3 15l3.99 4v-3H14v-2H6.99v-3zM21 9l-3.99-4v3H10v2h7.01v3L21 9z',
  close: 'M19 6.41L17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z',
};
const MAX = 9999;

let header;
let bar;
let findEl;
let replEl;
let repRow;
let countEl;
let toggleEl;
let isOpen = false;
let isRep = false;
let cur = null;
let timer;
let tallyTimer;
let holdUntil = 0;
let lp = null;
let lpClear;
const LP_MIN = 250;
const LP_MAX = 2000;
const LP_MOVE = 12;
const overlays = new Map();

const btn = (a, d, title) =>
  `<span class="md-sb-btn" role="button" tabindex="0" data-a="${a}" title="${title}" aria-label="${title}">` +
  `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${d}"/></svg></span>`;
const esc = s => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
const fold = s => s === s.toLowerCase();
const getEds = () => editor.getEditors(true).filter(Boolean);
const NL = '\u21b5';
const dec = v => v.replace(/\u21b5/g, '\n');
const clean = s => s.replace(/\r\n?/g, '\n').replace(/\u00a0/g, ' ').replace(/[\u200b-\u200f\u2060\ufeff\u00ad]/g, '');
const Q = {raw: null, s: '', q: '', o: {caseFold: true}};

// Parsed query. Multi-line text from Gboard/IME copy can differ from the document in blank lines,
// indentation, trailing spaces or invisible characters: when the exact text is nowhere in the
// document, fall back to a whitespace-tolerant RegExp (decided once per query text).
function getQ() {
  const raw = findEl.value;
  if (raw === Q.raw) return Q;
  const s = clean(dec(raw));
  const caseFold = fold(s);
  const o = {caseFold};
  let q = s;
  if (s.includes('\n') && s.trim() && !getEds().some(cm => cm.getSearchCursor(s, startOf(cm), o).findNext())) {
    const head = /^\s*/.exec(s)[0];
    const tail = /\s*$/.exec(s)[0];
    q = new RegExp(
      (head && (head.includes('\n') ? '\\n[ \\t]*' : '[ \\t]*')) +
      s.trim().split(/\s+/).map(esc).join('\\s+') +
      (tail && (tail.includes('\n') ? '[ \\t]*\\n' : '[ \\t]*')),
      caseFold ? 'gi' : 'g');
  }
  Object.assign(Q, {raw, s, q, o});
  return Q;
}
const startOf = cm => ({line: cm.firstLine(), ch: 0});
const endOf = cm => ({line: cm.lastLine(), ch: cm.getLine(cm.lastLine()).length});

function activeCm(eds = getEds()) {
  return eds.reduce((a, b) => ((b.lastActive || 0) > (a.lastActive || 0) ? b : a), eds[0]);
}

function setOverlay(cm, s) {
  const old = overlays.get(cm);
  if (old) {
    cm.removeOverlay(old);
    overlays.delete(cm);
  }
  if (!s || s.includes('\n')) return;
  const rx = new RegExp(esc(s), fold(s) ? 'gi' : 'g');
  const ov = {
    token(stream) {
      rx.lastIndex = stream.pos;
      const m = rx.exec(stream.string);
      if (m && m.index === stream.pos) {
        stream.pos += m[0].length || 1;
        return 'md-find';
      }
      if (m) stream.pos = m.index;
      else stream.skipToEnd();
    },
  };
  cm.addOverlay(ov);
  overlays.set(cm, ov);
}

function clearCur() {
  if (cur) cur.mark.clear();
  cur = null;
}

let selfSel = 0;

function select(cm, from, to) {
  clearCur();
  selfSel++;
  try {
    cm.setSelection(from, to);
  } finally {
    selfSel--;
  }
  cm.scrollIntoView({from, to}, 120);
  cm.lastActive = Date.now();
  cur = {cm, mark: cm.markText(from, to, {className: 'md-find-cur'})};
}

function step(dir, inclusive) {
  const {s, q, o} = getQ();
  const eds = getEds();
  if (!s || !eds.length) return false;
  const n = eds.length;
  const start = Math.max(0, eds.indexOf(activeCm(eds)));
  for (let i = 0; i <= n; i++) {
    const cm = eds[((start + dir * i) % n + n) % n];
    if (!overlays.has(cm)) setOverlay(cm, s);
    let from;
    if (i === 0) from = cm.getCursor(dir > 0 && !inclusive ? 'to' : 'from');
    else from = dir > 0 ? startOf(cm) : endOf(cm);
    const c = cm.getSearchCursor(q, from, o);
    if (c.find(dir < 0)) {
      select(cm, c.from(), c.to());
      return true;
    }
  }
  return false;
}

function tally(replaced) {
  if (replaced != null) {
    holdUntil = Date.now() + 1500;
    countEl.textContent = `${replaced} replaced`;
    countEl.classList.remove('none');
    return;
  }
  const {s, q, o} = getQ();
  if (!s) {
    countEl.textContent = '';
    countEl.classList.remove('none');
    return;
  }
  const f = cur && cur.mark.find();
  let total = 0;
  let idx = 0;
  for (const cm of getEds()) {
    const c = cm.getSearchCursor(q, startOf(cm), o);
    while (total < MAX && c.findNext()) {
      total++;
      if (!idx && f && cm === cur.cm && c.from().line === f.from.line && c.from().ch === f.from.ch) idx = total;
    }
  }
  countEl.textContent = total ? `${idx || '-'}/${total}${total >= MAX ? '+' : ''}` : '0/0';
  countEl.classList.toggle('none', !total);
}

function scheduleTally() {
  if (!isOpen || !findEl || !findEl.value) return;
  clearTimeout(tallyTimer);
  tallyTimer = setTimeout(() => {
    tallyTimer = 0;
    if (Date.now() < holdUntil) return;
    tally();
  }, 200);
}

const cmOfNode = t => (t && t.nodeType === 1 ? t : t && t.parentElement)?.closest?.('.CodeMirror')?.CodeMirror;

function matchAround(cm, from, to) {
  const {s, q, o} = getQ();
  if (!s || s.includes('\n') || from.line !== to.line) return null;
  const c = cm.getSearchCursor(q, {line: from.line, ch: 0}, o);
  while (c.findNext()) {
    const a = c.from();
    const b = c.to();
    if (a.line !== from.line) break;
    if (a.ch <= from.ch && b.ch >= to.ch) return {from: a, to: b};
    if (a.ch > to.ch) break;
  }
  return null;
}

function onCursor(cm) {
  if (!lp || lp.done || lp.cm !== cm || !isOpen || !findEl || !findEl.value) return;
  const dt = Date.now() - lp.t;
  if (dt < LP_MIN || dt > LP_MAX) return;
  if (!cm.somethingSelected() && dt < 500) return;
  const m = matchAround(cm, cm.getCursor('from'), cm.getCursor('to'));
  if (!m) return;
  lp.done = true;
  const apply = () => {
    const a = cm.getCursor('from');
    const b = cm.getCursor('to');
    if (a.line !== m.from.line || a.ch !== m.from.ch || b.line !== m.to.line || b.ch !== m.to.ch) {
      cm.setSelection(m.from, m.to);
    }
  };
  setTimeout(() => {
    apply();
    clearCur();
    cur = {cm, mark: cm.markText(m.from, m.to, {className: 'md-find-cur'})};
    cm.lastActive = Date.now();
    tally();
  }, 0);
  for (const ms of [60, 160, 300]) setTimeout(apply, ms);
}

function onChange() {
  scheduleTally();
}

// manual selection / caret move elsewhere: drop the "current match" mark (no double highlight)
function onSel(cm) {
  if (selfSel || !cur || cur.cm !== cm) return;
  const f = cur.mark.find();
  if (!f || CodeMirror.cmpPos(cm.getCursor('from'), f.from) || CodeMirror.cmpPos(cm.getCursor('to'), f.to)) clearCur();
}

CodeMirror.defineInitHook(cm => {
  cm.on('cursorActivity', onCursor);
  cm.on('cursorActivity', onSel);
  cm.on('change', onChange);
});

const lpEnd = () => {
  clearTimeout(lpClear);
  lpClear = setTimeout(() => {
    lp = null;
  }, 700);
};
const LP_OPT = {capture: true, passive: true};
addEventListener('touchstart', e => {
  clearTimeout(lpClear);
  const t = e.touches[0];
  const cm = e.touches.length === 1 && cmOfNode(e.target);
  lp = cm ? {cm, t: Date.now(), x: t.clientX, y: t.clientY, done: false} : null;
}, LP_OPT);
addEventListener('touchmove', e => {
  if (!lp) return;
  const t = e.touches[0];
  if (Math.abs(t.clientX - lp.x) > LP_MOVE || Math.abs(t.clientY - lp.y) > LP_MOVE) lp = null;
}, LP_OPT);
addEventListener('touchend', lpEnd, LP_OPT);
addEventListener('touchcancel', lpEnd, LP_OPT);

function refresh() {
  clearTimeout(timer);
  const {s} = getQ();
  for (const cm of getEds()) setOverlay(cm, s);
  clearCur();
  if (s) step(1, true);
  tally();
}

function replaceOne() {
  const {s, q, o} = getQ();
  if (!s) return;
  const cm = cur ? cur.cm : activeCm();
  if (!cm) return;
  if (cm.somethingSelected()) {
    const a = cm.getCursor('from');
    const b = cm.getCursor('to');
    const c = cm.getSearchCursor(q, a, o);
    if (c.findNext() && !CodeMirror.cmpPos(c.from(), a) && !CodeMirror.cmpPos(c.to(), b)) {
      clearCur();
      cm.replaceSelection(clean(dec(replEl.value)), 'end');
    }
  }
  step(1);
  tally();
}

function replaceAll() {
  const {s, q, o} = getQ();
  if (!s) return;
  const r = clean(dec(replEl.value));
  let n = 0;
  clearCur();
  for (const cm of getEds()) {
    cm.operation(() => {
      const c = cm.getSearchCursor(q, startOf(cm), o);
      while (n < 1e5 && c.findNext()) {
        c.replace(r);
        n++;
      }
    });
  }
  tally(n);
}

function open() {
  if (!isOpen) {
    isOpen = true;
    bar.hidden = false;
    header.classList.add('md-sb-on');
    const cm = activeCm();
    if (cm && cm.somethingSelected()) {
      const t = cm.getSelection();
      if (t && t.length < 200 && !t.includes('\n')) findEl.value = t;
    }
    if (findEl.value) refresh();
  }
  findEl.focus();
  findEl.select();
}

function close() {
  isOpen = false;
  bar.hidden = true;
  clearTimeout(timer);
  header.classList.remove('md-sb-on');
  for (const cm of getEds()) setOverlay(cm, '');
  clearCur();
}

function clearOrClose() {
  if (findEl.value) {
    findEl.value = '';
    refresh();
    findEl.focus();
  } else {
    close();
  }
}

function toggleReplace() {
  isRep = !isRep;
  repRow.hidden = !isRep;
  toggleEl.classList.toggle('on', isRep);
  if (isRep) replEl.focus();
}

const ACTIONS = {
  prev: () => {
    step(-1);
    tally();
  },
  next: () => {
    step(1);
    tally();
  },
  toggle: toggleReplace,
  x: clearOrClose,
  rep: replaceOne,
  all: replaceAll,
};

function build() {
  bar = document.createElement('div');
  bar.id = 'md-sb';
  bar.hidden = true;
  const field = (id, ph, extra) =>
    `<div class="md-sb-field"><input id="${id}" type="text" placeholder="${ph}" autocomplete="off" ` +
    `autocapitalize="off" autocorrect="off" spellcheck="false" enterkeyhint="${id === 'md-sb-find' ? 'search' : 'done'}">${extra}</div>`;
  bar.innerHTML =
    '<div class="md-sb-row">' +
    field('md-sb-find', 'Search', '<span class="md-sb-count"></span>') +
    btn('prev', ICON.up, 'Previous match') +
    btn('next', ICON.down, 'Next match') +
    btn('toggle', ICON.swap, 'Replace') +
    btn('x', ICON.close, 'Clear / close') +
    '</div>' +
    '<div class="md-sb-row md-sb-rep" hidden>' +
    field('md-sb-repl', 'Replace with', '') +
    '<span class="md-sb-btn md-sb-txt" role="button" tabindex="0" data-a="rep">Replace</span>' +
    '<span class="md-sb-btn md-sb-txt" role="button" tabindex="0" data-a="all">All</span>' +
    '</div>';
  findEl = bar.querySelector('#md-sb-find');
  replEl = bar.querySelector('#md-sb-repl');
  repRow = bar.querySelector('.md-sb-rep');
  countEl = bar.querySelector('.md-sb-count');
  toggleEl = bar.querySelector('[data-a="toggle"]');
  header.append(bar);

  // keep keyboard and focus in the input while tapping bar buttons
  bar.addEventListener('mousedown', e => {
    if (e.target.closest('[data-a]')) e.preventDefault();
  });
  bar.addEventListener('click', e => {
    const el = e.target.closest('[data-a]');
    if (el) ACTIONS[el.dataset.a]();
  });
  bar.addEventListener('keydown', e => {
    const el = e.target.closest('[data-a]');
    if (el && (e.key === 'Enter' || e.key === ' ')) {
      e.preventDefault();
      ACTIONS[el.dataset.a]();
    }
  });
  // Firefox flattens newlines in single-line inputs: keep them as a visible marker (decoded by dec())
  const multiline = el => {
    const put = t => {
      const v = t.replace(/\r\n?|\n/g, NL);
      if (!document.execCommand('insertText', false, v)) {
        el.setRangeText(v, el.selectionStart, el.selectionEnd, 'end');
        el.dispatchEvent(new Event('input', {bubbles: true}));
      }
    };
    el.addEventListener('paste', e => {
      const t = e.clipboardData && e.clipboardData.getData('text/plain');
      if (t && /[\r\n]/.test(t)) {
        e.preventDefault();
        put(t);
      }
    });
    el.addEventListener('beforeinput', e => {
      const t = e.data || (e.dataTransfer && e.dataTransfer.getData('text/plain'));
      if (t && /[\r\n]/.test(t) && e.cancelable && !e.isComposing) {
        e.preventDefault();
        put(t);
      }
    });
  };
  multiline(findEl);
  multiline(replEl);
  findEl.addEventListener('input', () => {
    clearTimeout(timer);
    timer = setTimeout(refresh, 80);
  });
  findEl.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      clearTimeout(timer);
      ACTIONS[e.shiftKey ? 'prev' : 'next']();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  });
  replEl.addEventListener('keydown', e => {
    if (e.key === 'Enter') {
      e.preventDefault();
      e.stopPropagation();
      replaceOne();
    } else if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      close();
    }
  });
}

export default function SearchBar() {
  header = document.getElementById('header');
  const el = document.getElementById('cm-search');
  if (!header || !el) return;
  build();
  el.addEventListener('mousedown', e => e.preventDefault());
  el.addEventListener('click', open);
  el.addEventListener('keydown', e => {
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      open();
    }
  });
}
'''

SEARCH_CSS = r'''/* row 1: Styles, Beautify, RegExp ... Select all, Search, Copy, Paste (right); row 2: the rest. Fits in one row when possible (.md-one-row) */
.compact-layout #stylus-edit #header #cancel-button { order: 10; }
.compact-layout #stylus-edit #header #beautify { order: 11; }
.compact-layout #stylus-edit #header #testRE { order: 12; }
.compact-layout #stylus-edit #header #cm-select-all { order: 13; margin-left: auto !important; }
.compact-layout #stylus-edit #header #cm-search { order: 14; }
.compact-layout #stylus-edit #header #cm-copy { order: 15; }
.compact-layout #stylus-edit #header #cm-paste { order: 16; }
.compact-layout #stylus-edit #header .md-break-3 { order: 17; }
.compact-layout #stylus-edit #header #from-mozilla { order: 18; }
.compact-layout #stylus-edit #header #to-mozilla { order: 19; }
.compact-layout #stylus-edit #header #basic-info a[href*="Writing-styles"] { order: 20; }
.compact-layout #stylus-edit #header #usercss-docs { order: 21; }
.compact-layout #stylus-edit #header #url { order: 22; margin: 0 !important; }
.compact-layout #stylus-edit #header #preview-error { order: 23; }
.compact-layout #stylus-edit #header #new-as { order: 24; }
.compact-layout #stylus-edit #header.md-one-row .md-break-3 { display: none !important; }
.compact-layout #stylus-edit #header.md-one-row #from-mozilla { order: 13; }
.compact-layout #stylus-edit #header.md-one-row #to-mozilla { order: 14; }
.compact-layout #stylus-edit #header.md-one-row #basic-info a[href*="Writing-styles"] { order: 15; }
.compact-layout #stylus-edit #header.md-one-row #usercss-docs { order: 16; }
.compact-layout #stylus-edit #header.md-one-row #url { order: 17; }
.compact-layout #stylus-edit #header.md-one-row #preview-error { order: 18; }
.compact-layout #stylus-edit #header.md-one-row #cm-select-all { order: 20; }
.compact-layout #stylus-edit #header.md-one-row #cm-search { order: 21; }
.compact-layout #stylus-edit #header.md-one-row #cm-copy { order: 22; }
.compact-layout #stylus-edit #header.md-one-row #cm-paste { order: 23; }
.compact-layout #stylus-edit #header :is(#cancel-button, #cm-search, #beautify, #testRE, #cm-select-all, #cm-copy, #cm-paste, #from-mozilla, #to-mozilla, #basic-info a[href*="Writing-styles"], #usercss-docs, #url, #preview-error) {
  flex: 0 0 auto !important;
  width: clamp(44px, calc((100% - 24px) / 7), 60px) !important;
  min-width: 0 !important;
  max-width: none !important;
}
.compact-layout #stylus-edit #header.md-one-row :is(#cancel-button, #cm-search, #beautify, #testRE, #cm-select-all, #cm-copy, #cm-paste, #from-mozilla, #to-mozilla, #basic-info a[href*="Writing-styles"], #usercss-docs, #url, #preview-error) {
  width: clamp(40px, calc((100% - (var(--md-n, 8) - 1) * 4px) / var(--md-n, 8)), 62px) !important;
}
.compact-layout #stylus-edit #header.md-one-row [data-label]:not(#cancel-button)::after,
.compact-layout #stylus-edit #header.md-one-row #cancel-button::before {
  white-space: normal !important;
  overflow-wrap: anywhere;
  font-size: 10px !important;
  line-height: 1.1 !important;
}
.compact-layout #stylus-edit #header #preview-error[hidden],
.compact-layout #stylus-edit #header #url:not([href^="http"]) { display: none !important; }

/* search bar: replaces the toolbar rows while open (normal flow, no fixed heights) */
.compact-layout #stylus-edit #header.md-sb-on :is([data-label], .md-break, details, #new-as) { display: none !important; }
#header > #md-sb {
  order: 4;
  flex: 1 1 100%;
  box-sizing: border-box;
  margin: 0 !important;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}
#md-sb[hidden], #md-sb .md-sb-row[hidden] { display: none !important; }
#md-sb .md-sb-row { display: flex; align-items: center; gap: 2px; }
#md-sb .md-sb-field {
  display: flex;
  align-items: center;
  flex: 1 1 auto;
  min-width: 0;
  height: 40px;
  margin-right: 2px;
  border-radius: 20px;
  background: var(--md-surface-v, #e3e7f2);
}
#md-sb .md-sb-field:focus-within { box-shadow: 0 0 0 2px var(--md-primary, #0b57d0); }
#md-sb input {
  display: block;
  flex: 1 1 auto;
  width: auto;
  min-width: 0;
  height: 40px;
  min-height: 0;
  box-sizing: border-box;
  margin: 0;
  padding: 0 6px 0 14px;
  border: 0 !important;
  border-radius: 20px !important;
  outline: none !important;
  background: transparent !important;
  color: var(--md-text, inherit) !important;
  font: 14px/1.2 var(--family, system-ui, sans-serif);
  box-shadow: none;
}
#md-sb .md-sb-field:not(:has(.md-sb-count)) input,
#md-sb .md-sb-field:has(.md-sb-count:empty) input { padding-right: 14px; }
#md-sb input:focus { box-shadow: none !important; }
#md-sb .md-sb-count {
  flex: 0 0 auto;
  min-width: 36px;
  padding: 0 14px 0 6px;
  text-align: right;
  white-space: nowrap;
  color: var(--md-text-2, #555);
  font: 500 13px/1 var(--family, system-ui, sans-serif);
  font-variant-numeric: tabular-nums;
  -webkit-user-select: none;
  user-select: none;
  pointer-events: none;
}
#md-sb .md-sb-count:empty { display: none; }
#md-sb .md-sb-count.none { color: var(--md-danger, #b3261e); }
#md-sb .md-sb-btn {
  flex: 0 0 auto;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-sizing: border-box;
  width: 38px;
  height: 38px;
  border-radius: 19px;
  color: var(--md-text-2, #555);
  cursor: pointer;
  user-select: none;
  -webkit-tap-highlight-color: transparent;
  touch-action: manipulation;
}
#md-sb .md-sb-btn:active { background: var(--md-primary-c, #d3e3fd); }
#md-sb .md-sb-btn.on { background: var(--md-primary-c, #d3e3fd); color: var(--md-on-primary-c, #041e49); }
#md-sb .md-sb-btn svg { width: 22px; height: 22px; fill: currentColor; }
#md-sb .md-sb-txt {
  width: auto;
  padding: 0 12px;
  color: var(--md-primary, #0b57d0);
  font: 500 13px/1 var(--family, system-ui, sans-serif);
}
.cm-md-find { background: rgba(135, 206, 250, .38); }
.md-find-cur { background: rgba(100, 190, 250, .55) !important; }
.CodeMirror-focused .md-find-cur { background: transparent !important; }
'''

CM_DOM_JS = r'''
'use strict';

const {makePatchOptions} = require('./util');

// Gecko builds the IME text (Gboard Copy/Cut/Select all) by adding "\n" before every element that
// is not an inline tag. A CodeMirror 5 line is div + gutter div + number div + marker divs + pre,
// so copied text got 4-6 newlines per line. Only the line's <pre> keeps a block tag (exactly one
// "\n" per line); the rest becomes <cm-x> (unknown tag, no line break; styled display:block).
const X = '$1"cm-x"$2';

module.exports = makePatchOptions([
  ['codemirror',
    [/(lineView\.node = elt\()"div"(, null, null, "position: relative"\))/, X],
    [/(wrap\.insertBefore\(elt\()"div"(, null, cls\))/, X],
    [/(lineView\.gutterBackground = elt\()"div"()/, X],
    [/(lineView\.gutter = elt\()"div"()/, X],
    [/(elt\()"div"(, lineNumberFor\()/, X],
    [/(gutterWrap\.appendChild\(elt\()"div"(, \[found\])/, X],
    // empty line: its zero-width space text node is copied too; draw it with ::before instead
    [/(zwspSupported \? elt\("span", )"\\u200b"(\) :)/, '$1null, "md-zw"$2'],
    // native IME edits may already have removed these nodes: removeChild would throw
    [/lineView\.node\.removeChild\((lineView\.gutter)\)/, '$1.remove()'],
    [/lineView\.node\.removeChild\((lineView\.gutterBackground)\)/, '$1.remove()'],
    [/cm\.display\.lineSpace\.removeChild\((kludge)\)/, '$1.remove()'],
    // md-zw empty lines have no text: keep them when CodeMirror reads edited DOM back
    [/(node\.textContent\.length == 0)(\) \{ return \})/, '$1 && !node.querySelector(".md-zw")$2'],
  ],
  ['codemirror/addon/fold/foldgutter',
    [/(var elt = document\.createElement\()"div"(\))/, X],
  ],
  ['codemirror/addon/lint/lint',
    [/(var marker = document\.createElement\()"div"(\), inner = marker;)/, X],
    [/(inner = marker\.appendChild\(document\.createElement\()"div"(\))/, X],
  ],
]);
'''.lstrip()

CM_DOM_CSS_ANCHOR = '.CodeMirror-linenumber {\n  cursor: pointer; /* for bookmarking */\n}\n'
CM_DOM_CSS = CM_DOM_CSS_ANCHOR + r'''cm-x {
  display: block;
}
.md-zw::before {
  content: "\200b";
}
'''

TOOLBAR_JS = r'''const IDS = ['cancel-button', 'cm-search', 'beautify', 'testRE', 'cm-select-all', 'cm-copy', 'cm-paste',
  'from-mozilla', 'to-mozilla', 'usercss-docs', 'url', 'preview-error'];
const MIN = 40;

export default function ToolbarFit() {
  const h = document.getElementById('header');
  if (!h) return;
  let raf = 0;
  const run = () => {
    raf = 0;
    if (h.classList.contains('md-sb-on')) return;
    const list = [
      ...IDS.map(id => document.getElementById(id)),
      h.querySelector('#basic-info a[href*="Writing-styles"]'),
    ].filter(el => el && el.getClientRects().length);
    const n = list.length;
    if (!n) return;
    const cs = getComputedStyle(h);
    const inner = h.clientWidth - (parseFloat(cs.paddingLeft) || 0) - (parseFloat(cs.paddingRight) || 0);
    const gap = parseFloat(cs.columnGap) || 4;
    const one = n * MIN + (n - 1) * gap <= inner;
    if (h.classList.contains('md-one-row') !== one) h.classList.toggle('md-one-row', one);
    if (h.style.getPropertyValue('--md-n') !== String(n)) h.style.setProperty('--md-n', n);
  };
  const schedule = () => {
    if (!raf) raf = requestAnimationFrame(run);
  };
  new ResizeObserver(schedule).observe(h);
  new MutationObserver(schedule).observe(h, {
    subtree: true,
    attributes: true,
    attributeFilter: ['hidden', 'href', 'class', 'style'],
  });
  document.fonts?.ready.then(schedule);
  schedule();
}
'''

EDIT_HTML_BTN = (
    '\n        <a tabindex="0" id="cm-search" data-label="Search" title="Search and replace">'
    '<i class="i-search"></i></a>'
    '\n        <div class="md-break md-break-3"></div>'
)


def apply(root, P, log, warn):
    print('== patch2: search bar + Gboard fixes (incl. clean Gboard Copy/Cut)')
    P.put('src/edit/gboard-fix.js', GBOARD_JS)
    P.put('src/edit/gboard-fix.css', GBOARD_CSS)
    P.put('src/edit/search-bar.js', SEARCH_JS)
    P.put('src/edit/search-bar.css', SEARCH_CSS)
    P.put('src/edit/toolbar-fit.js', TOOLBAR_JS)
    P.put('tools/wp-patch-cm-dom.js', CM_DOM_JS)
    P.edit('tools/wp-patch-codemirror.js', 'module.exports = patchCodeMirror;',
           "module.exports = [...patchCodeMirror, ...require('./wp-patch-cm-dom')];",
           marker='wp-patch-cm-dom')
    P.edit('src/cm/index.css', CM_DOM_CSS_ANCHOR, CM_DOM_CSS, marker='cm-x')
    # color swatch click finds its line wrapper via closest('div'); the wrapper is <cm-x> now
    P.edit('src/js/color/color-view.js', "swatch.closest('div')", "swatch.closest('cm-x, div')",
           marker="closest('cm-x, div')")

    P.edit('src/edit.html',
           r'(id="cm-paste"[^>]*>\s*<i class="i-paste"></i>\s*</a>)',
           r'\1' + EDIT_HTML_BTN, marker='id="cm-search"', regex=True)

    IDX = 'src/edit/index.js'
    P.add_import(IDX, "import './gboard-fix';\n", "'./gboard-fix'")
    P.add_import(IDX, "import SearchBar from './search-bar';\n", 'SearchBar from',
                 after="import PanelPos from './panel-pos';\n")
    P.add_import(IDX, "import ToolbarFit from './toolbar-fit';\n", 'ToolbarFit from',
                 after="import SearchBar from './search-bar';\n")
    P.edit(IDX, '  PanelPos();\n', '  PanelPos();\n  SearchBar();\n', marker='SearchBar();')
    P.edit(IDX, '  SearchBar();\n', '  SearchBar();\n  ToolbarFit();\n', marker='ToolbarFit();')


if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import patch
    r = Path(sys.argv[1] if len(sys.argv) > 1 else '.').resolve()
    apply(r, patch.Patcher(r), patch.log, patch.warn)
    print(f'\nDone. {len(patch.warnings)} warning(s).')
    for w in patch.warnings:
        print('  -', w)

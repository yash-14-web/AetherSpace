/**
 * Behavioral regression tests for PROD-UI-01:
 *   - templates/components/universal_hover_card.html
 *   - templates/components/people_hover_card.html
 *
 * Run: node tests/js/test_universal_hover_card.js
 */
const fs = require('fs');
const path = require('path');
const assert = require('assert');

const repoRoot = path.resolve(__dirname, '..', '..');
const html = fs.readFileSync(
  path.join(repoRoot, 'templates', 'components', 'universal_hover_card.html'),
  'utf8'
);
assert(!html.includes('.innerHTML'), 'universal_hover_card.html must not contain .innerHTML');
const openTag = '<script>';
const closeTag = '</script>';
const startIdx = html.indexOf(openTag);
assert(startIdx !== -1, 'Opening <script> tag not found in universal_hover_card.html');
const contentStart = startIdx + openTag.length;
const endIdx = html.indexOf(closeTag, contentStart);
assert(endIdx !== -1, 'Closing </script> tag not found in universal_hover_card.html');
const scriptSource = html.slice(contentStart, endIdx);

const phcHtml = fs.readFileSync(
  path.join(repoRoot, 'templates', 'components', 'people_hover_card.html'),
  'utf8'
);
assert(!phcHtml.includes('.innerHTML'), 'people_hover_card.html must not contain .innerHTML');
assert(!phcHtml.includes('x-destroy'), 'people_hover_card.html must not use invalid x-destroy directive');
assert(phcHtml.includes('AbortController'), 'people_hover_card.html must use AbortController');
assert(phcHtml.includes('attachGlobalListeners'), 'people_hover_card.html must attach listeners lazily');

class FakeElement {
  constructor(attrs = {}, text = '') {
    this.attrs = attrs;
    this.textContent = text;
    this.connected = true;
    this.children = new Set();
  }
  getAttribute(k) { return this.attrs[k] || null; }
  closest(sel) {
    if (sel.includes('data-user-hover') && ('data-user-hover' in this.attrs || this.attrs._mention)) {
      return this;
    }
    return null;
  }
  contains(node) { return node === this || this.children.has(node); }
  getBoundingClientRect() { return { top: 100, bottom: 120, left: 100, right: 200, width: 100, height: 20 }; }
}
global.Element = FakeElement;
global.Node = FakeElement;

const listeners = { win: {}, doc: {}, docEl: {} };
const addL = (bag) => (ev, fn, opts) => { (bag[ev] = bag[ev] || []).push({ fn, opts }); };
const remL = (bag) => (ev, fn) => { bag[ev] = (bag[ev] || []).filter((x) => x.fn !== fn); };
global.window = {
  innerWidth: 1280,
  innerHeight: 800,
  location: { pathname: '/tasks/w/core/' },
  addEventListener: addL(listeners.win),
  removeEventListener: remL(listeners.win),
};
global.document = {
  hidden: false,
  contains: (el) => Boolean(el && el.connected),
  addEventListener: addL(listeners.doc),
  removeEventListener: remL(listeners.doc),
  documentElement: {
    addEventListener: addL(listeners.docEl),
    removeEventListener: remL(listeners.docEl),
  },
};

let timerSeq = 1;
const timers = new Map();
global.setTimeout = (fn, ms) => {
  const id = timerSeq++;
  timers.set(id, { fn, ms });
  return id;
};
global.clearTimeout = (id) => { timers.delete(id); };
const flushTimers = () => {
  const batch = Array.from(timers.entries());
  timers.clear();
  for (const [, t] of batch) t.fn();
};

const fetches = [];
global.fetch = (url, opts) => new Promise((resolve, reject) => {
  const entry = { url, signal: opts.signal, resolve, reject, aborted: false };
  opts.signal.addEventListener('abort', () => { entry.aborted = true; });
  fetches.push(entry);
});

const factory = new Function(`${scriptSource}; return universalUserHoverCard;`)();
const makeCard = () => {
  const c = factory();
  c.$refs = { popoverCard: new FakeElement() };
  c.init();
  return c;
};
const tick = () => new Promise((r) => setImmediate(r));

(async () => {
  // 1. Normal hover -> resolve -> stay open on card -> leave card -> close
  {
    fetches.length = 0;
    const c = makeCard();
    const trigA = new FakeElement({ 'data-user-hover': 'true', 'data-user-id': 'user-a' }, 'Alice');
    c.handleMouseOver({ target: trigA });
    flushTimers();
    assert.strictEqual(fetches.length, 1);
    fetches[0].resolve({ ok: true, json: async () => ({ id: 'user-a', full_name: 'Alice' }) });
    await tick(); await tick();
    assert.strictEqual(c.open, true);
    assert.strictEqual(c.loaded, true);
    assert.strictEqual(c.data.id, 'user-a');

    c.handleMouseOut({ target: trigA, relatedTarget: c.$refs.popoverCard });
    assert.strictEqual(c.hideTimeout, null);
    c.cancelHide();
    assert.strictEqual(c.open, true);

    c.hide();
    assert(c.hideTimeout !== null);
    flushTimers();
    assert.strictEqual(c.open, false);
    assert.strictEqual(c.currentTarget, null);
    c.destroy();
    console.log('PASS 1: normal hover, card interaction, leave close');
  }

  // 2. Slow network: mouse leaves while fetch in flight -> aborted, late response NEVER reopens
  {
    fetches.length = 0;
    const c = makeCard();
    const trigA = new FakeElement({ 'data-user-hover': 'true', 'data-user-id': 'user-a' }, 'Alice');
    c.handleMouseOver({ target: trigA });
    flushTimers();
    assert.strictEqual(fetches.length, 1);
    c.handleMouseOut({ target: trigA, relatedTarget: null });
    assert.strictEqual(fetches[0].aborted, true, 'In-flight fetch must be aborted on leave while closed');
    assert.strictEqual(c.open, false);
    fetches[0].resolve({ ok: true, json: async () => ({ id: 'user-a', full_name: 'Alice' }) });
    await tick(); await tick();
    assert.strictEqual(c.open, false, 'Delayed response MUST NOT reopen dismissed card');
    assert.strictEqual(c.loaded, false);
    assert.deepStrictEqual(c.data, {});
    c.destroy();
    console.log('PASS 2: slow network leave aborts and blocks late reopen');
  }

  // 3. Rapid hover A -> B: slow A resolves AFTER fast B -> B stays displayed
  {
    fetches.length = 0;
    const c = makeCard();
    const trigA = new FakeElement({ 'data-user-hover': 'true', 'data-user-id': 'user-a' }, 'Alice');
    const trigB = new FakeElement({ 'data-user-hover': 'true', 'data-user-id': 'user-b' }, 'Bob');
    c.handleMouseOver({ target: trigA });
    flushTimers();
    assert.strictEqual(fetches.length, 1);
    c.handleMouseOver({ target: trigB });
    assert.strictEqual(fetches[0].aborted, true, 'Request A must abort when hovering B');
    flushTimers();
    assert.strictEqual(fetches.length, 2);
    fetches[1].resolve({ ok: true, json: async () => ({ id: 'user-b', full_name: 'Bob' }) });
    await tick(); await tick();
    assert.strictEqual(c.open, true);
    assert.strictEqual(c.data.id, 'user-b');
    fetches[0].resolve({ ok: true, json: async () => ({ id: 'user-a', full_name: 'Alice' }) });
    await tick(); await tick();
    assert.strictEqual(c.data.id, 'user-b', 'Stale A MUST NOT overwrite B');
    assert.strictEqual(c.open, true);
    c.destroy();
    console.log('PASS 3: rapid hover A->B prevents stale profile overwrite');
  }

  // 4. Unregistered mention (404) & leave-before-404
  {
    fetches.length = 0;
    const c = makeCard();
    const trigU = new FakeElement({ 'data-user-hover': 'true', _mention: true }, '@yash');
    c.handleMouseOver({ target: trigU });
    flushTimers();
    fetches[0].resolve({ ok: false, status: 404 });
    await tick(); await tick();
    assert.strictEqual(c.open, true);
    assert.strictEqual(c.notFound, true);
    assert.strictEqual(c.notFoundName, 'yash');

    c.hideImmediate();
    c.handleMouseOver({ target: trigU });
    flushTimers();
    c.handleMouseOut({ target: trigU, relatedTarget: null });
    assert.strictEqual(fetches[1].aborted, true);
    fetches[1].resolve({ ok: false, status: 404 });
    await tick(); await tick();
    assert.strictEqual(c.open, false);
    assert.strictEqual(c.notFound, false);
    c.destroy();
    console.log('PASS 4: unregistered mention 404 and leave-before-404');
  }

  // 5. AbortError never sets notFound or reopens
  {
    fetches.length = 0;
    const c = makeCard();
    const trigA = new FakeElement({ 'data-user-hover': 'true', 'data-user-id': 'user-a' }, 'Alice');
    c.handleMouseOver({ target: trigA });
    flushTimers();
    const err = new Error('aborted');
    err.name = 'AbortError';
    fetches[0].reject(err);
    await tick(); await tick();
    assert.strictEqual(c.open, false);
    assert.strictEqual(c.notFound, false);
    c.destroy();
    console.log('PASS 5: AbortError ignored cleanly');
  }

  // 6. Capture-phase inner scroll, card self-scroll, visibilitychange, outside click, detached trigger
  {
    fetches.length = 0;
    const c = makeCard();
    const trigA = new FakeElement({ 'data-user-hover': 'true', 'data-user-id': 'user-a' }, 'Alice');
    const openIt = async () => {
      c.handleMouseOver({ target: trigA });
      flushTimers();
      fetches[fetches.length - 1].resolve({ ok: true, json: async () => ({ id: 'user-a' }) });
      await tick(); await tick();
      assert.strictEqual(c.open, true);
    };

    await openIt();
    c._onScroll({ target: c.$refs.popoverCard });
    assert.strictEqual(c.open, true, 'Scrolling inside card itself should keep it open');

    c._onScroll({ target: new FakeElement() });
    assert.strictEqual(c.open, false, 'Inner container scroll must close card');

    await openIt();
    global.document.hidden = true;
    c._onVisibilityChange();
    assert.strictEqual(c.open, false, 'visibilitychange hidden must close card');
    global.document.hidden = false;

    await openIt();
    c._onCaptureClick({ target: new FakeElement() });
    assert.strictEqual(c.open, false, 'Outside click must close card');

    c.handleMouseOver({ target: trigA });
    flushTimers();
    trigA.connected = false;
    fetches[fetches.length - 1].resolve({ ok: true, json: async () => ({ id: 'user-a' }) });
    await tick(); await tick();
    assert.strictEqual(c.open, false, 'Detached trigger must not reopen card');

    c.destroy();
    console.log('PASS 6: capture scroll, visibilitychange, outside click, detached trigger');
  }

  console.log('ALL_HOVER_CARD_JS_TESTS_PASSED');
})().catch((e) => {
  console.error(e);
  process.exit(1);
});

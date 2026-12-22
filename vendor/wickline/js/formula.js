// Formula symbols (issue #69): a chart of GC=F/SI=F, (AAPL+MSFT)/2 or BTCUSDT*2-ETHUSDT.
// A formula is stored like any other symbol, as "FORMULA:<expression>", so watchlists, layouts, the
// address bar, drawings and alerts keep it. Its symbols ("legs") are written in full there, except
// Yahoo's (a bare ticker is Yahoo's, as everywhere in the app): FORMULA:BINANCE:BTCUSDT*2-BINANCE:ETHUSDT.
//
// The parser takes + - * /, brackets, unary minus, numbers and symbols, and builds a small tree that
// evaluate() walks (no eval, no new Function). A ticker with characters an expression uses ("BTC-USD")
// is written in quotes: "BTC-USD"/"ETH-USD".
//
// Pure functions (no DOM, no network): test/formula.test.mjs runs them in Node.

import { t } from './i18n.js';

export const FORMULA_SOURCE = 'FORMULA';
export const MAX_LEGS = 10;
export const MAX_LENGTH = 300;
const MAX_DEPTH = 40;
const DAY = 86400;

// Characters a ticker may have without quotes: BRK.B, ^GSPC, GC=F, EURUSD=X, BINANCE:BTCUSDT, CRYPTOCAP:BTC.D.
const SYM_CHAR = /[A-Za-z0-9.=^_:!&#$]/;
const BARE = /^[A-Za-z0-9.=^_:!&#$]+$/;
const NUMBER = /^(\d+(\.\d*)?|\.\d+)$/;

export class FormulaError extends Error {
  constructor(code, vars = {}) {
    super(t(`formula.err.${code}`, vars));
    this.code = code;
  }
}

export const isFormula = (full) => typeof full === 'string' && full.slice(0, 8).toUpperCase() === 'FORMULA:';

/** Text → tokens: { k: 'num', v } | { k: 'sym', v } | { k: 'op', v: '+-* /()' }. */
export function tokenize(text) {
  const s = String(text ?? '');
  if (s.length > MAX_LENGTH) throw new FormulaError('tooLong', { n: MAX_LENGTH });
  const out = [];
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    if (/\s/.test(c)) { i++; continue; }
    if ('+-*/()'.includes(c)) { out.push({ k: 'op', v: c }); i++; continue; }
    if (c === '"' || c === "'") {
      const end = s.indexOf(c, i + 1);
      if (end < 0) throw new FormulaError('quote');
      const v = s.slice(i + 1, end).trim();
      if (!v) throw new FormulaError('emptyQuote');
      out.push({ k: 'sym', v: v.toUpperCase() });
      i = end + 1;
      continue;
    }
    if (SYM_CHAR.test(c)) {
      let j = i;
      while (j < s.length && SYM_CHAR.test(s[j])) j++;
      const word = s.slice(i, j);
      if (NUMBER.test(word)) out.push({ k: 'num', v: Number(word) });
      else out.push({ k: 'sym', v: word.toUpperCase() });
      i = j;
      continue;
    }
    throw new FormulaError('badChar', { char: c });
  }
  return out;
}

/**
 * Text → { ast, symbols }. Nodes: { k: 'num', v }, { k: 'sym', v, i } (i: index into symbols),
 * { k: 'neg', a }, { k: 'bin', op, a, b }. Throws FormulaError with a message for people.
 */
export function parseFormula(text) {
  const tokens = tokenize(text);
  if (!tokens.length) throw new FormulaError('empty');
  const symbols = [];
  let pos = 0, depth = 0;
  const peek = () => tokens[pos];
  const isOp = (tok, ops) => tok?.k === 'op' && ops.includes(tok.v);
  const describe = (tok) => (tok ? String(tok.v) : '');

  const primary = () => {
    const tok = tokens[pos];
    if (!tok) throw new FormulaError('end');
    if (tok.k === 'num') { pos++; return { k: 'num', v: tok.v }; }
    if (tok.k === 'sym') {
      pos++;
      if (tok.v.slice(0, 8) === 'FORMULA:') throw new FormulaError('nested');
      let i = symbols.indexOf(tok.v);
      if (i < 0) { i = symbols.length; symbols.push(tok.v); }
      return { k: 'sym', v: tok.v, i };
    }
    if (tok.v === '(') {
      pos++;
      if (++depth > MAX_DEPTH) throw new FormulaError('deep');
      const e = expr();
      if (!isOp(peek(), ')')) throw new FormulaError(peek() ? 'unexpected' : 'close', { token: describe(peek()) });
      pos++;
      depth--;
      return e;
    }
    throw new FormulaError('unexpected', { token: tok.v });
  };
  const unary = () => {
    if (isOp(peek(), '-+')) {
      const op = tokens[pos++].v;
      if (++depth > MAX_DEPTH) throw new FormulaError('deep');
      const a = unary();
      depth--;
      return op === '-' ? { k: 'neg', a } : a;
    }
    return primary();
  };
  const term = () => {
    let a = unary();
    while (isOp(peek(), '*/')) { const op = tokens[pos++].v; a = { k: 'bin', op, a, b: unary() }; }
    return a;
  };
  const expr = () => {
    let a = term();
    while (isOp(peek(), '+-')) { const op = tokens[pos++].v; a = { k: 'bin', op, a, b: term() }; }
    return a;
  };

  const ast = expr();
  if (pos < tokens.length) {
    const tok = tokens[pos];
    throw new FormulaError(tok.k === 'op' && tok.v === ')' ? 'open' : 'unexpected', { token: describe(tok) });
  }
  if (!symbols.length) throw new FormulaError('noSymbol');
  if (symbols.length > MAX_LEGS) throw new FormulaError('tooMany', { n: MAX_LEGS });
  return { ast, symbols };
}

/** The tree's value, with vals[i] for symbol i. Division by zero gives a non-finite number. */
export function evaluate(node, vals) {
  switch (node.k) {
    case 'num': return node.v;
    case 'sym': return vals[node.i];
    case 'neg': return -evaluate(node.a, vals);
    default: {
      const a = evaluate(node.a, vals), b = evaluate(node.b, vals);
      if (node.op === '+') return a + b;
      if (node.op === '-') return a - b;
      if (node.op === '*') return a * b;
      return b === 0 ? NaN : a / b;
    }
  }
}

const PREC = { '+': 1, '-': 1, '*': 2, '/': 2 };
const precOf = (n) => (n.k === 'bin' ? PREC[n.op] : n.k === 'neg' ? 3 : 4);

/**
 * The tree as text. name(symbol) writes a symbol; spaced: spaces around binary + and -.
 * Brackets only where they are needed (and kept on the right of an operator of the same rank).
 */
export function formatFormula(node, name = (s) => s, spaced = false) {
  const go = (n) => {
    if (n.k === 'num') return String(n.v);
    if (n.k === 'sym') return name(n.v);
    if (n.k === 'neg') return `-${precOf(n.a) < 3 ? `(${go(n.a)})` : go(n.a)}`;
    const p = PREC[n.op];
    const left = precOf(n.a) < p ? `(${go(n.a)})` : go(n.a);
    const right = precOf(n.b) <= p ? `(${go(n.b)})` : go(n.b);
    return spaced && p === 1 ? `${left} ${n.op} ${right}` : `${left}${n.op}${right}`;
  };
  return go(node);
}

/** A symbol as it can be typed back: in quotes when it has characters an expression uses. */
export const quoteSymbol = (s) => (BARE.test(s) && !NUMBER.test(s) ? s : s.includes('"') ? `'${s}'` : `"${s}"`);

/** A stored leg → its full symbol (a bare ticker is Yahoo's). */
export const legFull = (s) => (s.includes(':') ? s : `YAHOO:${s}`);
/** A full symbol → how a stored formula writes it (Yahoo's without the prefix). */
const storedLeg = (full) => full.replace(/^YAHOO:/i, '');

const cache = new Map();
/**
 * A stored formula symbol → { ast, symbols, legs } (legs: the full symbols, in the order of
 * symbols), cached. Throws FormulaError when it isn't one.
 */
export function formulaOf(full) {
  if (!isFormula(full)) throw new FormulaError('empty');
  let f = cache.get(full);
  if (!f) {
    const { ast, symbols } = parseFormula(full.slice(8));
    f = { ast, symbols, legs: symbols.map(legFull) };
    if (cache.size > 300) cache.clear();
    cache.set(full, f);
  }
  return f;
}

/** The full symbols of a formula, or [] when it can't be read. */
export function formulaLegs(full) {
  try { return formulaOf(full).legs; } catch { return []; }
}

/** A formula as people read it: GC=F/SI=F, (AAPL + MSFT)/2. legName(full) names a leg. */
export function formulaLabel(full, legName = storedLeg) {
  try {
    const f = formulaOf(full);
    return formatFormula(f.ast, (s) => legName(legFull(s)), true);
  } catch { return full.slice(8); }
}

/**
 * A formula as text to edit in the search box (it reads back to the same formula). Every symbol keeps
 * its source (YAHOO:TSLA), so charting the edit needs no lookups.
 */
export function formulaEditText(full) {
  try { return formatFormula(formulaOf(full).ast, (s) => quoteSymbol(legFull(s)), true); } catch { return full.slice(8); }
}

/** The stored symbol for a parsed formula whose symbols are resolved to full symbols. */
export function formulaSymbol(ast, resolved) {
  const rename = (n) => {
    if (n.k === 'sym') return { ...n, v: storedLeg(resolved[n.i]).toUpperCase() };
    if (n.k === 'neg') return { k: 'neg', a: rename(n.a) };
    if (n.k === 'bin') return { ...n, a: rename(n.a), b: rename(n.b) };
    return n;
  };
  return `FORMULA:${formatFormula(rename(ast), quoteSymbol)}`;
}

/**
 * What the search box makes of its text: null (a plain search), { ast, symbols, ambiguous }
 * (a formula; ambiguous: a ticker with a dash such as BTC-USD or BRK-B, which is more likely a
 * symbol, so the formula is offered after the search results) or { error } (formula-like text
 * that doesn't read).
 */
export function detectFormula(text) {
  const s = String(text ?? '').trim();
  if (!s || isFormula(s)) return null;
  const strong = /[+*/()"']|\s-|-\s|^-/.test(s);
  if (!/[-+*/()]/.test(s)) return null;
  let f;
  try { f = parseFormula(s); } catch (e) {
    return strong || /\d\s*-|-\s*\d/.test(s) ? { error: e.message } : null;
  }
  const hasNumber = /(^|[-+*/(\s])(\d+(\.\d*)?|\.\d+)(?=$|[-+*/)\s])/.test(s);
  return { ...f, ambiguous: !strong && !hasNumber };
}

/**
 * The symbol under the caret in a formula's text: { start, end, symbol } (start/end: its span in the
 * text, quotes included), or null on an operator, a number or empty space. A caret right before or
 * after a symbol counts as on it. Never throws, so it works on half-typed text.
 */
export function symbolAt(text, caret) {
  const s = String(text ?? '');
  let i = 0;
  while (i < s.length) {
    const c = s[i];
    if (c === '"' || c === "'") {
      const close = s.indexOf(c, i + 1);
      const stop = close < 0 ? s.length : close + 1;
      if (caret >= i && caret <= stop) {
        const v = s.slice(i + 1, close < 0 ? s.length : close).trim();
        return v ? { start: i, end: stop, symbol: v.toUpperCase() } : null;
      }
      i = stop;
      continue;
    }
    if (SYM_CHAR.test(c)) {
      let j = i;
      while (j < s.length && SYM_CHAR.test(s[j])) j++;
      const word = s.slice(i, j);
      if (caret >= i && caret <= j && !NUMBER.test(word)) return { start: i, end: j, symbol: word.toUpperCase() };
      i = j;
      continue;
    }
    i++;
  }
  return null;
}

/**
 * Resolves each symbol of a typed formula the way the search box would (search(query) → merged
 * results; pick(rows, token) → full symbol or null), falling back to the plain-text rule (a crypto
 * pair on Binance, anything else on Yahoo). A symbol with a source ("BINANCE:BTCUSDT") stays as typed.
 * → the stored formula symbol.
 */
export async function resolveFormula(parsed, search, pick) {
  const resolved = await Promise.all(parsed.symbols.map(async (s) => {
    if (s.includes(':')) return s;
    try {
      const full = pick(await search(s), s);
      if (full && !isFormula(full)) return full;
    } catch { /* fall back */ }
    return guessSymbol(s);
  }));
  return formulaSymbol(parsed.ast, resolved);
}

/** A typed ticker with no search result: a crypto pair on Binance, anything else on Yahoo. */
export function guessSymbol(text) {
  const s = String(text).toUpperCase().replace(/\s+/g, '');
  if (s.includes(':')) return s;
  return /^[A-Z0-9]{2,12}(USDT|USDC|FDUSD|BTC|ETH|BNB)$/.test(s) ? `BINANCE:${s}` : `YAHOO:${s}`;
}

// ---------------------------------------------------------------------------
// Bars: lining the legs up and computing the formula's candles
// ---------------------------------------------------------------------------

/**
 * Where a leg's bar sits on the common time line. Intraday: its UTC start (legs from different
 * exchanges show their bars in different time zones). Daily and longer: its date, as each market
 * dates its own sessions.
 */
export function barKey(bar, tz, daily) {
  if (daily) return bar.time;
  return Number.isFinite(bar.utcTime) ? bar.utcTime : bar.time - (tz || 0);
}

/** Number of decimals to show for a formula's value. */
export function decimalsFor(v) {
  const a = Math.abs(v);
  if (!Number.isFinite(a)) return 2;
  if (a >= 1000) return 2;
  if (a >= 10) return 3;
  if (a >= 1) return 4;
  if (a >= 0.01) return 5;
  return 8;
}

/**
 * The lowest and highest value of the tree when symbol i can be anything from lo[i] to hi[i]
 * (interval arithmetic). → [min, max], or null when a divisor's range holds zero.
 */
export function evaluateRange(node, lo, hi) {
  switch (node.k) {
    case 'num': return [node.v, node.v];
    case 'sym': return [lo[node.i], hi[node.i]];
    case 'neg': {
      const a = evaluateRange(node.a, lo, hi);
      return a && [-a[1], -a[0]];
    }
    default: {
      const a = evaluateRange(node.a, lo, hi), b = evaluateRange(node.b, lo, hi);
      if (!a || !b) return null;
      if (node.op === '+') return [a[0] + b[0], a[1] + b[1]];
      if (node.op === '-') return [a[0] - b[1], a[1] - b[0]];
      if (node.op === '/' && b[0] <= 0 && b[1] >= 0) return null;
      const f = node.op === '/' ? (x, y) => x / y : (x, y) => x * y;
      const p = [f(a[0], b[0]), f(a[0], b[1]), f(a[1], b[0]), f(a[1], b[1])];
      return [Math.min(...p), Math.max(...p)];
    }
  }
}

/**
 * One formula candle from one bar of each leg (in symbol order), or null when the formula has no
 * value there (a division by zero). Open and close come from the legs' opens and closes. High and low
 * are the highest and lowest the formula reaches over every combination of the legs' prices inside
 * their bars (GC=F/SI=F: high = gold's high / silver's low), so the candle always holds its open and
 * close. When a divisor's range holds zero, the formula on the legs' opens, highs, lows and closes
 * decides instead. No volume.
 */
export function formulaBar(ast, legBars, time, utcTime) {
  const at = (field) => evaluate(ast, legBars.map((b) => b[field]));
  const open = at('open'), close = at('close');
  if (!Number.isFinite(open) || !Number.isFinite(close)) return null;
  const lo = legBars.map((b) => Math.min(b.open, b.high, b.low, b.close));
  const hi = legBars.map((b) => Math.max(b.open, b.high, b.low, b.close));
  let range = evaluateRange(ast, lo, hi);
  if (!range || !range.every(Number.isFinite)) {
    range = [at('high'), at('low')].filter(Number.isFinite);
    if (!range.length) range = [open];
  }
  const bar = {
    time, open, close, volume: 0,
    high: Math.max(open, close, ...range),
    low: Math.min(open, close, ...range),
  };
  if (Number.isFinite(utcTime)) bar.utcTime = utcTime;
  return bar;
}

/**
 * The formula's candles: legs = [{ bars, tz }] in symbol order. Only the times every leg has a bar
 * at count (an inner join). Each candle takes the first leg's time, so the chart shows the first
 * leg's time zone. Bars with no value (a division by zero) are left out.
 */
export function joinBars(ast, legs, daily) {
  if (!legs.length) return [];
  const maps = legs.slice(1).map((l) => keyMap(l, daily));
  const out = [];
  for (const b of legs[0].bars) {
    const key = barKey(b, legs[0].tz, daily);
    const row = [b];
    let ok = true;
    for (const m of maps) {
      const o = m.get(key);
      if (!o) { ok = false; break; }
      row.push(o);
    }
    if (!ok) continue;
    const bar = formulaBar(ast, row, b.time, daily ? b.utcTime : key);
    if (bar) out.push(bar);
  }
  return out;
}

/** A leg's bars by key. */
export function keyMap(leg, daily) {
  const m = new Map();
  for (const b of leg.bars) m.set(barKey(b, leg.tz, daily), b);
  return m;
}

/**
 * New or updated bars (oldest first) into a leg's bars (oldest first): a bar with the same time is
 * replaced, a newer one added, a missing one put in its place. → the earliest time touched, or null.
 */
export function upsertBars(bars, updates) {
  let first = null;
  for (const nb of updates || []) {
    if (!nb || !Number.isFinite(nb.time)) continue;
    let i = bars.length - 1;
    while (i >= 0 && bars[i].time > nb.time) i--;
    if (i >= 0 && bars[i].time === nb.time) bars[i] = { ...nb };
    else bars.splice(i + 1, 0, { ...nb });
    first = first == null ? nb.time : Math.min(first, nb.time);
  }
  return first;
}

/** Start of the bar a trade at chart time t belongs to, given the last bar's start (as the chart does it). */
export function bucketFor(tf, t, lastTime, own = null) {
  const o = own?.(t, lastTime);
  if (o != null) return o;
  if (tf.id === '1D') return Math.floor(t / DAY) * DAY;
  if (tf.id === '1M') {
    const d = new Date(t * 1000), l = new Date(lastTime * 1000);
    if (d.getUTCFullYear() === l.getUTCFullYear() && d.getUTCMonth() === l.getUTCMonth()) return lastTime;
    return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1) / 1000;
  }
  return lastTime + Math.floor((t - lastTime) / tf.sec) * tf.sec;
}

/**
 * A live trade into a leg's bars, like the chart's own applyTick: it moves the last bar or starts
 * the next one. → the bar it changed, or null (a stale trade).
 */
export function applyTick(bars, { time, utcTime, price }, tf, tz = 0, own = null) {
  const n = bars.length;
  if (!n || !Number.isFinite(price) || !Number.isFinite(time)) return null;
  const last = bars[n - 1];
  if (time < last.time && last.time - time >= tf.sec) return null;
  const bucket = time < last.time ? last.time : bucketFor(tf, time, last.time, own);
  if (bucket === last.time) {
    bars[n - 1] = { ...last, close: price, high: Math.max(last.high, price), low: Math.min(last.low, price) };
    return bars[n - 1];
  }
  if (bucket < last.time) return null;
  const instant = Number.isFinite(utcTime) ? utcTime : time - tz;
  const bar = { time: bucket, utcTime: instant + bucket - time, open: price, high: price, low: price, close: price, volume: 0 };
  bars.push(bar);
  return bar;
}

/**
 * A formula's quote from its legs' quotes ({ price, change } in symbol order, change in % since the
 * previous close or 24 h): its value now, its value on the legs' earlier prices (prevClose) and its
 * % change from that. The % is taken against |prevClose|, so a spread below zero can't give the
 * change back from the %: the watchlist's Change column reads prevClose. Null until every leg has a price.
 */
export function formulaQuote(ast, quotes) {
  if (!quotes.length || !quotes.every((q) => q && Number.isFinite(q.price))) return null;
  const price = evaluate(ast, quotes.map((q) => q.price));
  if (!Number.isFinite(price)) return null;
  let change = null, prevClose = null;
  if (quotes.every((q) => Number.isFinite(q.change) && q.change > -100)) {
    const prev = evaluate(ast, quotes.map((q) => q.price / (1 + q.change / 100)));
    if (Number.isFinite(prev) && prev !== 0) { change = ((price - prev) / Math.abs(prev)) * 100; prevClose = prev; }
  }
  return { price, change, prevClose, precision: decimalsFor(price) };
}

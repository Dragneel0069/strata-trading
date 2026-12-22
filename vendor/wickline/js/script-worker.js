// Runs user indicator scripts in a Web Worker: no access to the page, its storage or the DOM,
// and the app can stop it if it runs too long. See README → "Writing your own indicators".

import { TA } from './indicators.js';
import { runBacktest } from './backtest.js';
import { LIMITS, normalizeColorInput, normalizeTimeInput, validInputKey, markerSize, safeColor } from './script-sanitize.js';
import { usesUtcTime } from './script-time.js';
import { createDrawingApi } from './script-drawings-data.js';
import { NOTICE_LIMITS } from './script-notices.js';
import { cleanVersion, tooOld } from './script-version.js';

// Scripts can be shared publicly, so take away everything that reaches the network, the app's
// storage or the page before any script runs. (`(() => {}).constructor('return this')()` gets around
// the BLOCKED names below, so they have to be gone from the worker itself.) The worker's own way to
// talk to the page is kept here first, out of the scripts' reach. Each script also runs in a worker
// of its own (scripts.js), so anything a script changes in here can only affect that script.
// The desktop app also serves this file with a Content-Security-Policy that blocks all network access.
const post = self.postMessage.bind(self);
const listen = typeof self.addEventListener === 'function' ? self.addEventListener.bind(self) : null;
const NETWORK = ['fetch', 'XMLHttpRequest', 'WebSocket', 'WebSocketStream', 'EventSource', 'WebTransport', 'importScripts',
  'indexedDB', 'caches', 'BroadcastChannel', 'Worker', 'SharedWorker', 'navigator', 'Request', 'cookieStore'];
// Messages and events: a script can't post results of its own, listen in, or stop the worker.
const MESSAGING = ['postMessage', 'addEventListener', 'removeEventListener', 'dispatchEvent', 'onmessage', 'onmessageerror',
  'close', 'Notification'];
const REMOVE = [...NETWORK, ...MESSAGING];
for (let o = self; o && o !== Object.prototype; o = Object.getPrototypeOf(o)) {
  for (const name of REMOVE) {
    try {
      if (Object.prototype.hasOwnProperty.call(o, name)) delete o[name];
    } catch { /* ignore */ }
  }
}
for (const name of REMOVE) {
  if (!listen && name === 'onmessage') continue; // the Node tests' stand-in worker is driven through self.onmessage
  try { Object.defineProperty(self, name, { value: undefined, writable: false, configurable: false }); } catch { /* ignore */ }
}

// The `ta` library is shared by every run in this worker, so scripts get it frozen: a script can't
// swap `ta.ema` for its own version in later runs.
for (const v of [...Object.values(TA), ...Object.values(TA.bars)]) Object.freeze(v);
Object.freeze(TA.bars);
Object.freeze(TA);

// User code runs inside its own block, so it may declare names like `max` or `n` itself.
const PREFIX = '"use strict";{\n';
const SUFFIX = '\n}';
// Names a script can't reach directly (shadowed with undefined). Not a hard security boundary,
// but it keeps scripts focused on chart math.
const BLOCKED = ['self', 'globalThis', 'postMessage', 'importScripts', 'fetch', 'XMLHttpRequest', 'WebSocket',
  'EventSource', 'indexedDB', 'caches', 'navigator', 'location', 'Worker'];

let lineOffset = null;

function compile(names, code) {
  return new Function(...names, PREFIX + code + SUFFIX); // eslint-disable-line no-new-func
}

/** Line of the user's code that an error stack points at, or null. */
function errorLine(err, names) {
  const stack = String(err?.stack || '');
  const m = /<anonymous>:(\d+):(\d+)/.exec(stack);
  if (!m) return null;
  if (lineOffset === null) {
    try { compile(names, 'throw new Error("x")')(); } catch (e) {
      const k = /<anonymous>:(\d+):\d+/.exec(String(e.stack));
      lineOffset = k ? Number(k[1]) - 1 : 2;
    }
  }
  const line = Number(m[1]) - lineOffset;
  return line >= 1 ? line : null;
}

const SHAPES = { up: 'arrowUp', down: 'arrowDown', arrowUp: 'arrowUp', arrowDown: 'arrowDown', circle: 'circle', square: 'square' };
const POSITIONS = { above: 'aboveBar', below: 'belowBar', inside: 'inBar', aboveBar: 'aboveBar', belowBar: 'belowBar', inBar: 'inBar' };
const STYLES = ['line', 'histogram', 'dots', 'step'];

function run({ code, data, inputs = {}, ctx = {} }) {
  const n = data.time.length;
  const col = (k) => Array.from(data[k]);
  const time = col('time'), open = col('open'), high = col('high'), low = col('low'), close = col('close'), volume = col('volume');
  // Keep chart coordinates and legacy scripts unchanged. UTC is a separate, read-only series.
  const offset = Number.isFinite(ctx.tzOffset) ? ctx.tzOffset : 0;
  const time_utc = usesUtcTime(code)
    ? Object.freeze(time.map((t, i) => Number.isFinite(data.utcTime?.[i]) ? data.utcTime[i] : t - offset))
    : undefined;
  const bars = time.map((t, i) => ({ time: t, open: open[i], high: high[i], low: low[i], close: close[i], volume: volume[i] }));
  const hl2 = bars.map((b) => (b.high + b.low) / 2);
  const hlc3 = bars.map((b) => (b.high + b.low + b.close) / 3);
  const ohlc4 = bars.map((b) => (b.open + b.high + b.low + b.close) / 4);
  const logs = [];

  const out = {
    meta: { name: 'Untitled script', short: '', overlay: false, precision: null },
    inputs: [], plots: [], hlines: [], fills: [], markers: [], consts: {}, drawings: [], notices: [],
  };

  const toSeries = (v, what) => {
    let arr;
    if (typeof v === 'number' || typeof v === 'boolean') arr = new Array(n).fill(Number(v));
    else if (typeof v === 'function') arr = Array.from({ length: n }, (_, i) => v(i));
    else if (v && typeof v.length === 'number') arr = Array.from(v, (x) => (x == null ? NaN : Number(x)));
    else throw new Error(`${what}: expected an array of ${n} values, a number or a function (i) => value`);
    if (arr.length !== n) throw new Error(`${what}: got ${arr.length} values but the chart has ${n} bars`);
    return arr;
  };

  const elementwise = (f) => (a, b) => {
    const A = Array.isArray(a), B = Array.isArray(b);
    if (!A && !B) return f(a, b);
    return Array.from({ length: n }, (_, i) => f(A ? a[i] : a, B ? b[i] : b));
  };

  // Bar-based helpers get this chart's bars bound in.
  const ta = { ...TA };
  delete ta.bars;
  for (const [k, fn] of Object.entries(TA.bars)) ta[k] = (...args) => fn(bars, ...args);
  Object.freeze(ta);

  // A script can name the Wickline version it needs; an older app says so instead of failing on
  // an API it doesn't have. An unknown app version (the community check, a static copy) never blocks.
  const versionError = (version) => Object.assign(
    new Error(`This script needs Wickline ${version} or newer (this is ${ctx.appVersion}). Update Wickline to run it.`), { requires: version });
  const requires = (opts) => {
    if (opts.requires === undefined) return;
    const version = cleanVersion(opts.requires);
    if (!version) throw new Error(`requires: use a Wickline version such as '0.1.24', got ${JSON.stringify(opts.requires)}`);
    out.meta.requires = version;
    if (tooOld(ctx.appVersion, version)) throw versionError(version);
  };

  // --- strategy (backtesting) ------------------------------------------------
  const strat = { declared: false, props: {}, entries: [], closes: [], exits: [], onBar: null };
  const toWhen = (when, what) => {
    if (when === undefined || when === true) return true;
    if (when === false || when == null) return false;
    if (typeof when === 'function') return when;
    return toSeries(when, what);
  };
  const needStrategy = (fn) => {
    if (!strat.declared) throw new Error(`strategy.${fn}(): call strategy('Name', { … }) at the top of the script first`);
  };
  const DIRS = { long: 'long', short: 'short', buy: 'long', sell: 'short' };
  const strategy = (name, opts = {}) => {
    requires(opts);
    strat.declared = true;
    out.meta.name = String(name || 'Untitled strategy').slice(0, 60);
    out.meta.short = String(opts.shortName || '').slice(0, 30);
    out.meta.overlay = opts.overlay !== false;
    out.meta.strategy = true;
    if (opts.precision != null) out.meta.precision = Math.max(0, Math.min(10, Math.round(opts.precision)));
    const size = opts.size;
    let sizeType, sizeValue;
    if (typeof size === 'number') { sizeType = 'percent'; sizeValue = size; }
    else if (size?.percent != null) { sizeType = 'percent'; sizeValue = size.percent; }
    else if (size?.cash != null) { sizeType = 'cash'; sizeValue = size.cash; }
    else if (size?.qty != null) { sizeType = 'fixed'; sizeValue = size.qty; }
    strat.props = {
      initialCapital: opts.capital, sizeType, sizeValue, commission: opts.commission, slippage: opts.slippage,
      pyramiding: opts.pyramiding, fillOn: opts.fillOn === 'close' ? 'close' : opts.fillOn === 'open' ? 'open' : undefined,
    };
  };
  strategy.entry = (id, direction, when = true, opts = {}) => {
    needStrategy('entry');
    const dir = DIRS[String(direction).toLowerCase()];
    if (!dir) throw new Error(`strategy.entry(): direction must be 'long' or 'short', got ${JSON.stringify(direction)}`);
    strat.entries.push({ id: String(id), dir, when: toWhen(when, 'strategy.entry()'), qty: opts.qty, comment: opts.comment });
  };
  strategy.close = (id = null, when = true) => {
    needStrategy('close');
    strat.closes.push({ id: id == null ? null : String(id), when: toWhen(when, 'strategy.close()') });
  };
  strategy.closeAll = (when = true) => strategy.close(null, when);
  strategy.exit = (opts = {}) => {
    needStrategy('exit');
    const price = (v, what) => (v == null ? null : typeof v === 'number' ? v : toSeries(v, what));
    strat.exits.push({
      from: opts.from == null ? null : String(opts.from),
      stopLoss: Number(opts.stopLoss) || 0, takeProfit: Number(opts.takeProfit) || 0, trailing: Number(opts.trailing) || 0,
      stopPrice: price(opts.stopPrice, 'strategy.exit({ stopPrice })'), limitPrice: price(opts.limitPrice, 'strategy.exit({ limitPrice })'),
    });
  };
  strategy.onBar = (fn) => {
    needStrategy('onBar');
    if (typeof fn !== 'function') throw new Error('strategy.onBar(): pass a function (i, s) => { … }');
    strat.onBar = fn;
  };

  const api = {
    strategy,
    draw: createDrawingApi(n, out.drawings, safeColor, !!ctx.noPlots),
    notify(key, text) {
      if (ctx.noPlots) return;
      if (out.notices.length >= NOTICE_LIMITS.perRun) return; // extra notices are dropped; the script keeps running
      if (typeof key === 'string' && key.length && typeof text === 'string') {
        out.notices.push({ key: key.slice(0, NOTICE_LIMITS.key), text: text.slice(0, NOTICE_LIMITS.text) });
      }
    },
    // data
    open, high, low, close, volume, time, time_utc, hl2, hlc3, ohlc4, n,
    bar_index: Array.from({ length: n }, (_, i) => i),
    timeframe: Object.freeze({ seconds: ctx.tfSec || 0, intraday: (ctx.tfSec || 0) < 86400 }),
    symbol: ctx.symbol || '',
    // declarations
    indicator(name, opts = {}) {
      requires(opts);
      out.meta.name = String(name || 'Untitled script').slice(0, 60);
      out.meta.short = String(opts.shortName || '').slice(0, 30);
      out.meta.overlay = !!opts.overlay;
      if (opts.inputsInLegend === false) out.meta.inputsInLegend = false;
      if (opts.precision != null) out.meta.precision = Math.max(0, Math.min(10, Math.round(opts.precision)));
    },
    input(title, def, opts = {}) {
      if (out.inputs.length >= LIMITS.inputs) throw new Error(`input(): a script can have at most ${LIMITS.inputs} inputs`);
      if (opts.key !== undefined && !validInputKey(opts.key)) throw new Error(`input("${title}"): key must be an ASCII identifier of at most 48 characters`);
      const key = opts.key ?? `in${out.inputs.length}`;
      if (out.inputs.some((p) => p.key === key)) throw new Error(`input("${title}"): duplicate key "${key}"`);
      // Native controls are opt-in; ordinary strings and selects keep their existing inference.
      // Explicit color wins over options, and never copies option lists or numeric constraints.
      const explicit = ['color', 'time', 'textarea'].includes(opts.type) ? opts.type : null;
      const type = explicit || (typeof def === 'boolean' ? 'bool' : typeof def === 'string' ? (opts.options ? 'select' : 'text') : 'number');
      if (type === 'color') {
        def = normalizeColorInput(def);
        if (def === null) throw new Error(`input("${title}"): color default must be a #RRGGBB string (six hex digits)`);
      }
      if (type === 'time' && !normalizeTimeInput(def)) throw new Error(`input("${title}"): a time default must be HH:MM (00:00–23:59)`);
      if (type === 'textarea' && typeof def !== 'string') throw new Error(`input("${title}"): default must be text`);
      if (type === 'number' && !Number.isFinite(def)) throw new Error(`input("${title}"): default must be a number, true/false or text`);
      if (typeof def === 'string' && def.length > LIMITS.text) throw new Error(`input("${title}"): text can be at most ${LIMITS.text} characters`);
      const options = type === 'select' ? Array.from(opts.options, String) : undefined;
      if (options && (options.length > LIMITS.options || options.some((o) => o.length > LIMITS.optionText))) {
        throw new Error(`input("${title}"): at most ${LIMITS.options} options of up to ${LIMITS.optionText} characters`);
      }
      const metadataText = (v, max) => typeof v === 'string' ? v.slice(0, max) : undefined;
      out.inputs.push({ key, title: String(title), def, type, options,
        min: type === 'color' ? undefined : opts.min, max: type === 'color' ? undefined : opts.max, step: type === 'color' ? undefined : opts.step,
        group: metadataText(opts.group, 60), inline: metadataText(opts.inline, 40), hideLabel: opts.hideLabel === true,
        tooltip: metadataText(opts.tooltip, 240) });
      const v = Object.hasOwn(inputs, key) ? inputs[key] : undefined;
      if (type === 'color') return normalizeColorInput(v) || def;
      if (v === undefined) return def;
      if (type === 'time') return normalizeTimeInput(v) || def;
      if (type === 'number') return Number.isFinite(Number(v)) ? Number(v) : def;
      if (type === 'bool') return !!v;
      return String(v).slice(0, LIMITS.text);
    },
    plot(series, opts = {}) {
      if (out.plots.length >= LIMITS.plots) throw new Error(`plot(): a script can draw at most ${LIMITS.plots} plots`);
      const values = toSeries(series, 'plot()');
      const key = `p${out.plots.length}`;
      let color = typeof opts.color === 'string' ? opts.color : '#4FA3F7';
      let colors = null;
      if (Array.isArray(opts.color)) colors = Array.from({ length: n }, (_, i) => { const c = opts.color[i]; return c ? String(c) : null; });
      else if (typeof opts.color === 'function') colors = values.map((v, i) => { const c = opts.color(i, v); return c ? String(c) : null; });
      if (colors) color = colors.find(Boolean) || color;
      out.plots.push({
        key,
        title: String(opts.title || `Plot ${out.plots.length + 1}`).slice(0, 40),
        color, colors,
        type: STYLES.includes(opts.style) ? opts.style : 'line',
        width: opts.width ? Math.max(1, Math.min(4, Number(opts.width))) : undefined,
        values: Float64Array.from(values),
        ...(opts.editable === false ? { editable: false } : {}),
      });
      return key;
    },
    hline(price, opts = {}) {
      if (out.hlines.length >= LIMITS.hlines) throw new Error(`hline(): a script can draw at most ${LIMITS.hlines} levels`);
      out.hlines.push({ price: Number(price), color: opts.color || '#8E8A82' });
    },
    fill(a, b, opts = {}) {
      if (out.fills.length >= LIMITS.fills) throw new Error(`fill(): a script can have at most ${LIMITS.fills} fills`);
      const ref = (x) => {
        if (typeof x === 'number') { const k = `_c${Object.keys(out.consts).length}`; out.consts[k] = x; return k; }
        if (typeof x === 'string' && /^p\d+$/.test(x) && Number(x.slice(1)) < out.plots.length) return x;
        throw new Error('fill(): pass two values returned by plot(), or numbers');
      };
      out.fills.push({ from: ref(a), to: ref(b), color: opts.color || 'rgba(79, 163, 247, 0.12)' });
    },
    marker(condition, opts = {}) {
      const c = toSeries(condition, 'marker()');
      const shape = SHAPES[opts.shape] || 'circle';
      const position = POSITIONS[opts.position] || 'aboveBar';
      const size = markerSize(opts.size);
      for (let i = 0; i < n && out.markers.length < LIMITS.markers; i++) {
        if (c[i] && !Number.isNaN(c[i])) {
          out.markers.push({ i, shape, position, size, color: opts.color || '#4FA3F7', text: opts.text ? String(opts.text).slice(0, 20) : '' });
        }
      }
    },
    log(...args) {
      if (logs.length < LIMITS.logs) logs.push(args.map((a) => (typeof a === 'object' ? JSON.stringify(a) : String(a))).join(' ').slice(0, LIMITS.logText));
    },
    // helpers
    ta,
    na: NaN,
    nz: (x, y = 0) => (Array.isArray(x) ? x.map((v) => (Number.isFinite(v) ? v : y)) : Number.isFinite(x) ? x : y),
    add: elementwise((a, b) => a + b),
    sub: elementwise((a, b) => a - b),
    mul: elementwise((a, b) => a * b),
    div: elementwise((a, b) => a / b),
    max: elementwise(Math.max),
    min: elementwise(Math.min),
    iff: (cond, a, b) => Array.from({ length: n }, (_, i) => ((Array.isArray(cond) ? cond[i] : cond)
      ? (Array.isArray(a) ? a[i] : a) : (Array.isArray(b) ? b[i] : b))),
    rgba(hex, alpha = 1) {
      const h = String(hex).replace('#', '');
      const v = parseInt(h.length === 3 ? h.split('').map((x) => x + x).join('') : h, 16);
      return `rgba(${(v >> 16) & 255}, ${(v >> 8) & 255}, ${v & 255}, ${alpha})`;
    },
  };

  const names = [...Object.keys(api), ...BLOCKED];
  let fn;
  try {
    fn = compile(names, code);
  } catch (e) {
    return { ok: false, error: `${e.name}: ${e.message}`, line: null, logs };
  }
  try {
    fn(...Object.values(api), ...BLOCKED.map(() => undefined));
    if (strat.declared) {
      const report = runBacktest(bars, strat, { ...strat.props, ...(ctx.strategy || {}) }, strat.onBar, ctx.tfSec || 86400);
      out.strategy = report;
    }
  } catch (e) {
    // A script that declared a newer version can still reach a name this build lacks (say it caught
    // the version error itself). Name the version it needs, not just the undefined name.
    const needed = e?.requires || (e instanceof ReferenceError && tooOld(ctx.appVersion, out.meta.requires) ? out.meta.requires : null);
    if (needed) return { ok: false, error: versionError(needed).message, requires: needed, current: ctx.appVersion, line: null, logs };
    return { ok: false, error: `${e.name || 'Error'}: ${e.message}`, line: errorLine(e, names), logs };
  }
  // A backtest over a date range shows only its report: a value per bar for each plot would be a lot
  // of memory over a million bars, for lines nobody sees.
  if (ctx.noPlots) { out.plots = []; out.fills = []; out.drawings = []; out.notices = []; }
  return { ok: true, result: { ...out, logs } };
}

const onMessage = ({ data: msg }) => {
  const started = performance.now();
  let res;
  try {
    res = run(msg);
  } catch (e) {
    res = { ok: false, error: String(e?.message || e), line: null, logs: [] };
  }
  res.ms = Math.round(performance.now() - started);
  try {
    const transfer = res.ok ? res.result.plots.map((p) => p.values.buffer) : [];
    const st = res.ok && res.result.strategy;
    if (st) transfer.push(st.equity.buffer, st.drawdown.buffer, st.buyHold.buffer);
    post({ id: msg.id, ...res }, transfer);
  } catch (e) {
    // e.g. a result that can't be copied to the page
    post({ id: msg.id, ok: false, error: `The result can't be sent to the chart: ${String(e?.message || e)}`, line: null, logs: [], ms: res.ms });
  }
};
// A listener (not `onmessage`), added with the function kept before the scripts' reach was cut.
if (listen) listen('message', onMessage);
else self.onmessage = onMessage; // the Node tests' stand-in worker

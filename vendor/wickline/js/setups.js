// Setups file (issue #82): layouts, watchlists, drawings, indicators, scripts and settings in one JSON
// file, to move them to another computer (keep it in any synced folder; there is no server or cloud sync).
//
// EXPORTED lists the saved keys a file carries, each with a cleaner. EXCLUDED lists every other key the
// app saves, with the reason it stays on this computer. test/setups.test.mjs scans the code and fails
// when a saved key is in neither list, so a new key has to be sorted into one of them.
//
// A file is untrusted input: people share them. Only EXPORTED keys are read and each value is checked
// (bad items in a list are dropped, a wrong type refuses the file); __proto__, constructor and
// prototype refuse it; the size is capped. apiBase, proxy settings and API keys are never read.
// No browser-only imports: node runs this module in the unit test.
import { cleanLists, cleanList } from './watchlist.js';
import { alertLineStyle } from './alert-line-style.js';

export const SETUPS_VERSION = 1;
export const SETUPS_MAX_BYTES = 20 * 1024 * 1024;
const MAX_KEYS = 20000;
const DRAWINGS = 'wickline.drawings.';

const BAD = Symbol('bad'); // wrong type: the file is refused
const SKIP = Symbol('skip'); // nothing usable left: the key is left out
const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const plainName = (v) => typeof v === 'string' && /^[A-Za-z]\w{0,31}$/.test(v) && !(v in Object.prototype);
const text = (max) => (v) => (typeof v === 'string' && v.length <= max ? v : BAD);
const finite = (v) => (Number.isFinite(v) ? v : BAD);
const bool = (v) => (typeof v === 'boolean' ? v : BAD);
const object = (v) => (isObj(v) ? v : BAD);
const oneOf = (...ok) => (v) => (ok.includes(v) ? v : BAD);
/** An array whose bad items are dropped (and counted in note.dropped). */
const listOf = (item) => (v, note) => {
  if (!Array.isArray(v)) return BAD;
  const out = [];
  for (const x of v) { const c = item(x); if (c === BAD) note.dropped++; else out.push(c); }
  return out;
};

function cleanWorkspace(v, note) {
  if (!isObj(v) || !Array.isArray(v.charts)) return BAD;
  const charts = v.charts.filter(isObj).slice(0, 16); // each chart is checked by normalizeChartState on load
  note.dropped += v.charts.length - charts.length;
  if (!charts.length) return SKIP;
  const sync = {};
  if (isObj(v.sync)) for (const k of ['symbol', 'interval', 'crosshair']) if (typeof v.sync[k] === 'boolean') sync[k] = v.sync[k];
  return {
    layout: typeof v.layout === 'string' ? v.layout.slice(0, 16) : '1',
    active: Number.isInteger(v.active) && v.active >= 0 && v.active < charts.length ? v.active : 0,
    charts,
    sync,
  };
}

// Saved layouts and indicator/drawing templates: { id, name, data, at, tool? } (templates.js).
const template = (e) => (isObj(e) && typeof e.id === 'string' && e.id.length <= 64 && typeof e.name === 'string'
  && e.name.length <= 200 && isObj(e.data) && (e.tool === undefined || plainName(e.tool)) ? e : BAD);

const drawing = (d) => (isObj(d) && plainName(d.type) ? d : BAD);

// A community copy keeps its label only with a real library entry (id, issue, author); a record
// without an issue would show as Official, so a shared file can't make its code look official.
function script(s) {
  if (!isObj(s) || typeof s.id !== 'string' || !s.id || s.id.length > 64 || typeof s.name !== 'string' || s.name.length > 200
    || typeof s.code !== 'string' || s.code.length > 1e6) return BAD;
  const out = { id: s.id, name: s.name, code: s.code };
  if (Number.isFinite(s.created)) out.created = s.created;
  if (Number.isFinite(s.updated)) out.updated = s.updated;
  const c = s.community;
  if (isObj(c) && typeof c.id === 'string' && /^[a-z0-9-]{1,80}$/.test(c.id) && Number.isInteger(c.issue) && c.issue > 0
    && typeof c.author === 'string' && /^[A-Za-z0-9-]{1,39}$/.test(c.author)) {
    out.community = { id: c.id, issue: c.issue, author: c.author, updated: typeof c.updated === 'string' ? c.updated.slice(0, 30) : '' };
  }
  return out;
}

function priceAlert(a) {
  if (!isObj(a) || typeof a.id !== 'string' || a.id.length > 64 || typeof a.symbol !== 'string' || !a.symbol
    || a.symbol.length > 100 || !['cross', 'up', 'down'].includes(a.condition) || !Number.isFinite(a.price)) return BAD;
  return {
    id: a.id, symbol: a.symbol, condition: a.condition, price: a.price,
    message: typeof a.message === 'string' ? a.message.slice(0, 500) : '',
    line: alertLineStyle(a.line),
    active: a.active === true,
    created: Number.isFinite(a.created) ? a.created : 0,
    triggeredAt: Number.isFinite(a.triggeredAt) ? a.triggeredAt : null,
    triggerPrice: Number.isFinite(a.triggerPrice) ? a.triggerPrice : null,
  };
}

const COLOR_MODES = ['dark', 'light'];
function appearance(v) {
  if (!isObj(v)) return BAD;
  const custom = { dark: {}, light: {} };
  for (const mode of COLOR_MODES) {
    const src = isObj(v.custom) && isObj(v.custom[mode]) ? v.custom[mode] : {};
    for (const [k, c] of Object.entries(src)) {
      if (/^[a-zA-Z]{1,30}$/.test(k) && !(k in Object.prototype) && typeof c === 'string' && /^#[0-9A-Fa-f]{6}$/.test(c)) custom[mode][k] = c.toUpperCase();
    }
  }
  return { preset: typeof v.preset === 'string' && /^[a-z]{1,20}$/.test(v.preset) && !(v.preset in Object.prototype) ? v.preset : 'crimson', custom };
}

function stringMap(v) {
  if (!isObj(v)) return BAD;
  const out = {};
  for (const [k, s] of Object.entries(v)) if (plainName(k) && plainName(s)) out[k] = s;
  return out;
}

/** The keys a setups file carries (full localStorage keys), each with its cleaner. Drawings: DRAWINGS + symbol. */
export const EXPORTED = Object.freeze({
  'wickline.workspace': cleanWorkspace, // layout and every chart: symbol, timeframe, chart type, indicators
  'wickline.state': object, // the one chart saved before layouts had several (read when there is no workspace)
  'wickline.layoutSizes': object, // pane sizes per layout, checked by validSizes on load
  'wickline.savedLayouts': listOf(template),
  'wickline.indicatorTemplates': listOf(template),
  'wickline.drawingTemplates': listOf(template),
  'wickline.drawingDefaults': object, // each tool's style goes through cleanStyle on load
  'wickline.symbolSize': finite,
  'wickline.magnet': text(16),
  'wickline.toolGroups': stringMap,
  'wickline.favoriteTools': listOf(text(32)),
  'wickline.tfFavorites': listOf(text(16)),
  'wickline.scripts': listOf(script),
  'wickline.watchlists': (v) => (Array.isArray(v) ? cleanLists(v) ?? SKIP : BAD),
  'wickline.watchlistActive': (v) => (v === null ? null : text(64)(v)),
  'wickline.watchlist': (v) => cleanList(v) ?? BAD,
  'wickline.watchlistCollapsed': listOf(text(200)),
  'wickline.alerts': listOf(priceAlert),
  'wickline.theme': oneOf('dark', 'light'),
  'wickline.appearance': appearance,
  'wickline.lang': (v) => (typeof v === 'string' && /^[a-z]{2}(-[A-Z]{2})?$/.test(v) ? v : BAD),
  'wickline.chartTimeZone': (v) => (typeof v === 'string' && /^[\w/+-]{1,64}$/.test(v) ? v : BAD),
  'wickline.futureBars': (v) => (Number.isFinite(v) && v >= 0 && v <= 500 ? v : BAD),
  'wickline.extHours': bool,
  'wickline.overnight': bool,
});
const cleanDrawings = listOf(drawing);

/**
 * Everything else the app saves, and why a setups file leaves it out. Keys are full localStorage keys;
 * `file:` entries are files in the app's data folder (desktop/, server.mjs), not in localStorage.
 */
export const EXCLUDED = Object.freeze({
  'wickline.apiBase': 'server address: a shared file could point the app at someone else\'s server',
  'wickline.tdKey': 'Twelve Data API key (a secret)',
  'wickline.tdRate': 'request rate of that key\'s plan',
  'wickline.updateCheck': 'a shared file must not switch update notices off',
  'wickline.updateDismissed': 'update notice closed on this computer',
  'wickline.paint': 'colors cached for the first paint; rebuilt from appearance and theme',
  'wickline.paper': 'paper trading account: an older file would roll trades back',
  'wickline.paperTicket': 'paper trading order ticket',
  'wickline.paperQty': 'last paper trading quantities',
  'wickline.sideTab': 'last open side panel tab',
  'wickline.marketGroup': 'last open market group',
  'wickline.editorScript': 'last script open in the editor',
  'wickline.communitySort': 'community list sort order',
  'wickline.screener': 'screener filters (view state)',
  'wickline.heatmap': 'heatmap filters (view state)',
  'wickline.news': 'news panel filters (view state)',
  'wickline.testerDates': 'strategy tester date range (view state)',
  'wickline.testerRange': 'strategy tester range mode (view state)',
  'wickline.editorHeight': 'panel height in pixels for this screen',
  'wickline.testerHeight': 'panel height in pixels for this screen',
  'wickline.tradingHeight': 'panel height in pixels for this screen',
  'wickline.screenerHeight': 'panel height in pixels for this screen',
  'wickline.heatmapHeight': 'panel height in pixels for this screen',
  'wickline.newsHeight': 'panel height in pixels for this screen',
  'wickline.optionsHeight': 'panel height in pixels for this screen',
  'wickline.favoriteToolsPosition': 'toolbar position in pixels for this screen',
  'wickline.setupsImported': 'sessionStorage flag for the notice after an import',
  'file:history/': 'downloaded price history (large, and downloadable again)',
  'file:history/settings.json': 'Alpaca API key and secret, history size limit',
  'file:history/jobs.json': 'download jobs on this computer',
  'file:cryptocap.json': 'downloaded market cap data',
  'file:proxy.json': 'proxy settings of this network',
  'file:window-state.json': 'window size and position on this screen',
});

/** True for a full localStorage key that a setups file carries (and an import replaces). */
export function isSetupKey(key) {
  if (typeof key !== 'string') return false;
  if (Object.hasOwn(EXPORTED, key)) return true;
  if (!key.startsWith(DRAWINGS)) return false;
  const sym = key.slice(DRAWINGS.length);
  return sym.length > 0 && sym.length <= 200 && !/[\u0000-\u001f\u007f]/.test(sym);
}

const cleanerOf = (key) => (Object.hasOwn(EXPORTED, key) ? EXPORTED[key] : cleanDrawings);

/**
 * The saved setups in `storage` as { key: value } (values parsed from their JSON). A value the import
 * would refuse (an old or damaged one) is left out, so the file always imports.
 */
export function collectSetups(storage = globalThis.localStorage) {
  const data = {};
  const keys = [];
  for (let i = 0; i < storage.length; i++) keys.push(storage.key(i));
  for (const key of keys.filter(isSetupKey).sort()) {
    let v;
    try { v = JSON.parse(storage.getItem(key)); } catch { continue; } // not JSON
    if (cleanerOf(key)(v, { dropped: 0 }) !== BAD) data[key] = v;
  }
  return data;
}

/** The file's object. `now`: a Date. */
export const setupsFile = ({ data, appVersion = null, now = new Date() }) => ({
  app: 'wickline', kind: 'setups', version: SETUPS_VERSION, exported: now.toISOString(), appVersion, data,
});

const pad = (n) => String(n).padStart(2, '0');
/** wickline-setups-YYYY-MM-DD.json, in local time. */
export const setupsFileName = (now = new Date()) => `wickline-setups-${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}.json`;

const FORBIDDEN = new Set(['__proto__', 'constructor', 'prototype']);
const fail = (code) => Object.assign(new Error(`setups file: ${code}`), { code });

/**
 * Reads a setups file's text. Returns { data, skipped, exported, appVersion }: `data` holds only
 * EXPORTED keys with cleaned values; `skipped` counts keys and list items left out. Throws an Error
 * whose `code` is 'big', 'bad' (not a setups file, or a wrong value type), 'newer' or 'empty'.
 */
export function readSetupsFile(textIn) {
  if (typeof textIn !== 'string') throw fail('bad');
  if (textIn.length > SETUPS_MAX_BYTES) throw fail('big');
  let raw;
  try {
    raw = JSON.parse(textIn, (k, v) => { if (FORBIDDEN.has(k)) throw fail('bad'); return v; });
  } catch { throw fail('bad'); }
  if (!isObj(raw) || raw.app !== 'wickline' || raw.kind !== 'setups' || !Number.isInteger(raw.version) || raw.version < 1) throw fail('bad');
  if (raw.version > SETUPS_VERSION) throw fail('newer');
  if (typeof raw.exported !== 'string' || Number.isNaN(Date.parse(raw.exported))) throw fail('bad');
  if (!isObj(raw.data)) throw fail('bad');
  const keys = Object.keys(raw.data);
  if (keys.length > MAX_KEYS) throw fail('big');
  const data = Object.create(null);
  const note = { dropped: 0 };
  let skipped = 0;
  for (const key of keys) {
    if (!isSetupKey(key)) { skipped++; continue; } // unknown or excluded (apiBase, keys, proxy...)
    const v = cleanerOf(key)(raw.data[key], note);
    if (v === BAD) throw fail('bad');
    if (v === SKIP) { skipped++; continue; }
    data[key] = v;
  }
  if (!Object.keys(data).length) throw fail('empty');
  return {
    data, skipped: skipped + note.dropped, exported: raw.exported,
    appVersion: typeof raw.appVersion === 'string' ? raw.appVersion.slice(0, 32) : null,
  };
}

/**
 * Replaces every saved setup in `storage` with `data` (from readSetupsFile). Keys the file lacks are
 * removed, so the result is the file's setups only. On any error (storage full) the old setups are
 * put back and the error is thrown: nothing changed.
 */
export function replaceSetups(data, storage = globalThis.localStorage) {
  const before = new Map();
  for (let i = 0; i < storage.length; i++) {
    const k = storage.key(i);
    if (isSetupKey(k)) before.set(k, storage.getItem(k));
  }
  try {
    for (const k of before.keys()) storage.removeItem(k);
    for (const k of Object.keys(data)) storage.setItem(k, JSON.stringify(data[k]));
  } catch (err) {
    for (const k of Object.keys(data)) { try { storage.removeItem(k); } catch { /* ignore */ } }
    for (const [k, v] of before) { try { storage.setItem(k, v); } catch { /* ignore */ } }
    throw err;
  }
}

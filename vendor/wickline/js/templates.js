// Saved layouts and templates (#43), each kept under a name the user gives it:
//  - layouts: the whole chart area (grid, every chart's symbol, timeframe, type, indicators, sync);
//  - indicator templates: one chart's indicators and strategies with their settings and colors;
//  - drawing templates: the look of one drawing tool (color, line, thickness, Fib levels...), plus
//    a default look per tool that new drawings start with.
// Drawings themselves stay saved per symbol (drawings.js), so a loaded layout shows them as before.
// Pure apart from the storage passed in; unit-tested in test/templates.test.mjs.

import { STROKE_STYLES, clampWidth } from './stroke.js';
import { safeColor } from './script-sanitize.js';
import { avwapOf } from './avwap-settings.js';
import { vpOf } from './volume-profile.js';

export const NAME_MAX = 60;
/** The most entries kept of each kind; saving one more drops the oldest. */
export const KEEP_MAX = 100;

const KEYS = { layout: 'savedLayouts', indicators: 'indicatorTemplates', drawing: 'drawingTemplates' };
const DEFAULTS_KEY = 'drawingDefaults';

const clone = (o) => (o === undefined ? undefined : JSON.parse(JSON.stringify(o)));
const uid = () => (globalThis.crypto?.randomUUID?.() || `t${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`);

/** A name as saved: one line, spaces collapsed, at most NAME_MAX characters ('' when blank). */
export const cleanName = (s) => String(s ?? '').replace(/\s+/g, ' ').trim().slice(0, NAME_MAX);

const sameName = (a, b) => a.localeCompare(b, undefined, { sensitivity: 'accent' }) === 0;

// --- Drawing styles ----------------------------------------------------------------------------

/** The fields that make a drawing's look. Its points, text, lock and id are not part of it. */
export const STYLE_KEYS = ['color', 'style', 'width', 'size', 'labels', 'labelPos', 'fib', 'avwap', 'vp'];

/**
 * A drawing's look, checked: it may come from storage, so anything odd is dropped and the tool's
 * own default is used for it instead.
 */
export function cleanStyle(s) {
  const out = {};
  if (!s || typeof s !== 'object') return out;
  if (typeof s.color === 'string' && safeColor(s.color, null)) out.color = safeColor(s.color);
  if (STROKE_STYLES.includes(s.style)) out.style = s.style;
  if (Number.isFinite(s.width)) out.width = clampWidth(s.width);
  if (Number.isFinite(s.size)) out.size = Math.round(s.size);
  if (s.labels === false) out.labels = false;
  if (typeof s.labelPos === 'string' && s.labelPos.length <= 20) out.labelPos = s.labelPos;
  if (s.fib && typeof s.fib === 'object' && !Array.isArray(s.fib)) {
    try { const text = JSON.stringify(s.fib); if (text.length <= 20000) out.fib = JSON.parse(text); } catch { /* skip */ }
  }
  if (s.avwap && typeof s.avwap === 'object' && !Array.isArray(s.avwap)) out.avwap = avwapOf({ avwap: s.avwap });
  if (s.vp && typeof s.vp === 'object' && !Array.isArray(s.vp)) out.vp = vpOf({ vp: s.vp });
  return out;
}

/** The look of a drawing, to save as a template or a default. */
export const drawingStyleOf = (d) => cleanStyle(Object.fromEntries(STYLE_KEYS.filter((k) => d?.[k] !== undefined).map((k) => [k, d[k]])));

/**
 * The patch that gives a drawing exactly this look: a field the style doesn't set goes back to the
 * tool's default (removed), except the color, which every drawing has.
 */
export function stylePatch(style) {
  const s = cleanStyle(style);
  const patch = {};
  for (const k of STYLE_KEYS) {
    if (s[k] !== undefined) patch[k] = clone(s[k]);
    else if (k !== 'color') patch[k] = undefined;
  }
  return patch;
}

// --- Indicator templates -----------------------------------------------------------------------

/** One chart's indicators and strategies, without their ids; the strategy on the chart by position. */
export function indicatorTemplateOf(state) {
  const list = Array.isArray(state?.indicators) ? state.indicators : [];
  const at = list.findIndex((i) => i.id === state.activeStrategy);
  return {
    indicators: list.map(({ id, ...rest }) => clone(rest)), // eslint-disable-line no-unused-vars
    activeStrategy: at >= 0 ? at : null,
  };
}

/** A template's indicators with fresh ids, ready for a chart, and which one is the strategy shown. */
export function indicatorsFromTemplate(tpl, newId = uid) {
  const list = Array.isArray(tpl?.indicators) ? tpl.indicators : [];
  const indicators = list.filter((i) => i && typeof i === 'object').map((i) => ({ ...clone(i), id: newId() }));
  const strategy = Number.isInteger(tpl?.activeStrategy) ? indicators[tpl.activeStrategy] : null;
  return { indicators, activeStrategy: strategy?.id ?? null };
}

// --- Layouts -----------------------------------------------------------------------------------

/** What a saved layout keeps: the grid, sync settings, every chart's state and the pane sizes. */
export function layoutSnapshot(ws, sizes) {
  return {
    layout: String(ws.layout),
    active: Number.isInteger(ws.active) ? ws.active : 0,
    sync: clone(ws.sync) || {},
    charts: clone(ws.charts) || [],
    sizes: Array.isArray(sizes) || (sizes && typeof sizes === 'object') ? clone(sizes) : null,
  };
}

// --- Storage -----------------------------------------------------------------------------------

/**
 * Saved entries of each kind ('layout', 'indicators', 'drawing'), in `storage` ({ get, set }, as
 * util.js's store). Each entry is { id, name, data, at } (and `tool` for a drawing template).
 */
export function createTemplates(storage) {
  const valid = (e) => e && typeof e === 'object' && typeof e.id === 'string' && typeof e.name === 'string' && cleanName(e.name)
    && e.data && typeof e.data === 'object';
  const read = (kind) => {
    const v = storage.get(KEYS[kind], []);
    return Array.isArray(v) ? v.filter(valid) : [];
  };
  const write = (kind, list) => storage.set(KEYS[kind], list);
  const listeners = new Set();
  const changed = (kind) => { for (const fn of listeners) fn(kind); };

  return {
    /** Entries of a kind sorted by name; for drawings, only those of `tool` when given. */
    list(kind, tool) {
      return read(kind).filter((e) => !tool || e.tool === tool)
        .sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: 'base' }));
    },
    get(kind, id) { return read(kind).find((e) => e.id === id) || null; },
    /** The entry with this name (ignoring case), for drawings within one tool. */
    find(kind, name, tool) {
      const n = cleanName(name);
      return read(kind).find((e) => sameName(e.name, n) && (!tool || e.tool === tool)) || null;
    },
    /** Saves `data` under `name`, replacing an entry with the same name. Returns it, or null for a blank name. */
    save(kind, name, data, tool) {
      const n = cleanName(name);
      if (!n || !KEYS[kind]) return null;
      const list = read(kind);
      const old = list.find((e) => sameName(e.name, n) && (!tool || e.tool === tool));
      const entry = { id: old?.id || uid(), name: n, data: clone(data), at: Date.now() };
      if (tool) entry.tool = tool;
      const rest = list.filter((e) => e !== old);
      rest.push(entry);
      while (rest.length > KEEP_MAX) rest.splice(rest.indexOf(rest.reduce((a, b) => ((a.at || 0) <= (b.at || 0) ? a : b))), 1);
      write(kind, rest);
      changed(kind);
      return entry;
    },
    remove(kind, id) {
      const list = read(kind);
      const rest = list.filter((e) => e.id !== id);
      if (rest.length === list.length) return false;
      write(kind, rest);
      changed(kind);
      return true;
    },
    /** The look new drawings of this tool start with, or null for the tool's own. */
    defaultStyle(tool) {
      const all = storage.get(DEFAULTS_KEY, {});
      const s = all && typeof all === 'object' ? all[tool] : null;
      return s ? cleanStyle(s) : null;
    },
    setDefaultStyle(tool, style) {
      const all = { ...(storage.get(DEFAULTS_KEY, {}) || {}) };
      if (style) all[tool] = cleanStyle(style); else delete all[tool];
      storage.set(DEFAULTS_KEY, all);
      changed('drawing');
    },
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); },
  };
}

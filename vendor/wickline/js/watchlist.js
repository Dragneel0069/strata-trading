// The watchlist's order and sections. It is saved as one array of strings: symbols ("YAHOO:AAPL")
// and section headings ("§Crypto"); a section holds the symbols below it, up to the next heading.
// Lists saved before sections existed are plain arrays of symbols, so they load unchanged.
// Several such lists can be kept under names (one shown at a time), and shown sorted by % change
// or by change.
// Pure functions, unit-tested in test/watchlist.test.mjs; quote-list.js draws the list.

const MARK = '§';
const MAX_NAME = 40;

export const isSection = (entry) => typeof entry === 'string' && entry.startsWith(MARK);
export const sectionName = (entry) => entry.slice(MARK.length);
export const sectionOf = (name) => MARK + name;
/** The symbols alone, in order. */
export const symbolsOf = (list) => list.filter((e) => !isSection(e));

/** A saved list made safe: strings only, no repeats, no blank section names. Not an array: null. */
export function cleanList(list) {
  if (!Array.isArray(list)) return null;
  const out = [];
  const seen = new Set();
  for (const raw of list) {
    if (typeof raw !== 'string') continue;
    const entry = isSection(raw) ? sectionOf(sectionName(raw).trim().slice(0, MAX_NAME)) : raw.trim();
    if (!entry || entry === MARK || seen.has(entry)) continue;
    seen.add(entry);
    out.push(entry);
  }
  return out;
}

/** A section name that isn't taken yet ("New section", then "New section 2"...). `except`: a name being renamed. */
export function uniqueName(list, name, except = null) {
  const base = String(name ?? '').trim().slice(0, MAX_NAME) || 'Section';
  const taken = new Set(list.filter(isSection).map(sectionName).filter((n) => n !== except));
  if (!taken.has(base)) return base;
  for (let i = 2; ; i++) if (!taken.has(`${base} ${i}`)) return `${base} ${i}`;
}

/** Adds an empty section at the end: { list, name } (the name made unique). */
export function addSection(list, name) {
  const unique = uniqueName(list, name);
  return { list: [...list, sectionOf(unique)], name: unique };
}

/** Renames a section: { list, name }. A blank new name keeps the old one. */
export function renameSection(list, from, to) {
  const unique = String(to ?? '').trim() ? uniqueName(list, to, from) : from;
  return { list: list.map((e) => (e === sectionOf(from) ? sectionOf(unique) : e)), name: unique };
}

/** Removes a section's heading; its symbols join the section above (or the top of the list). */
export const removeSection = (list, name) => list.filter((e) => e !== sectionOf(name));

/** What dragging the entry at index i moves: [start, count] (a symbol alone, a section with its symbols). */
export function blockAt(list, i) {
  if (!isSection(list[i])) return [i, 1];
  let j = i + 1;
  while (j < list.length && !isSection(list[j])) j++;
  return [i, j - i];
}

/**
 * Moves the entry at index `from` so that it lands just before the entry now at index `to`
 * (list.length: at the end). A section moves with its symbols, and only between sections, so it
 * never splits another one or takes the ungrouped symbols at the top. Returns a new list.
 */
export function moveEntry(list, from, to) {
  if (from < 0 || from >= list.length) return list;
  const [start, count] = blockAt(list, from);
  const block = list.slice(start, start + count);
  const rest = [...list.slice(0, start), ...list.slice(start + count)];
  let at = Math.max(0, Math.min(to, list.length));
  if (at > start + count) at -= count;
  else if (at > start) at = start; // dropped onto itself
  if (isSection(list[start])) while (at < rest.length && !isSection(rest[at])) at++;
  return [...rest.slice(0, at), ...block, ...rest.slice(at)];
}

/** The section each symbol is in ('' above the first section): Map symbol → section name. */
export function sectionsBySymbol(list) {
  const out = new Map();
  let current = '';
  for (const e of list) {
    if (isSection(e)) current = sectionName(e);
    else out.set(e, current);
  }
  return out;
}

// --- the change since the previous close (or the 24-hour open for crypto) ---------

/**
 * A quote's absolute change: price minus the previous close. A quote that carries its previous
 * close (`prevClose`: formulas, whose % is taken against |prev|) gives it directly; the rest work it
 * back from the % change (price / (1 + % / 100) is the previous close). No price or %: null.
 */
export function absChange(q) {
  if (!q || !Number.isFinite(q.price)) return null;
  if (Number.isFinite(q.prevClose)) return q.price - q.prevClose;
  const pct = q.change;
  if (!Number.isFinite(pct) || pct <= -100) return null;
  return (q.price * pct) / (100 + pct);
}

/**
 * The Change column's text and color: `decimals` places (the symbol's own price precision),
 * '+' and 'up' above zero, 'down' below, a plain zero when it rounds to 0 at that precision.
 * `format(v, decimals)` writes the number (the UI language's formatNumber). No value: '—'.
 */
export function changeText(v, decimals, format = (x, d) => x.toFixed(d)) {
  if (v == null || !Number.isFinite(v)) return { text: '—', dir: '' };
  const d = Math.max(0, Math.min(12, Number.isInteger(decimals) ? decimals : 2));
  const r = Number(v.toFixed(d)) || 0; // rounded first, so -0.001 at 2 places is 0 (and -0 is 0)
  if (r === 0) return { text: format(0, d), dir: '' };
  return r > 0 ? { text: `+${format(r, d)}`, dir: 'up' } : { text: format(r, d), dir: 'down' };
}

// --- sorting by % change or by change (a view only: the saved order never changes) ---

/** The header's three clicks: high to low, low to high, then the user's own order (null). */
export const nextSort = (mode) => (mode === 'desc' ? 'asc' : mode === 'asc' ? null : 'desc');

/**
 * A click on column `col` ('pct': % change, 'abs': change). The sorted column steps through
 * nextSort; any other column starts high to low, so one column is sorted at a time.
 * sort and the result: { by, mode } (mode null: the user's own order).
 */
export const clickSort = (sort, col) => (sort?.mode && sort.by === col
  ? { by: col, mode: nextSort(sort.mode) }
  : { by: col, mode: 'desc' });

/** What a sorted column compares for one quote: its % change ('pct') or its change ('abs'). */
export const sortValue = (q, by) => (by === 'abs' ? absChange(q) : q?.change);

/**
 * The order to show `list` in, as indices into it. Sorted ('desc' or 'asc') by changeOf(symbol)
 * inside each section, so sections keep their place and their symbols; symbols with no change
 * yet go last, and ties keep the user's order. No mode: the list's own order.
 */
export function sortedOrder(list, changeOf, mode) {
  const idx = list.map((_, i) => i);
  if (mode !== 'desc' && mode !== 'asc') return idx;
  const sign = mode === 'desc' ? -1 : 1;
  const value = (i) => { const v = changeOf(list[i]); return Number.isFinite(v) ? v : null; };
  const byChange = (a, b) => {
    const va = value(a), vb = value(b);
    if (va == null || vb == null) return (va == null) - (vb == null) || a - b;
    return sign * (va - vb) || a - b;
  };
  const out = [];
  let block = [];
  const flush = () => { out.push(...block.sort(byChange)); block = []; };
  for (const i of idx) {
    if (isSection(list[i])) { flush(); out.push(i); } else block.push(i);
  }
  flush();
  return out;
}

// --- several named watchlists ----------------------------------------------------
// Saved as [{ id, name, list, collapsed }] ("watchlists") plus the shown list's id. `list` is the
// array of symbols and sections above; `collapsed` holds the names of its collapsed sections.

/** A list name that isn't taken yet ("Watchlist 2", then "Watchlist 2 (2)"...). `exceptId`: the list being renamed. */
export function uniqueListName(lists, name, exceptId = null, fallback = 'Watchlist') {
  const base = String(name ?? '').trim().slice(0, MAX_NAME) || fallback;
  const taken = new Set(lists.filter((l) => l.id !== exceptId).map((l) => l.name));
  if (!taken.has(base)) return base;
  for (let i = 2; ; i++) if (!taken.has(`${base} (${i})`)) return `${base} (${i})`;
}

const newListId = (lists) => {
  const ids = new Set(lists.map((l) => l.id));
  for (let i = 1; ; i++) if (!ids.has(`wl${i}`)) return `wl${i}`;
};

/** Saved lists made safe: unique ids and names, clean entries. Nothing usable: null. */
export function cleanLists(raw, fallbackName = 'Watchlist') {
  if (!Array.isArray(raw)) return null;
  const out = [];
  for (const x of raw) {
    if (!x || typeof x !== 'object') continue;
    const list = cleanList(x.list);
    if (!list) continue;
    const id = typeof x.id === 'string' && x.id && !out.some((l) => l.id === x.id) ? x.id : newListId(out);
    const collapsed = Array.isArray(x.collapsed) ? [...new Set(x.collapsed.filter((n) => typeof n === 'string'))] : [];
    out.push({ id, name: uniqueListName(out, x.name, null, fallbackName), list, collapsed });
  }
  return out.length ? out : null;
}

/**
 * The saved watchlists, or the one list saved before there were several (`legacy`, with its
 * collapsed sections), kept whole as the first list `firstName`. Nothing saved: `fallback`.
 * Returns { lists, active, migrated }.
 */
export function loadWatchlists({ lists, active, legacy, legacyCollapsed, fallback = [], firstName = 'Watchlist 1' }) {
  const saved = cleanLists(lists);
  if (saved) return { lists: saved, active: saved.some((l) => l.id === active) ? active : saved[0].id, migrated: false };
  const list = cleanList(legacy) ?? cleanList(fallback) ?? [];
  const collapsed = Array.isArray(legacyCollapsed) ? [...new Set(legacyCollapsed.filter((n) => typeof n === 'string'))] : [];
  return { lists: [{ id: 'wl1', name: uniqueListName([], firstName), list, collapsed }], active: 'wl1', migrated: true };
}

/** Adds an empty list at the end: { lists, id }. */
export function addList(lists, name) {
  const id = newListId(lists);
  return { lists: [...lists, { id, name: uniqueListName(lists, name), list: [], collapsed: [] }], id };
}

/** Renames a list (a blank name keeps the old one). */
export function renameList(lists, id, name) {
  if (!String(name ?? '').trim()) return lists;
  return lists.map((l) => (l.id === id ? { ...l, name: uniqueListName(lists, name, id) } : l));
}

/** Deletes a list (never the last one): { lists, active }, the shown list moving to its neighbour. */
export function removeList(lists, id, active) {
  const i = lists.findIndex((l) => l.id === id);
  if (i < 0 || lists.length < 2) return { lists, active };
  const rest = lists.filter((l) => l.id !== id);
  return { lists: rest, active: active === id ? rest[Math.min(i, rest.length - 1)].id : active };
}

/** Replaces one list's fields (its `list` and/or `collapsed`). */
export const updateList = (lists, id, patch) => lists.map((l) => (l.id === id ? { ...l, ...patch } : l));

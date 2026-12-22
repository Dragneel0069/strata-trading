// Ranking symbol-search results, and adding a pasted list of symbols in one go (issue #56).
// Pure functions (the searches come in as arguments), unit-tested in test/symbol-list.test.mjs.

import { t } from './i18n.js';

export const norm = (v) => String(v || '').toUpperCase().replace(/[^A-Z0-9]/g, '');

/** How well a result matches the query (higher first). Q: norm(query); lower: the query in lower case. */
export function score(r, Q, lower) {
  const tk = norm(String(r.ticker).replace(/\.P$/, '')); // BTCUSDT.P (perpetual) -> BTCUSDT
  const base = r.category === 'crypto' ? norm(String(r.name).split('/')[0]) : '';
  const name = String(r.name || '').toLowerCase();
  if (tk === Q || r.alias) return 100;
  if (base && base === Q) return 92;
  // The query plus an exchange or type suffix: SAP.DE, BTC-USD, GC=F.
  const root = norm(String(r.ticker).split(/[.=^-]/).filter(Boolean)[0]);
  if (r.category !== 'crypto' && root === Q) return 90;
  if (tk.startsWith(Q)) return 75;
  if (name.startsWith(lower)) return 60;
  if (base && base.startsWith(Q)) return 55;
  if (name.includes(lower)) return 40;
  return 20;
}

/** One list from every source, best matches first; ties keep each source's own order. */
export function mergeResults(lists, q) {
  const Q = norm(q), lower = q.toLowerCase();
  const all = lists.flatMap((list) => list.map((r, i) => ({ r, i, s: score(r, Q, lower) })));
  // Ties keep each source's own order, except prefix matches, where the shorter ticker wins.
  all.sort((a, b) => b.s - a.s || (a.s === 75 ? a.r.ticker.length - b.r.ticker.length : 0) || a.i - b.i);
  const seen = new Set();
  return all.map((x) => x.r).filter((r) => !seen.has(r.full) && seen.add(r.full)).slice(0, 60);
}

// A ticker as people paste it: letters, digits and the marks tickers use (BRK.B, ^GSPC, GC=F, BTC-USD, BINANCE:BTCUSDT).
const TICKER = /^[A-Z0-9^][A-Z0-9.=^:\-/_!&]*$/;
const MAX_LIST = 200;

/**
 * The symbols in a typed or pasted list, or null when the text is one search. Commas, semicolons,
 * tabs and new lines always separate. Spaces alone separate only when every piece is an upper-case
 * ticker ("AAPL MSFT"), so a name search such as "Toyota Motor" or "S&P 500" stays one query.
 * Repeats (in any case) are dropped. Fewer than two symbols: null.
 */
export function parseSymbolList(text) {
  const s = String(text ?? '').trim();
  if (!s) return null;
  let parts;
  if (/[,;\t\r\n]/.test(s)) parts = s.split(/[,;\s]+/);
  else {
    parts = s.split(/\s+/);
    if (parts.length < 2 || !parts.every((p) => TICKER.test(p))) return null;
  }
  const seen = new Set();
  const out = [];
  for (const p of parts) {
    const tok = p.trim().replace(/^["']+|["']+$/g, '');
    if (!tok || seen.has(tok.toUpperCase())) continue;
    seen.add(tok.toUpperCase());
    out.push(tok);
  }
  return out.length >= 2 ? out.slice(0, MAX_LIST) : null;
}

/** What to search for a token: the ticker part of "BINANCE:BTCUSDT". */
export const queryOf = (token) => (token.includes(':') ? token.slice(token.indexOf(':') + 1) : token);

/**
 * The symbol a token stands for, from the search's merged results (best first), or null.
 * The user's exact match wins: the full symbol ("BINANCE:BTCUSDT"), else a ticker written exactly
 * as typed ("BTCUSDT" over "BTCUSDT.P"). Otherwise the top result, if it is a real match: the same
 * ticker (AAPL), the coin (BTC → its top pair), an alias (XAUUSD → gold) or the ticker plus a
 * market suffix (SAP → SAP.DE). A full symbol that isn't in the results is not found.
 */
export function pickMatch(rows, token) {
  const T = String(token ?? '').trim().toUpperCase();
  if (!T || !rows?.length) return null;
  if (T.includes(':')) return rows.find((r) => r.full.toUpperCase() === T)?.full ?? null;
  const exact = rows.find((r) => String(r.ticker).toUpperCase() === T);
  if (exact) return exact.full;
  return score(rows[0], norm(T), T.toLowerCase()) >= 90 ? rows[0].full : null;
}

/**
 * Looks up every token with search(query) → merged results (a few at a time) and returns
 * { found: [full...] (in the tokens' order, no repeats), missing: [token...] }.
 * A search that fails counts as not found.
 */
export async function resolveSymbols(tokens, search, { concurrency = 4 } = {}) {
  const picks = new Array(tokens.length).fill(null);
  let next = 0;
  const worker = async () => {
    while (next < tokens.length) {
      const i = next++;
      try { picks[i] = pickMatch(await search(queryOf(tokens[i])), tokens[i]); } catch { picks[i] = null; }
    }
  };
  await Promise.all(Array.from({ length: Math.min(concurrency, tokens.length) }, worker));
  const found = [];
  const missing = [];
  picks.forEach((full, i) => {
    if (!full) missing.push(tokens[i]);
    else if (!found.includes(full)) found.push(full);
  });
  return { found, missing };
}

/** Adds `found` to `list` (symbols and sections) at the end, skipping ones already there: { list, added, skipped }. */
export function addSymbols(list, found) {
  const have = new Set(list);
  const added = [];
  for (const full of found) if (!have.has(full)) { have.add(full); added.push(full); }
  return { list: added.length ? [...list, ...added] : list, added, skipped: found.length - added.length };
}

/** The one short notice after adding a list: "Added 12 symbols. 1 was already in the list. Not found: FOO, BAR". */
export function bulkAddNotice({ added, skipped, missing }) {
  const parts = [added ? t('wl.bulk.added', { n: added }) : t('wl.bulk.none')];
  if (skipped) parts.push(t('wl.bulk.skipped', { n: skipped }));
  if (missing.length) {
    const shown = missing.slice(0, 8).map((m) => m.toUpperCase()).join(', ');
    parts.push(t('wl.bulk.missing', { list: missing.length > 8 ? `${shown}…` : shown }));
  }
  return parts.join(' ');
}

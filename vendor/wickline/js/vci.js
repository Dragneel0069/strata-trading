// Vietnam market data from Vietcap (VCI): HOSE, HNX, UPCOM stocks and the VN indices. VCI's API
// only answers requests that look like they come from its own site, so the browser asks the
// optional Wickline server instead (server.mjs /api/vci/*, mapping in lib/vci.mjs). Without a
// server the source reports that it needs one. Live updates poll the latest candle every few
// seconds; a push stream (SSI iBoard) is a later step.

import { apiUrl, dataMode } from './env.js';
import { basePlan, aggregateUtc, groupMulti, skipsWeekends } from './timeframes.js';
import { t } from './i18n.js';

/** Indices shown in their own Markets group; names are the exchange's own. */
export const VCI_INDICES = [
  ['VNINDEX', 'VN-Index'], ['VN30', 'VN30'], ['VN100', 'VN100'],
  ['HNXIndex', 'HNX-Index'], ['HNX30', 'HNX30'], ['HNXUpcomIndex', 'UPCOM Index'],
];

const POLL_MS = 10000; // how often the newest candle is re-read
const QUOTE_MS = 10000; // how often the price board is polled for quotes
const INIT_COUNT = 1500; // bars asked for at first (and per page going back)
const LIST_TTL = 6 * 3600 * 1000; // the instrument list changes rarely

let listCache = null; // { at, symbols: [{ ticker, name }] }
let listFailedAt = 0; // last failed list download: searches skip Vietcap for LIST_RETRY_MS after it
const LIST_RETRY_MS = 3 * 60 * 1000;

async function getJson(url) {
  const r = await fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(15000) });
  const j = await r.json().catch(() => null);
  if (r.status === 403) { const err = new Error(t('vci.blocked')); err.status = 403; throw err; }
  if (!r.ok || !j) {
    const err = new Error(j?.error || `VCI HTTP ${r.status}`);
    err.status = r.status;
    throw err;
  }
  return j;
}

/** Every listed Vietnamese instrument, kept for a few hours; needs the server. */
export async function vciSymbols() {
  if (listCache && Date.now() - listCache.at < LIST_TTL) return listCache.symbols;
  if ((await dataMode()) !== 'server') throw new Error(t('vci.needsServer'));
  if (Date.now() - listFailedAt < LIST_RETRY_MS) throw new Error('VCI list unavailable');
  let j;
  try { j = await getJson(apiUrl('api/vci/list')); } catch (e) { listFailedAt = Date.now(); throw e; }
  listCache = { at: Date.now(), symbols: Array.isArray(j.symbols) ? j.symbols : [] };
  return listCache.symbols;
}

const QUOTE_CHUNK = 800; // symbols per request: keeps the GET URL well under the server's header limit

/** Price-board quotes for a batch of tickers: { ticker, board, price, reference, change } ([] without a server). */
export async function vciQuotes(tickers) {
  const list = (tickers || []).filter(Boolean);
  if (!list.length) return [];
  if ((await dataMode()) !== 'server') return [];
  const batches = [];
  for (let i = 0; i < list.length; i += QUOTE_CHUNK) batches.push(list.slice(i, i + QUOTE_CHUNK));
  const settled = await Promise.allSettled(batches.map((b) =>
    getJson(apiUrl(`api/vci/quotes?symbols=${encodeURIComponent(b.join(','))}`))));
  // One failing batch keeps the others' quotes.
  return settled.flatMap((s) => (s.status === 'fulfilled' && Array.isArray(s.value.quotes) ? s.value.quotes : []));
}

/** The price board polled for the watchlist and Markets rows (last price, change from the reference). */
export function streamVciQuotes(stream, tickers, gen) {
  let busy = false; // a slow answer must not stack requests
  const send = async () => {
    if (busy) return;
    busy = true;
    try {
      const quotes = await vciQuotes(tickers).catch(() => []);
      if (gen !== stream.gen) return;
      for (const q of quotes) if (q.price > 0) stream.emit(`VCI:${q.ticker}`, q.price, q.reference);
    } finally { busy = false; }
  };
  send();
  stream.timers.push(setInterval(() => { if (gen === stream.gen) send(); }, QUOTE_MS));
}

/** Candles for one instrument, ending at `to` (unix seconds), already on the chart's clock. */
async function vciChart(ticker, tfId, to, count) {
  const p = new URLSearchParams({ symbol: ticker, tf: tfId, to: String(to), count: String(count) });
  return getJson(apiUrl(`api/vci/chart?${p}`));
}

/** The chart feed for `VCI:<ticker>`: VCI history on the requested timeframe, plus polling. */
export class VciFeed {
  constructor(ticker, tf) {
    this.ticker = ticker;
    this.tf = tf;
    this.plan = basePlan(tf, 'vci'); // its native granularity, or the largest one that divides it
    this.canLoadMore = true;
    this.closed = false;
    this.timer = null;
    this.name = null;
  }

  /** Native bars → the chart's timeframe (group seconds, weeks or months). */
  toChart(bars) {
    const { agg } = this.plan;
    if (!agg) return bars;
    // W/M (and multi-day) groups come from groupMulti, the same helper the Yahoo feed uses.
    return agg === 'W' || agg === 'M' ? groupMulti(bars, this.tf, skipsWeekends(bars)) : aggregateUtc(bars, this.tf);
  }

  async loadInitial() {
    if ((await dataMode()) !== 'server') throw new Error(t('vci.needsServer'));
    const to = Math.floor(Date.now() / 1000);
    const [res, rows] = await Promise.all([
      vciChart(this.ticker, this.plan.base.id, to, INIT_COUNT),
      // The company name is a nice-to-have: never let the listing fail the chart, or delay it.
      vciSymbols().catch(() => []),
    ]);
    this.name = rows.find((r) => r.ticker === this.ticker)?.name || null;
    return {
      meta: { ...res.meta, symbol: this.ticker, name: this.name || this.ticker, exchange: res.meta?.exchange || 'Vietnam' },
      bars: this.toChart(res.bars || []),
    };
  }

  async loadOlder(firstTime) {
    if (!this.canLoadMore) return [];
    const res = await vciChart(this.ticker, this.plan.base.id, firstTime, INIT_COUNT);
    const older = (res.bars || []).filter((b) => b.time < firstTime);
    if (!older.length) this.canLoadMore = false; // the instrument's history starts here
    return this.toChart(older);
  }

  /** Polls the newest candle: the chart updates it in place by time. */
  subscribe({ bars, status }) {
    status('polling');
    // Enough base bars to cover the whole target candle, so the aggregated latest bar is not
    // rebuilt from a tail (a 5m candle needs its 5 minutes, a week its 7 days).
    const count = Math.max(3, Math.ceil(this.tf.sec / this.plan.base.sec) + 1);
    const poll = async () => {
      if (this.closed) return;
      try {
        const to = Math.floor(Date.now() / 1000);
        const res = await vciChart(this.ticker, this.plan.base.id, to, count);
        const latest = this.toChart(res.bars || []).slice(-1);
        if (latest.length && !this.closed) bars(latest);
      } catch { /* keep what the chart has; asked again in a moment */ }
      if (!this.closed) this.timer = setTimeout(poll, POLL_MS);
    };
    this.timer = setTimeout(poll, POLL_MS);
  }

  close() {
    this.closed = true;
    clearTimeout(this.timer);
  }
}

/** Search rows for Vietnamese instruments (by ticker prefix or a word of the name). */
export async function searchVci(query) {
  const q = String(query || '').trim();
  if (!q) return [];
  let rows;
  try { rows = await vciSymbols(); } catch { return []; }
  const up = q.toUpperCase(), down = q.toLowerCase();
  return rows
    .filter((r) => r.ticker.toUpperCase().startsWith(up) || String(r.name).toLowerCase().includes(down))
    .slice(0, 20)
    .map((r) => ({ full: `VCI:${r.ticker}`, ticker: r.ticker, name: r.name, exchange: 'Vietnam', type: 'stock', precision: 0, category: 'Vietnam' }));
}

/** Every Vietnamese instrument, for the Markets panel's "Vietnam" group, with its last price and change. */
export async function vciUniverse() {
  const rows = await vciSymbols();
  const quotes = await vciQuotes(rows.map((r) => r.ticker)).catch(() => []);
  const by = new Map(quotes.map((q) => [q.ticker, q]));
  return rows.map((r) => {
    const q = by.get(r.ticker);
    return {
      full: `VCI:${r.ticker}`, ticker: r.ticker, name: r.name, exchange: 'Vietnam', type: 'stock', precision: 0,
      price: q?.price > 0 ? q.price : null, change: q?.change ?? null,
    };
  });
}

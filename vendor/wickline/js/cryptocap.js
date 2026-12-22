// Crypto market cap and dominance: "CRYPTOCAP:TOTAL", "CRYPTOCAP:BTC.D"… (TradingView's names), daily
// values the server rebuilds from CoinMarketCap's data (lib/cryptocap.mjs). Weekly, monthly and
// other multi-day charts group the daily values. Each bar is open = high = low = close (one value a
// day), so drawings, indicators and expressions treat them like any other chart. They need the
// server (the desktop app has it): CoinMarketCap doesn't answer browsers.

import { apiUrl, dataMode } from './env.js';
import { aggregateUtc } from './timeframes.js';
import { t } from './i18n.js';

/** The symbols, in the order the search lists them; names come from the dictionaries (cryptocap.name.*). */
export const CRYPTOCAP_IDS = ['TOTAL', 'TOTAL2', 'TOTAL3', 'BTC.D', 'ETH.D', 'USDT.D'];
const NAME_KEY = { TOTAL: 'total', TOTAL2: 'total2', TOTAL3: 'total3', 'BTC.D': 'btcD', 'ETH.D': 'ethD', 'USDT.D': 'usdtD' };
export const cryptocapName = (id) => (NAME_KEY[id] ? t(`cryptocap.name.${NAME_KEY[id]}`) : id);
const isDominance = (id) => id.endsWith('.D');

const RELOAD = 3600 * 1000; // the server asks CoinMarketCap at most once an hour
const loaded = new Map(); // id -> { at, p }

/** The daily bars of one symbol (cached an hour; a failed load is asked again next time). */
export function cryptocapBars(id) {
  const have = loaded.get(id);
  if (have && Date.now() - have.at < RELOAD) return have.p;
  const p = (async () => {
    if ((await dataMode()) !== 'server') throw new Error(t('cryptocap.err.server'));
    let r, body;
    try {
      r = await fetch(apiUrl(`api/cryptocap?id=${encodeURIComponent(id)}`));
      body = await r.json().catch(() => null);
    } catch {
      throw new Error(t('cryptocap.err.server'));
    }
    if (!r.ok || !Array.isArray(body?.bars)) {
      // An older server (no such route) answers 404 without a message.
      throw new Error(body?.error ? t('cryptocap.err.unavailable', { reason: body.error }) : t('cryptocap.err.server'));
    }
    return body.bars.map(([time, v]) => ({ time, open: v, high: v, low: v, close: v, volume: 0 }));
  })();
  p.catch(() => { if (loaded.get(id)?.p === p) loaded.delete(id); });
  loaded.set(id, { at: Date.now(), p });
  return p;
}

export class CryptocapFeed {
  constructor(ticker, tf) {
    this.id = String(ticker).toUpperCase();
    this.tf = tf;
    this.canLoadMore = false; // the whole history comes at once
    this.closed = false;
    this.timer = null;
  }

  toChart(daily) {
    return this.tf.id === '1D' ? daily : aggregateUtc(daily, this.tf);
  }

  async loadInitial() {
    if (!CRYPTOCAP_IDS.includes(this.id)) throw new Error(t('cryptocap.err.unknown', { symbol: this.id }));
    if (!this.tf.daily) throw new Error(t('cryptocap.err.daily'));
    const daily = await cryptocapBars(this.id);
    return {
      meta: {
        symbol: this.id,
        name: cryptocapName(this.id),
        exchange: 'CoinMarketCap',
        currency: isDominance(this.id) ? '%' : 'USD',
        type: 'index',
        precision: isDominance(this.id) ? 2 : 0,
        compact: !isDominance(this.id), // the price scale and legend in T / B, not 13 digits
        tzOffset: 0,
      },
      bars: this.toChart(daily),
    };
  }

  async loadOlder() { return []; }

  /** New days: asked again every hour (today's value moves until the day ends). */
  subscribe({ bars, status }) {
    status('polling');
    const poll = async () => {
      if (this.closed) return;
      try {
        const daily = await cryptocapBars(this.id);
        if (!this.closed) bars(this.toChart(daily).slice(-3));
      } catch { /* the chart keeps what it has; asked again next hour */ }
      if (!this.closed) this.timer = setTimeout(poll, RELOAD);
    };
    this.timer = setTimeout(poll, RELOAD);
  }

  close() {
    this.closed = true;
    clearTimeout(this.timer);
  }
}

/** Search rows for a query: by symbol (BTC.D, BTCD, TOTAL2…) or by a word of the name. */
export function searchCryptocap(query) {
  const raw = String(query || '').trim();
  const Q = raw.toUpperCase().replace(/^CRYPTOCAP:/, '').replace(/[^A-Z0-9]/g, '');
  if (!Q) return [];
  const lower = raw.toLowerCase();
  return CRYPTOCAP_IDS
    .filter((id) => {
      const plain = id.replace('.', '');
      return plain.startsWith(Q) || (lower.length >= 3 && cryptocapName(id).toLowerCase().includes(lower));
    })
    .map(cryptocapRow);
}

/** One row of the search (and of its "Crypto market cap & dominance" section). */
export const cryptocapRow = (id) => ({
  full: `CRYPTOCAP:${id}`, ticker: id, name: cryptocapName(id), exchange: 'CoinMarketCap', type: 'Index', category: 'cryptocap',
});

/** Watchlist and alert quotes: the latest value and the change from the day before. */
export function streamCryptocapQuotes(stream, ids, gen) {
  const send = () => {
    for (const id of ids) {
      cryptocapBars(id).then((bars) => {
        if (gen !== stream.gen || !bars.length) return;
        stream.emit(`CRYPTOCAP:${id}`, bars.at(-1).close, bars.length > 1 ? bars.at(-2).close : null);
      }).catch(() => {});
    }
  };
  send();
  stream.timers.push(setInterval(() => { if (gen === stream.gen) send(); }, RELOAD));
}

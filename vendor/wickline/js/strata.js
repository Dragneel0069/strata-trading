// Strata integration. Native Wickline feeds use wall-clock seconds for the
// chart and UTC seconds for replay, comparisons and scripts.
import { aggregateSessions, aggregateUtc } from './timeframes.js';

const IST = 19800;
const intervalId = (tf) => tf.id === '1D' ? '1d' : tf.id;
const clock = (iso) => Date.parse(iso.length === 10 ? iso + 'T00:00:00Z' : iso + 'Z') / 1000;

async function read(path, options) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) throw new Error(data?.error || 'Strata data unavailable. Retry the chart.');
  return data;
}

let catalog;
const marketInfo = new Map();
const runIntervals = new Map();

// All symbol routes (picker, search, watchlist and layout sync) need a
// supported interval before requesting the new feed.
export function strataTimeframe(full, tf) {
  if (runIntervals.has(full)) return runIntervals.get(full);
  const market = marketInfo.get(full);
  if (market && market.market !== 'Crypto' && !tf.daily && tf.sec % 300) return '5m';
  return tf.id;
}

export function instruments() {
  return catalog ??= read('/api/live/catalog').then((data) => {
    for (const item of data.instruments) marketInfo.set('STRATA:' + item.symbol, item);
    return data.instruments;
  })
    .catch((error) => { catalog = null; throw error; });
}

export function strataInterval(tf, crypto) {
  if (tf.daily) return '1d';
  for (const [seconds, interval] of [[3600, '1h'], [900, '15m'], [300, '5m']]) {
    if (tf.sec % seconds === 0) return interval;
  }
  if (crypto) return '1m';
  throw new Error('Choose a multiple of 5 minutes for this Strata market.');
}

function bar(t, open, high, low, close, volume, offset) {
  const time = clock(t);
  return { time, utcTime: time - offset, open, high, low, close, volume: volume ?? 0 };
}

function marker(fill) {
  const buy = fill.side === 'Buy';
  const leg = fill.right ? ' ' + fill.strike + ' ' + fill.right : '';
  return {
    time: clock(fill.t), position: buy ? 'belowBar' : 'aboveBar',
    shape: buy ? 'arrowUp' : 'arrowDown', color: buy ? '#18aa88' : '#ed6572',
    text: fill.right || (buy ? 'B' : 'S'),
    detail: fill.side + leg + ' @ ' + Number(fill.price.toFixed(6)),
  };
}

export class StrataFeed {
  constructor(ticker, tf) {
    [this.symbol, this.run] = ticker.split('@');
    this.tf = tf;
    this.canLoadMore = false;
    this.controller = new AbortController();
  }

  async loadInitial() {
    if (this.run) return this.loadRun();
    const meta = (await instruments()).find((i) => i.symbol === this.symbol);
    if (!meta) throw new Error('Unknown Strata market. Choose a market from the Strata list.');
    this.interval = strataInterval(this.tf, meta.market === 'Crypto');
    return this.loadMarket();
  }

  async loadRun() {
    const sid = localStorage.strataId;
    if (!/^[a-f0-9]{32}$/.test(this.run) || !sid) throw new Error('Open this run from Strata Backtester.');
    const data = await read('/api/run/' + this.run + '/wickline', {
      headers: { 'X-Workspace': sid }, signal: this.controller.signal,
    });
    if (data.symbol !== this.symbol) throw new Error('Symbol mismatch. Reopen the run in Strata.');
    if (data.interval !== intervalId(this.tf)) {
      throw new Error('This backtest uses ' + data.interval + ' bars. Restore that interval or select a live market.');
    }
    runIntervals.set('STRATA:' + this.symbol + '@' + this.run, this.tf.id);
    this.strataMarkers = data.fills.map(marker);
    this.fillsAt = new Map();
    for (const {time, detail} of this.strataMarkers) {
      const prior = this.fillsAt.get(time);
      this.fillsAt.set(time, prior ? prior + ' · ' + detail : detail);
    }
    return {
      bars: data.bars.map((r) => bar(...r, data.offset)),
      meta: {
        symbol: data.symbol, name: data.strategy.toUpperCase() + ' · ' + data.source,
        type: data.market === 'Crypto' ? 'crypto' : 'stock',
        exchange: 'Strata backtest', precision: data.market === 'Forex' ? 5 : 2,
        tzOffset: data.offset, currency: ['NIFTY', 'NSE'].includes(data.market) ? 'INR' : 'USD',
      },
    };
  }

  async loadMarket() {
    const query = new URLSearchParams({symbol: this.symbol, interval: this.interval});
    const data = await read('/api/live/candles?' + query, {signal: this.controller.signal});
    if (data.symbol !== this.symbol || data.interval !== this.interval) throw new Error('Strata feed mismatch.');
    const crypto = data.market === 'Crypto';
    const nse = data.market === 'NSE';
    const offset = !this.tf.daily && (nse || crypto) ? IST : 0;
    let bars = data.candles.map((c) => bar(c.t, c.o, c.h, c.l, c.c, c.v, offset));
    if (intervalId(this.tf) !== data.interval) {
      if (nse && !this.tf.daily) {
        const anchor = (time) => Math.floor(time / 86400) * 86400 + 9 * 3600 + 15 * 60;
        bars = aggregateSessions(bars, this.tf.sec, {anchor, trimFirst:true});
      } else {
        // Crypto buckets start in UTC even when labels show Indian time.
        const utc = bars.map((b) => ({ ...b, time:b.utcTime }));
        bars = aggregateUtc(utc, this.tf).map((b) => ({ ...b, time:b.time + offset }));
      }
    }
    this.status = data.data_status || (data.is_live ? 'LIVE' : 'STALE');
    this.pollMs = this.symbol.startsWith('KRAKEN_') ? 2000 : 15000;
    return { bars, meta: {
      symbol: this.symbol, name: data.label, precision:data.decimals, currency:data.currency,
      exchange: data.source, tzOffset:offset, type: crypto ? 'crypto' : 'stock',
    }};
  }

  async loadOlder() { return []; }

  subscribe(cb) {
    cb.status(this.run ? 'REPLAY' : this.status);
    if (this.run) return;
    const signal = this.controller.signal;
    const poll = async () => {
      try {
        const {bars} = await this.loadMarket();
        if (!signal.aborted) { cb.bars(bars); cb.status(this.status); }
      } catch {
        if (!signal.aborted) cb.status('DISCONNECTED');
      }
      if (!signal.aborted) this.timer = setTimeout(poll, this.pollMs);
    };
    this.timer = setTimeout(poll, this.pollMs);
  }

  close() {
    this.controller.abort();
    clearTimeout(this.timer);
  }
}

// Only public market symbols participate in alerts and watchlist polling.
// Run IDs never go to an exchange or a quote provider.
export function watchStrata(stream, tickers, generation) {
  for (const ticker of tickers.filter((t) => !t.includes('@'))) {
    const feed = new StrataFeed(ticker, {id:'1D', daily:true});
    stream.unsubs.push(() => feed.close());
    const update = (bars) => {
      if (stream.gen !== generation || !bars.length) return;
      stream.emit('STRATA:' + ticker, bars.at(-1).close, bars.at(-2)?.close);
    };
    feed.loadInitial().then(({bars}) => {
      if (stream.gen !== generation) return;
      update(bars);
      feed.subscribe({bars:update, status:() => {}});
    }).catch(() => {});
  }
}

export async function strataSearch(query) {
  const q = query.toUpperCase().replace(/^STRATA:/, '');
  return (await instruments()).filter((i) => (i.symbol + ' ' + i.label).toUpperCase().includes(q))
    .map((i) => ({
      full:'STRATA:' + i.symbol, ticker:i.symbol, name:i.label, exchange:'', type:i.market, precision:i.decimals, sector:i.group,
      category: i.market === 'Crypto' ? 'crypto' : i.market === 'Forex' ? 'forex'
        : i.symbol.endsWith('NIFTY') ? 'indices' : 'stocks',
    }));
}

export async function setupStrata(getView) {
  const picker = document.getElementById('strata-market');
  picker.addEventListener('change', () => {
    const view = getView();
    const symbol = picker.value;
    if (!view || !symbol) return;
    view.setSymbol(symbol);
  });
  try {
    const markets = await instruments();
    for (const i of markets) {
      const option = new Option(i.label, 'STRATA:' + i.symbol);
      picker.add(option);
    }
    if (getView()) syncStrata(getView());
  } catch {
    picker.options[0].textContent = 'Markets unavailable';
  }
}

export function syncStrata(view) {
  const picker = document.getElementById('strata-market');
  const full = view.state.symbol;
  const local = view.source === 'STRATA';
  const run = local && full.split('@')[1];
  const market = local && !run;
  const tf = view.feed?.interval || (view.tf.daily ? '1d' : intervalId(view.tf));
  const backtest = document.getElementById('strata-backtest');
  const live = document.getElementById('strata-live');
  const context = document.getElementById('strata-context');
  if (run && view.feed?.strataMarkers && !Array.from(picker.options).some((o) => o.value === full)) {
    const option = new Option(view.ticker + ' · Backtest', full);
    picker.add(option);
  }
  picker.value = local && Array.from(picker.options).some((o) => o.value === full) ? full : '';
  backtest.href = run ? '/backtest?' + new URLSearchParams({run}) : '/backtest';
  live.href = market ? '/live?' + new URLSearchParams({symbol:view.ticker, interval:tf}) : '/live';
  context.textContent = !local ? 'Wickline market'
    : !view.feed ? ''
    : run ? 'Frozen run · ' + view.bars.length + ' bars' + (view.replay ? '' : ' · ' + view.feed.strataMarkers.length + ' simulated fills · Hover for details')
    : 'Strata feed · 15s refresh';
}

// The data feed of a formula chart (issue #69): one feed per symbol in the formula, through the same
// sources as any chart, and the formula's candles computed from them (js/formula.js). It answers the
// chart like any other feed: loadInitial, loadOlder, subscribe, close.

import { t } from './i18n.js';
import { formulaOf, formulaLabel, joinBars, barKey, upsertBars, applyTick, formulaBar, decimalsFor } from './formula.js';

// The worst state of the legs is the formula's.
const STATUS_RANK = ['live', 'polling', 'connecting', 'reconnecting', 'error'];

export class FormulaFeed {
  /** createFeed(symbol, tf): a leg's own feed. legName(full): how to name a leg in messages. */
  constructor(full, tf, { createFeed, legName = (s) => s }) {
    const f = formulaOf(full);
    this.full = full;
    this.tf = tf;
    this.ast = f.ast;
    this.legName = legName;
    this.legs = f.legs.map((sym) => ({ sym, feed: createFeed(sym, tf), bars: [], tz: 0, status: 'connecting', map: new Map() }));
    this.closed = false;
    this.cb = null;
    this.firstKey = null; // where the formula's candles start
  }

  get daily() { return !!this.tf.daily; }
  get lateBars() { return false; }
  // A leg's big download to ask about: the chart asks for that leg (its symbol), as on its own chart.
  get pendingAsk() {
    const leg = this.legs.find((l) => l.feed.pendingAsk);
    return leg ? { ...leg.feed.pendingAsk, symbol: leg.sym } : null;
  }
  // A leg whose older pages cost the visitor's Twelve Data credits makes the chart wait for the edge.
  get server() { return this.legs.some((l) => l.feed.server === false) ? false : undefined; }

  /** Legs with nothing before where the formula's candles start: they decide how far back it goes. */
  limiting() {
    const lim = this.legs.filter((l) => !l.bars.length || this.keyOf(l, l.bars[0]) >= this.firstKey);
    return lim.length ? lim : this.legs;
  }

  get canLoadMore() { return !this.closed && this.firstKey != null && this.limiting().every((l) => l.feed.canLoadMore); }

  keyOf(leg, bar) { return barKey(bar, leg.tz, this.daily); }

  index(leg) {
    leg.map = new Map();
    for (const b of leg.bars) leg.map.set(this.keyOf(leg, b), b);
  }

  join() {
    const out = joinBars(this.ast, this.legs, this.daily);
    this.firstKey = out.length ? barKey(out[0], 0, this.daily) : null;
    return out;
  }

  async loadInitial() {
    const results = await Promise.all(this.legs.map((l) => l.feed.loadInitial().catch((e) => {
      const err = new Error(t('formula.err.leg', { symbol: this.legName(l.sym), error: e?.message || String(e) }));
      err.code = e?.code;
      throw err;
    })));
    results.forEach((res, i) => {
      const leg = this.legs[i];
      leg.bars = (res.bars || []).slice().sort((a, b) => a.time - b.time);
      leg.tz = res.meta?.tzOffset || 0;
      leg.meta = res.meta || {};
      this.index(leg);
    });
    for (const leg of this.legs) if (!leg.bars.length) throw new Error(t('formula.err.leg', { symbol: this.legName(leg.sym), error: t('chart.err.noData') }));
    const bars = this.join();
    if (!bars.length) throw new Error(t('formula.err.noOverlap'));
    return {
      meta: {
        symbol: formulaLabel(this.full, this.legName),
        name: '',
        exchange: t('formula.source'),
        currency: '',
        type: 'formula',
        precision: decimalsFor(bars[bars.length - 1].close),
        tzOffset: this.legs[0].tz,
      },
      bars,
    };
  }

  /**
   * Older candles: the legs that limit how far back the formula goes load their older bars (a few
   * rounds, as a leg may come back with too few to reach the others). from: a replay's date.
   */
  async loadOlder(firstTime, opts = {}) {
    for (let round = 0; round < 4 && this.canLoadMore; round++) {
      const need = this.limiting();
      const got = await Promise.all(need.map(async (leg) => {
        const first = leg.bars[0]?.time;
        if (first == null) return 0;
        const older = (await leg.feed.loadOlder(first, opts)).filter((b) => b.time < first);
        if (this.closed || leg.bars[0]?.time !== first) return 0;
        leg.bars = older.concat(leg.bars);
        for (const b of older) leg.map.set(this.keyOf(leg, b), b);
        return older.length;
      }));
      if (this.closed) return [];
      const out = this.join().filter((b) => b.time < firstTime);
      if (out.length) return out;
      if (got.every((n) => !n)) break; // nothing came: the start of the history, a download to ask about, or a failure
    }
    return [];
  }

  status() {
    let worst = 0;
    for (const l of this.legs) worst = Math.max(worst, STATUS_RANK.indexOf(l.status));
    return STATUS_RANK[worst] || 'connecting';
  }

  /** The formula's candles from key `from` on (the ones a leg's change touched). */
  emitFrom(from) {
    if (this.closed || !this.cb || from == null) return;
    const base = this.legs[0];
    const out = [];
    for (let i = base.bars.length - 1; i >= 0; i--) {
      const b = base.bars[i];
      const key = this.keyOf(base, b);
      if (key < from) break;
      const row = [b];
      for (let k = 1; k < this.legs.length; k++) {
        const o = this.legs[k].map.get(key);
        if (!o) break;
        row.push(o);
      }
      if (row.length !== this.legs.length) continue;
      const bar = formulaBar(this.ast, row, b.time, this.daily ? b.utcTime : key);
      if (bar) out.push(bar);
    }
    if (out.length) this.cb.bars(out.reverse());
  }

  onLegBars(i, updates) {
    const leg = this.legs[i];
    if (this.closed || !updates?.length) return;
    const first = upsertBars(leg.bars, updates);
    if (first == null) return;
    let from = Infinity;
    for (let k = leg.bars.length - 1; k >= 0 && leg.bars[k].time >= first; k--) {
      const key = this.keyOf(leg, leg.bars[k]);
      leg.map.set(key, leg.bars[k]);
      from = Math.min(from, key);
    }
    this.emitFrom(from);
  }

  onLegTick(i, tick) {
    const leg = this.legs[i];
    if (this.closed) return;
    const bar = applyTick(leg.bars, tick, this.tf, leg.tz, leg.feed.bucketOf ? (t, last) => leg.feed.bucketOf(t, last) : null);
    if (!bar) return;
    const key = this.keyOf(leg, bar);
    leg.map.set(key, bar);
    this.emitFrom(key);
  }

  subscribe(cb) {
    this.cb = cb;
    this.legs.forEach((leg, i) => leg.feed.subscribe({
      bars: (b) => this.onLegBars(i, b),
      tick: (x) => this.onLegTick(i, x),
      status: (s) => { leg.status = s; if (!this.closed) cb.status(this.status()); },
      extended: () => {}, // a leg's extended-hours price isn't the formula's
    }));
  }

  close() {
    this.closed = true;
    for (const l of this.legs) { try { l.feed.close(); } catch { /* ignore */ } }
  }
}

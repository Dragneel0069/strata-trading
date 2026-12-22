// The time axis past the last candle (issue #31): the times the next candles would have, so the
// axis shows dates there and drawings can sit on them. The chart adds them only as empty points
// on its time scale (a series with no values). The bars, indicators, alerts, replays, backtests,
// scripts, the history cache and exports never see them. Pure functions: tests run them in Node.
//
// Times are chart times (the exchange's wall clock written as UTC), so weekdays and times of day
// are read with the UTC getters, like the rest of the chart code.

const DAY = 86400;
export const FUTURE_BARS_DEFAULT = 10;
export const FUTURE_BARS_MAX = 500;
const SAMPLE = 3000; // the newest bars read to learn the market's weekdays and session hours

/** The saved "empty bars right of the last candle" setting as a whole number 0-500 (0: off). */
export function futureBarsSetting(v) {
  if (v === '' || v == null) return FUTURE_BARS_DEFAULT;
  const n = Math.round(Number(v));
  return Number.isFinite(n) ? Math.max(0, Math.min(FUTURE_BARS_MAX, n)) : FUTURE_BARS_DEFAULT;
}

/** 0 Sunday ... 6 Saturday (1 Jan 1970 was a Thursday). */
const weekday = (t) => (Math.floor(t / DAY) + 4) % 7;
const dayOf = (t) => Math.floor(t / DAY);
const todOf = (t) => t - dayOf(t) * DAY;

/**
 * Saturday (6) and Sunday (0) when the market has no bars on them. Crypto trades every day, so it
 * keeps both. Forex and futures that open on Sunday evening keep Sunday.
 */
export function closedDays(bars, crypto = false) {
  const closed = new Set();
  if (crypto) return closed;
  const seen = new Set();
  for (let i = Math.max(0, bars.length - SAMPLE); i < bars.length; i++) seen.add(weekday(bars[i].time));
  for (const d of [0, 6]) if (!seen.has(d)) closed.add(d);
  return closed;
}

/**
 * The daily closure of an intraday market: { from, to } as times of day, from the last bar's start
 * before the close to the first bar's start after it (from > to when it spans midnight, as for a
 * 09:30-16:00 stock). Null for a market open around the clock, or when the bars cover under 2 days.
 * A closure is a gap of at least an hour that no bar in the sample fills.
 */
export function sessionGap(bars, sec) {
  const n = bars.length;
  if (!n) return null;
  const first = Math.max(0, n - SAMPLE);
  if (bars[n - 1].time - bars[first].time < 2 * DAY) return null;
  const tods = new Set();
  for (let i = first; i < n; i++) tods.add(todOf(bars[i].time));
  const s = [...tods].sort((a, b) => a - b);
  if (s.length === 1) return { from: s[0], to: s[0] }; // one bar a day (a 12h stock chart)
  let best = null, len = 0;
  for (let k = 0; k < s.length; k++) {
    const a = s[k], b = s[(k + 1) % s.length];
    const d = (b - a + DAY) % DAY;
    if (d > len) { len = d; best = { from: a, to: b }; }
  }
  return len > 1.5 * sec && len >= 3600 ? best : null;
}

const inGap = (gap, t) => {
  if (!gap) return false;
  const s = todOf(t);
  return gap.from < gap.to ? s > gap.from && s < gap.to : s > gap.from || s < gap.to;
};

/** The first time at or after t whose time of day is tod. */
const nextAtTod = (t, tod) => {
  const c = dayOf(t) * DAY + tod;
  return c < t ? c + DAY : c;
};

/**
 * The start times of the `count` candles after the last bar, for timeframe tf ({ unit, n, sec }).
 * Minutes and hours step by the timeframe within the market's hours, days step over closed weekend
 * days, weeks by 7 days and months by calendar month (same day of the month, or its last day).
 */
export function futureTimes(bars, tf, count, { crypto = false } = {}) {
  const n = bars?.length || 0;
  count = Math.floor(Number(count) || 0);
  if (!n || count <= 0 || !tf) return [];
  const out = [];
  let t = bars[n - 1].time;
  if (tf.unit === 'M') {
    const d = new Date(t * 1000);
    const y = d.getUTCFullYear(), m = d.getUTCMonth(), day = d.getUTCDate();
    const tod = todOf(t);
    for (let k = 1; k <= count; k++) {
      const mm = m + k * tf.n;
      const lastDay = new Date(Date.UTC(y, mm + 1, 0)).getUTCDate();
      out.push(Date.UTC(y, mm, Math.min(day, lastDay)) / 1000 + tod);
    }
    return out;
  }
  if (tf.unit === 'W') {
    for (let k = 1; k <= count; k++) out.push(t + k * 7 * tf.n * DAY);
    return out;
  }
  const closed = closedDays(bars, crypto);
  const open = (x) => !closed.has(weekday(x));
  if (tf.unit === 'D') {
    for (let k = 0; k < count; k++) {
      for (let left = tf.n; left > 0;) { t += DAY; if (open(t)) left--; }
      out.push(t);
    }
    return out;
  }
  const sec = tf.sec, gap = sessionGap(bars, sec), even = DAY % sec === 0;
  for (let k = 0; k < count; k++) {
    let next = t + sec;
    // Sizes that don't divide a day (25m, 7m) restart their grid each day: at midnight around the
    // clock, at the session's open otherwise (that's the gap's end).
    if (!even && !gap && dayOf(next) !== dayOf(t)) next = dayOf(next) * DAY;
    if (inGap(gap, next)) next = nextAtTod(next, gap.to);
    while (!open(next)) next = (dayOf(next) + 1) * DAY + (gap ? gap.to : 0);
    out.push(next);
    t = next;
  }
  return out;
}

/**
 * A time's logical index past the last bar, when `future` holds the empty points after it. Between
 * two of them it interpolates; past the last one it goes on at one bar per tfSec.
 */
export function futureLogical(lastIndex, lastTime, future, t, tfSec) {
  const f = future?.length || 0;
  if (!f || t <= lastTime) return lastIndex + (t - lastTime) / tfSec;
  if (t >= future[f - 1]) return lastIndex + f + (t - future[f - 1]) / tfSec;
  let lo = -1, hi = f - 1; // lo: -1 stands for the last bar
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (future[mid] <= t) lo = mid; else hi = mid;
  }
  const a = lo < 0 ? lastTime : future[lo];
  return lastIndex + 1 + lo + (t - a) / (future[hi] - a);
}

/** The time at a logical index past the last bar (the inverse of futureLogical). */
export function futureTime(lastIndex, lastTime, future, l, tfSec) {
  const f = future?.length || 0, k = l - lastIndex;
  if (!f || k <= 0) return Math.round(lastTime + k * tfSec);
  if (k >= f) return Math.round(future[f - 1] + (k - f) * tfSec);
  const i = Math.floor(k), frac = k - i;
  const a = i === 0 ? lastTime : future[i - 1];
  return Math.round(a + frac * (future[i] - a));
}

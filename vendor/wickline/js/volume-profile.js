// Fixed-range volume profile: the pure math, shared by the drawing renderer and the tests.
// The renderer is modelled on the approach in TradingView's Apache-2.0 volume-profile plugin
// example (bitmap coordinate space for crisp bars); the code here is original, and the profile
// data is computed from the chart's bars (the example only draws data handed to it).

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

// Standard normal CDF (Abramowitz & Stegun 7.1.26, error < 1e-7). The repo has a more precise
// normCdf in lib/options.mjs, but that is server-only; this copy keeps the browser module standalone.
function normCdf(x) {
  const z = Math.abs(x), t = 1 / (1 + 0.2316419 * z);
  const p = t * (0.319381530 + t * (-0.356563782 + t * (1.781477937 + t * (-1.821255978 + t * 1.330274429))));
  const cdf = 1 - (Math.exp(-z * z / 2) * p) / Math.sqrt(2 * Math.PI);
  return x >= 0 ? cdf : 1 - cdf;
}

/** A profile drawing's settings, kept in `d.vp` (the same shape fib.js uses for `d.fib`). */
export const VP_DEFAULTS = {
  placement: 'right', width: 30,
  rowMode: 'rows', rows: 50, ticks: 1, volume: 'updown', vaPercent: 70, distribution: 'uniform',
  vah: true, val: true, poc: true, pocColor: '#4FA3F7', vahColor: '#26A69A', valColor: '#EF5350',
  up: '#34B886', down: '#EC5246', vaUp: '#26A69A', vaDown: '#EF5350', box: '#8E8A82',
};

const isColor = (c) => typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c);
const clampInt = (v, lo, hi) => clamp(Math.round(v), lo, hi);

/** Complete, safe settings for a saved drawing: anything missing or junk falls back to the default. */
export function vpOf(d) {
  const saved = d?.vp && typeof d.vp === 'object' ? d.vp : {};
  const cfg = {};
  cfg.width = Number.isFinite(saved.width) ? clampInt(saved.width, 1, 100) : VP_DEFAULTS.width;
  cfg.rows = Number.isFinite(saved.rows) ? clampInt(saved.rows, 1, 500) : VP_DEFAULTS.rows;
  cfg.ticks = Number.isFinite(saved.ticks) ? clampInt(saved.ticks, 1, 500) : VP_DEFAULTS.ticks;
  cfg.vaPercent = Number.isFinite(saved.vaPercent) ? clampInt(saved.vaPercent, 1, 100) : VP_DEFAULTS.vaPercent;
  cfg.rowMode = saved.rowMode === 'rows' || saved.rowMode === 'ticks' ? saved.rowMode : VP_DEFAULTS.rowMode;
  cfg.volume = saved.volume === 'total' ? 'total' : 'updown';
  cfg.distribution = saved.distribution === 'normal' ? 'normal' : 'uniform';
  for (const key of ['vah', 'val', 'poc']) {
    cfg[key] = typeof saved[key] === 'boolean' ? saved[key] : VP_DEFAULTS[key];
  }
  cfg.placement = saved.placement === 'left' || saved.placement === 'right' ? saved.placement : VP_DEFAULTS.placement;
  for (const key of ['up', 'down', 'vaUp', 'vaDown', 'box', 'pocColor', 'vahColor', 'valColor']) {
    cfg[key] = isColor(saved[key]) ? saved[key] : VP_DEFAULTS[key];
  }
  return cfg;
}

/**
 * Distribute each bar's volume over price buckets and find POC / value area.
 * `from` and `to` are bar indexes (inclusive) and may arrive in either order.
 * Returns null when there are no bars to profile.
 *
 * A bar's volume is split by how much of each bucket its high-low range covers; a one-price bar
 * puts all of its volume in the bucket containing that price. The value area grows from POC one
 * bucket at a time, always taking the fuller neighbour, until it holds `valueArea` of the volume.
 */
export function volumeProfile(bars, from, to, options = {}) {
  const first = clamp(Math.floor(Math.min(from, to)), 0, bars.length - 1);
  const last = clamp(Math.floor(Math.max(from, to)), 0, bars.length - 1);
  if (!Number.isFinite(first) || !Number.isFinite(last) || last < first || !bars.length) return null;

  let min = Infinity, max = -Infinity;
  for (let i = first; i <= last; i++) {
    const b = bars[i];
    if (!b || !Number.isFinite(b.low) || !Number.isFinite(b.high)) continue;
    min = Math.min(min, b.low, b.high);
    max = Math.max(max, b.low, b.high);
  }
  if (!Number.isFinite(min) || !Number.isFinite(max)) return null;
  if (max === min) { // a flat range still gets usable buckets
    const pad = Math.max(Math.abs(min) * 1e-4, 0.01);
    min -= pad; max += pad;
  }
  // TradingView anchors rows to the tick grid, not the raw data range: align the base down and the
  // top up to whole ticks so row boundaries fall on round prices.
  const tick = Number.isFinite(options.tickSize) && options.tickSize > 0 ? options.tickSize : 0;
  if (tick) {
    min = Math.floor(min / tick) * tick;
    max = Math.ceil(max / tick) * tick;
    if (max === min) max = min + tick;
  }

  const bins = Number.isFinite(options.rowHeight) && options.rowHeight > 0
    ? clamp(Math.ceil((max - min) / options.rowHeight), 1, 500)
    : clamp(Math.floor(options.bins ?? 24), 1, 500);
  const target = clamp(options.valueArea ?? 0.7, 0.01, 1);
  const width = (max - min) / bins;
  const buckets = Array.from({ length: bins }, (_, i) => ({ low: min + i * width, high: min + (i + 1) * width, vol: 0, up: 0, down: 0 }));

  // Feeds for forex/indices often report volume 0. Fall back to one unit per bar (Market Profile's
  // time-at-price idea, like anchoredVwap) so the profile is still meaningful instead of all-zero.
  let anyVolume = false;
  for (let i = first; i <= last; i++) { const b = bars[i]; if (Number.isFinite(b?.volume) && b.volume > 0) { anyVolume = true; break; } }
  let total = 0;
  for (let i = first; i <= last; i++) {
    const b = bars[i];
    if (!b || !Number.isFinite(b.low) || !Number.isFinite(b.high)) continue;
    const w = anyVolume ? (Number.isFinite(b.volume) && b.volume > 0 ? b.volume : 0) : 1;
    if (w <= 0) continue;
    const lo = Math.min(b.low, b.high), hi = Math.max(b.low, b.high);
    const side = b.close >= b.open ? 'up' : 'down';
    total += w;
    if (hi === lo) {
      const bucket = buckets[clamp(Math.floor((lo - min) / width), 0, bins - 1)];
      bucket.vol += w; bucket[side] += w;
      continue;
    }
    const k0 = clamp(Math.floor((lo - min) / width), 0, bins - 1), k1 = clamp(Math.floor((hi - min) / width), 0, bins - 1);
    for (let k = k0; k <= k1; k++) {
      const bucket = buckets[k];
      const from = Math.max(lo, bucket.low), to = Math.min(hi, bucket.high);
      const overlap = to - from;
      if (overlap <= 0) continue;
      let fraction = overlap / (hi - lo);
      if (options.distribution === 'normal') {
        // Assume trades cluster at the bar's midpoint with σ = one sixth of its range (≈ ±3σ spans it).
        const mean = (lo + hi) / 2, sigma = (hi - lo) / 6;
        const denom = normCdf(3) - normCdf(-3);
        const share = (normCdf((to - mean) / sigma) - normCdf((from - mean) / sigma)) / denom;
        if (Number.isFinite(share) && share >= 0) fraction = share;
      }
      const add = w * fraction;
      bucket.vol += add; bucket[side] += add;
    }
  }

  const points = buckets.map((b) => ({ price: (b.low + b.high) / 2, vol: b.vol, up: b.up, down: b.down, low: b.low, high: b.high }));
  let poc = 0;
  for (let i = 1; i < bins; i++) if (buckets[i].vol > buckets[poc].vol) poc = i;

  let left = poc, right = poc, area = buckets[poc].vol;
  const need = total * target;
  while (area < need && (left > 0 || right < bins - 1)) {
    const lv = left > 0 ? buckets[left - 1].vol : -1;
    const rv = right < bins - 1 ? buckets[right + 1].vol : -1;
    if (rv > lv) { right++; area += buckets[right].vol; }
    else if (lv >= 0) { left--; area += buckets[left].vol; }
    else break;
  }

  for (let i = 0; i < bins; i++) points[i].va = i >= left && i <= right;

  return {
    points, poc: points[poc].price, val: buckets[left].low, vah: buckets[right].high,
    total, min, max, width, from: first, to: last, valueArea: area,
    timeAtPrice: !anyVolume, // no bar had volume: rows count bars, not volume
  };
}

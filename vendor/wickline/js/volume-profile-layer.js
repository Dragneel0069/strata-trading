// Volume profile layers for the built-in indicators (visible range, session/periodic), drawn on
// the price pane through the chart library's plugin interface. The price/volume maths is
// volume-profile.js's; this file decides which bar ranges become profiles and how they paint.

import { volumeProfile } from './volume-profile.js';
import { withAlpha } from './util.js';
import { t } from './i18n.js';
import { tzOffset } from './tz.js';

const DAY = 86400;

/** Clock-session zones, their standard-time offsets (fallback), and their [open, close) windows. */
const CLOCK_ZONES = { us: 'America/New_York', eu: 'Europe/London', asia: 'Asia/Tokyo' };
const CLOCK_FALLBACK = { us: -5 * 3600, eu: 0, asia: 9 * 3600 };
const CLOCK_WINDOW = { us: [9.5 * 3600, 16 * 3600], eu: [8 * 3600, 16 * 3600], asia: [8 * 3600, 15 * 3600] };
const isClockPeriod = (period) => period === 'us' || period === 'eu' || period === 'asia';

/**
 * The zone-local day of UTC instant `utc` if the bar interval starting there overlaps the
 * session window, else null. Offsets come from tz.js (per-day cached, DST-exact).
 */
function sessionDay(utc, period, durSec = 0) {
  const offset = tzOffset(CLOCK_ZONES[period], utc) ?? CLOCK_FALLBACK[period];
  const local = utc + offset;
  const sod = ((local % DAY) + DAY) % DAY;
  if (durSec >= DAY) return Math.floor(local / DAY); // 1D and longer bars contain the whole session
  const [open, close] = CLOCK_WINDOW[period];
  return sod < close && (sod >= open || sod + durSec > open) ? Math.floor(local / DAY) : null;
}

/**
 * The period a bar belongs to, or null when it belongs to none (outside a US/EU/Asia clock
 * session): a UTC day (daily), a Monday week (weekly), a calendar month (month), one hour of
 * chart time (targeted), four (wide), a fixed block of blockSec seconds (custom), or a
 * trading-clock session's local day. For the clock sessions `time` is the bar's true UTC
 * instant (callers convert chart time first — see periodSpans/draw); durSec is the bar's
 * duration, so a bar straddling the open/close still belongs to the session it overlaps.
 * Targeted/wide take their length from blockSec when the layer supplies one (scaled to the
 * timeframe, see draw()); the fallbacks are their 5m-chart lengths, 1h and 4h.
 */
export function periodKey(time, period = 'daily', blockSec, durSec = 0) {
  if (!Number.isFinite(time)) return null;
  if (period === 'week' || period === 'weekly') return Math.floor((Math.floor(time / DAY) + 3) / 7); // weeks start on Monday
  if (period === 'month') { const d = new Date(time * 1000); return d.getUTCFullYear() * 12 + d.getUTCMonth(); }
  if (period === 'targeted') return Math.floor(time / (blockSec > 0 ? blockSec : 3600)); // scaled in draw()
  if (period === 'wide') return Math.floor(time / (blockSec > 0 ? blockSec : 4 * 3600));
  if (period === 'custom') return Math.floor(time / (blockSec > 0 ? blockSec : DAY));
  if (isClockPeriod(period)) return sessionDay(time, period, durSec);
  return Math.floor(time / DAY); // daily (and legacy 'session')
}

/**
 * The period spans [i0, i1] covering bars from..to (inclusive): each span is a whole run of
 * bars of the same period, in order. Bars in no period (outside a clock session) get no span
 * and break the run. Pure, for the layer and its test.
 */
export function periodSpans(bars, from, to, period = 'daily', blockSec, utcOf, durSec = 0) {
  const lo = Math.max(0, Math.floor(from)), hi = Math.min(bars.length - 1, Math.floor(to));
  const clock = isClockPeriod(period);
  const spans = [];
  let start = -1, key = null;
  for (let i = lo; i <= hi; i++) {
    const bar = bars[i];
    // Clock sessions classify by the true UTC instant: an explicit utcOf(bar) conversion wins,
    // then the bar's own utcTime, then chart time (raw streams already in UTC).
    const time = clock
      ? (utcOf ? utcOf(bar) : (Number.isFinite(bar?.utcTime) ? bar.utcTime : bar?.time))
      : bar?.time;
    const k = periodKey(time, period, blockSec, durSec);
    if (k == null) {
      if (start >= 0) { spans.push({ i0: start, i1: i - 1 }); start = -1; key = null; }
      continue;
    }
    if (start < 0) { start = i; key = k; continue; }
    if (k !== key) { spans.push({ i0: start, i1: i - 1 }); start = i; key = k; }
  }
  if (start >= 0) spans.push({ i0: start, i1: hi });
  return spans;
}

export class VolumeProfileLayer {
  /**
   * view: the ChartView (bars, chart). cfg: { mode: 'visible' | 'period', period, placement,
   * rowMode, rows, ticks, width (percent), va (percent), volume: 'updown' | 'total',
   * distribution, labels, poc/vah/val (+ colors), up/down/vaUp/vaDown, showBox, box } — or a
   * function returning it, read afresh on every frame so settings edits apply without a rebuild.
   */
  constructor(view, cfg) {
    this.view = view;
    this._cfg = typeof cfg === 'function' ? cfg : () => cfg;
    this.chart = null;
    this.series = null;
    this.request = null;
    this.hidden = false;
    this._cache = new Map();
    this._cacheBars = null;
    this._views = [{ zOrder: () => 'top', renderer: () => ({ draw: (target) => this.draw(target) }) }];
  }

  attached({ chart, series, requestUpdate }) { this.chart = chart; this.series = series; this.request = requestUpdate; }
  detached() { this.chart = null; this.series = null; this.request = null; }
  updateAllViews() {}
  paneViews() { return this._views; }
  setHidden(on) { this.hidden = on; this.request?.(); }

  draw(target) {
    const { chart, series } = this;
    const bars = this.view.bars;
    if (this.hidden || !chart || !series || !bars.length) return;
    const range = chart.timeScale().getVisibleLogicalRange();
    if (!range) return;
    const cfg = this._cfg();
    let from = Math.max(0, Math.floor(range.from)), to = Math.min(bars.length - 1, Math.ceil(range.to));
    if (to < from) return;
    const ts = chart.timeScale();
    // Coordinates come from the main series, not the attached anchor: the anchor carries no data
    // points (all whitespace), so the chart library gives it no price range and its
    // priceToCoordinate is always null. The main series is on the same pane and scale.
    const coord = this.view.main || series;
    target.useMediaCoordinateSpace(({ context: ctx, mediaSize }) => {
      if (cfg.mode === 'visible') {
        const maxW = mediaSize.width * cfg.width / 100;
        const left = cfg.placement === 'left';
        const x = left ? 4 : mediaSize.width - 4;
        this.paint(ctx, coord, from, to, {
          x, maxW, dir: left ? 1 : -1, paneH: mediaSize.height, cfg,
          boxX0: left ? x : x - maxW, boxX1: left ? x + maxW : x,
        });
        return;
      }
      // Whole periods at the edges: pan into the middle of a session and it still profiles whole.
      // Bars in no period (outside a US/EU/Asia session) never expand the range.
      const tfSec = Number(this.view.tf?.sec) || 0;
      const blockSec = cfg.period === 'custom'
        ? Math.max(1, cfg.customLen || 1) * (cfg.customUnit === 'hours' ? 3600 : DAY)
        // Targeted fits the timeframe: at least an hour, but never fewer than 12 bars a profile
        // (on 5m that is exactly the advertised 1 hour; on 1H it is 12 bars, not 1). Wide likewise: 4h / 48 bars.
        : cfg.period === 'targeted' ? Math.max(3600, 12 * tfSec)
        : cfg.period === 'wide' ? Math.max(4 * 3600, 48 * tfSec)
        : undefined;
      // Clock sessions classify by the bar's true UTC instant (bar.utcTime, else chart-view's
      // utcAt conversion); other periods stay on chart time. keyAt caches the edge key per walk.
      const clock = isClockPeriod(cfg.period);
      const barTime = (b) => !clock ? b?.time
        : (Number.isFinite(b?.utcTime) ? b.utcTime : (this.view.utcAt ? this.view.utcAt(b?.time) : b?.time));
      const keyAt = (i) => { const b = bars[i]; return b ? periodKey(barTime(b), cfg.period, blockSec, tfSec) : null; };
      let kFrom = keyAt(from);
      while (from > 0) { const kp = keyAt(from - 1); if (kFrom == null || kp !== kFrom) break; from--; kFrom = kp; }
      let kTo = keyAt(to);
      while (to < bars.length - 1) { const kn = keyAt(to + 1); if (kTo == null || kn !== kTo) break; to++; kTo = kn; }
      for (const { i0, i1 } of periodSpans(bars, from, to, cfg.period, blockSec, clock ? barTime : undefined, tfSec)) {
        const x0 = ts.logicalToCoordinate(i0), x1 = ts.logicalToCoordinate(i1);
        if (x0 == null || x1 == null || x1 < -50 || x0 > mediaSize.width + 50) continue; // off screen
        const right = cfg.placement === 'right';
        this.paint(ctx, coord, i0, i1, {
          x: right ? x1 - 2 : x0 + 2, maxW: Math.max(8, (x1 - x0) * cfg.width / 100),
          dir: right ? -1 : 1, paneH: mediaSize.height, cfg, boxX0: x0, boxX1: x1,
        });
      }
    });
  }

  /**
   * One profile over bars i0..i1, rows growing from x in dir (+1 right, -1 left), like the
   * fixed-range drawing: value-area rows in their own colours, dashed POC/VAH/VAL levels with
   * price labels on the open side. place: { x, maxW, dir, paneH, boxX0, boxX1, cfg? } — cfg is
   * the frame's settings from draw(); direct callers may omit it and the layer reads its own.
   */
  paint(ctx, series, i0, i1, { x, maxW, dir, paneH, boxX0, boxX1, cfg: givenCfg }) {
    const cfg = givenCfg ?? this._cfg();
    const tickSize = 10 ** -(this.view.meta?.precision ?? 2);
    const opts = cfg.rowMode === 'ticks'
      ? { rowHeight: cfg.ticks * tickSize, tickSize, valueArea: cfg.va / 100, distribution: cfg.distribution }
      : { bins: cfg.rows, tickSize, valueArea: cfg.va / 100, distribution: cfg.distribution };
    const bars = this.view.bars;
    if (this._cacheBars !== bars) { this._cache.clear(); this._cacheBars = bars; }
    const lastBar = bars[bars.length - 1];
    const tail = i1 >= bars.length - 1 && lastBar ? `${lastBar.time}|${lastBar.close}|${lastBar.volume}` : 'past';
    const cacheKey = [i0, i1, tail, tickSize, cfg.rowMode === 'ticks' ? `t${cfg.ticks}` : `r${cfg.rows}`, cfg.va, cfg.distribution].join('|');
    let prof = this._cache.get(cacheKey);
    if (!prof) {
      prof = volumeProfile(bars, i0, i1, opts);
      if (prof) { if (this._cache.size >= 1024) this._cache.delete(this._cache.keys().next().value); this._cache.set(cacheKey, prof); } // full: drop the oldest
    }
    if (!prof || !(prof.total > 0)) return;
    if (series.priceToCoordinate(prof.poc) == null) return; // no usable scale: no rows, no ghost box
    let maxVol = 0;
    for (const p of prof.points) if (p.vol > maxVol) maxVol = p.vol;
    if (!(maxVol > 0)) return;
    const cUpOut = withAlpha(cfg.up, 0.55), cDownOut = withAlpha(cfg.down, 0.55);
    const cVaUp = withAlpha(cfg.vaUp, 0.8), cVaDown = withAlpha(cfg.vaDown, 0.8);
    const cUpIn = withAlpha(cfg.up, 0.8);
    if (cfg.showBox) {
      ctx.fillStyle = withAlpha(cfg.box, 0.08);
      ctx.fillRect(boxX0, 0, Math.max(1, boxX1 - boxX0), paneH);
    }
    for (const p of prof.points) {
      const yTop = series.priceToCoordinate(p.high), yBot = series.priceToCoordinate(p.low);
      if (yTop == null || yBot == null) continue;
      const h = Math.max(1, yBot - yTop - 1);
      const w = (p.vol / maxVol) * maxW;
      if (w < 0.5) continue;
      const inVa = p.va;
      const left = dir > 0 ? x : x - w;
      if (cfg.volume === 'total') {
        ctx.fillStyle = inVa ? cUpIn : cUpOut;
        ctx.fillRect(left, yTop, w, h);
      } else {
        const upW = p.vol > 0 ? (w * p.up) / p.vol : 0;
        ctx.fillStyle = inVa ? cVaUp : cUpOut;
        ctx.fillRect(dir > 0 ? left : left + (w - upW), yTop, upW, h);
        ctx.fillStyle = inVa ? cVaDown : cDownOut;
        ctx.fillRect(dir > 0 ? left + upW : left, yTop, Math.max(0, w - upW), h);
      }
    }
    const levels = [
      [cfg.poc, prof.poc, cfg.pocColor, 'poc'],
      [cfg.vah, prof.vah, cfg.vahColor, 'vah'],
      [cfg.val, prof.val, cfg.valColor, 'val'],
    ];
    const xFrom = dir > 0 ? x : x - maxW, xTo = dir > 0 ? x + maxW : x;
    const fmt = (p) => this.view.formatPrice?.(p) ?? String(p);
    if (cfg.labels) {
      ctx.font = '600 10px -apple-system, "Segoe UI", Roboto, sans-serif';
      ctx.textBaseline = 'middle';
      ctx.textAlign = dir > 0 ? 'left' : 'right';
    }
    ctx.lineWidth = 1;
    for (const [on, price, color, kind] of levels) {
      if (!on) continue;
      const y = series.priceToCoordinate(price);
      if (y == null) continue;
      ctx.strokeStyle = color;
      ctx.setLineDash([4, 3]);
      ctx.beginPath();
      ctx.moveTo(xFrom, y);
      ctx.lineTo(xTo, y);
      ctx.stroke();
      ctx.setLineDash([]);
      if (cfg.labels) {
        const label = kind === 'poc'
          ? t('draw.vp.poc') + (prof.timeAtPrice ? ` · ${t('draw.vp.noVolume')}` : '')
          : t(kind === 'vah' ? 'draw.vp.vah' : 'draw.vp.val');
        ctx.fillStyle = color;
        ctx.fillText(`${label} ${fmt(price)}`, dir > 0 ? x + maxW + 5 : x - maxW - 5, y);
      }
    }
  }
}

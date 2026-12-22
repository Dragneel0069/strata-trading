// Chart time is the exchange's wall clock written as UTC (09:30 in New York is stored as 09:30Z), so
// showing another clock means adding that zone's offset for the bar's own day. Labels only: bar.time,
// drawings, alerts and scripts keep their meaning.

import { chartToUtc, offsetAt, tzOffset } from './tz.js';
import { settings } from './env.js';

const localZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || null;

/** The clock picked in the settings, or null for the exchange's own (the default). */
export function chosenZone() {
  const v = settings.chartTimeZone;
  const zone = v === 'exchange' ? null : v === 'local' ? localZone() : v;
  return zone && tzOffset(zone, Date.now() / 1000) != null ? zone : null;
}

/** The zone the app's global clocks print: the chosen one, or the computer's for exchange time. */
export function appZone() {
  const zone = chosenZone();
  return zone === 'utc' ? 'UTC' : zone ?? localZone() ?? 'UTC';
}

/** An instant (ms since epoch) as a clock time in `zone`: "18:16" or "18:16:04". */
export function instantText(ms, zone, locale, seconds = false) {
  return new Date(ms).toLocaleTimeString(locale, {
    hour: '2-digit', minute: '2-digit', ...(seconds ? { second: '2-digit' } : {}), timeZone: zone,
  });
}

/** A chart time as the wall clock of `zone`, in seconds. Daily bars keep their session date. */
export function clockSeconds(meta, t, zone, daily) {
  if (!zone || daily) return t;
  const utc = chartToUtc(meta?.exchangeTz ?? null, t, meta?.tzOffset || 0);
  return utc + offsetAt(zone, utc, 0);
}

/** The inverse of clockSeconds: a wall-clock time in `zone` back to the chart's clock, in seconds. */
export function chartSeconds(meta, t, zone, daily) {
  if (!zone || daily) return t;
  const utc = chartToUtc(zone === 'utc' ? 'UTC' : zone, t, 0);
  return utc + offsetAt(meta?.exchangeTz ?? null, utc, meta?.tzOffset || 0);
}

const fmts = new Map();
function fmt(key, locale, opts) {
  let f = fmts.get(key);
  if (!f) { f = new Intl.DateTimeFormat(locale, opts); fmts.set(key, f); }
  return f;
}

const monthShort = (locale, d) => fmt(`${locale}|m`, locale, { timeZone: 'UTC', month: 'short' }).format(d);
const clock = (locale, d, seconds) => fmt(`${locale}|${seconds ? 'hms' : 'hm'}`, locale, {
  timeZone: 'UTC', hour: '2-digit', minute: '2-digit', ...(seconds ? { second: '2-digit' } : {}), hourCycle: 'h23',
}).format(d);

const pad2 = (n) => String(n).padStart(2, '0');

/** The crosshair label: the text the chart library builds, read in the chosen clock ('2026-07-01  13:05'). */
export function crosshairText(meta, t, zone, daily, lang) {
  const d = new Date(clockSeconds(meta, t, zone, daily) * 1000);
  const date = lang === 'en'
    ? `${pad2(d.getUTCDate())} ${monthShort('en', d)} '${String(d.getUTCFullYear()).slice(-2)}`
    : `${d.getUTCFullYear()}-${pad2(d.getUTCMonth() + 1)}-${pad2(d.getUTCDate())}`;
  // Three spaces: the library's own label leaves that gap.
  return daily ? date : `${date}   ${pad2(d.getUTCHours())}:${pad2(d.getUTCMinutes())}`;
}

/** A zone's distance from UTC right now, as "UTC+2" ("UTC" at zero, '' when there is no zone). */
export function utcSuffix(zone, at = Date.now() / 1000) {
  if (!zone) return '';
  const off = tzOffset(zone === 'utc' ? 'UTC' : zone, at);
  if (off == null) return '';
  if (off === 0) return 'UTC';
  const sign = off < 0 ? '-' : '+';
  const abs = Math.abs(off);
  const h = Math.floor(abs / 3600);
  const m = Math.floor((abs % 3600) / 60);
  return `UTC${sign}${h}${m ? `:${pad2(m)}` : ''}`;
}

/** A tick mark's text for the chosen clock. Types are Lightweight Charts': 0 year, 1 month, 2 day, 3 time, 4 time with seconds. */
export function tickText(meta, t, zone, daily, type, locale) {
  const shifted = clockSeconds(meta, t, zone, daily);
  const d = new Date(shifted * 1000);
  if (type === 0) {
    const raw = new Date(t * 1000);
    if (d.getUTCFullYear() !== raw.getUTCFullYear()) {
      return `${d.getUTCDate()} ${monthShort(locale, d)} '${String(d.getUTCFullYear()).slice(-2)}`;
    }
    return String(d.getUTCFullYear());
  }
  if (type === 1) {
    const raw = new Date(t * 1000);
    if (d.getUTCMonth() !== raw.getUTCMonth() || d.getUTCFullYear() !== raw.getUTCFullYear()) {
      return `${d.getUTCDate()} ${monthShort(locale, d)}`;
    }
    return monthShort(locale, d);
  }
  if (type === 2) return String(d.getUTCDate());
  return clock(locale, d, type === 4);
}

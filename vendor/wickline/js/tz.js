// Time-zone offsets for the bars of an exchange, at each bar's own instant. Charts show an
// exchange's own clock (9:30 is the New York open in summer and in winter), so a bar's offset
// is the one of its own instant, not today's: with today's, a summer bar seen in winter is an
// hour off. The page and the server share this file (server.mjs imports ./public/js/ the same way).

const fmts = new Map();
const dayCache = new Map();

function formatter(tz) {
  if (!tz) return null;
  if (fmts.has(tz)) return fmts.get(tz);
  let f = null;
  try {
    f = new Intl.DateTimeFormat('en-US', {
      timeZone: tz, hourCycle: 'h23',
      year: 'numeric', month: 'numeric', day: 'numeric', hour: 'numeric', minute: 'numeric', second: 'numeric',
    });
  } catch { /* not a time zone this system knows */ }
  if (fmts.size > 200) fmts.clear();
  fmts.set(tz, f);
  return f;
}

function rawOffset(f, t) {
  const s = Math.floor(t);
  const parts = f.formatToParts(new Date(s * 1000));
  const v = Object.fromEntries(parts.map((p) => [p.type, +p.value]));
  return Date.UTC(v.year, v.month - 1, v.day, v.hour, v.minute, v.second) / 1000 - s;
}

/** The UTC offset (seconds) of time zone tz (e.g. 'America/New_York') at instant t; null if tz is unknown. */
export function tzOffset(tz, t) {
  if (!Number.isFinite(t) || Math.abs(t) > 8e12) return null;
  const f = formatter(tz);
  if (!f) return null;
  const day = Math.floor(t / 86400);
  const id = `${tz}|${day}`;
  if (dayCache.has(id)) {
    const cached = dayCache.get(id);
    return cached === null ? rawOffset(f, t) : cached;
  }
  const start = day * 86400;
  const offStart = rawOffset(f, start);
  const offEnd = rawOffset(f, start + 86399);
  const same = offStart === offEnd;
  if (dayCache.size > 20000) dayCache.clear();
  dayCache.set(id, same ? offStart : null);
  return same ? offStart : rawOffset(f, t);
}

/** A bar's offset: its exchange's on that day, or `fallback` (today's) when the time zone isn't known. */
export const offsetAt = (tz, t, fallback) => (tz ? tzOffset(tz, t) ?? fallback : fallback);

/** Chart time back to the UTC instant it stands for: the first step picks the day, the second confirms its offset. */
export function chartToUtc(tz, t, fallback) {
  const utc = t - offsetAt(tz, t - fallback, fallback);
  return t - offsetAt(tz, utc, fallback);
}

// Pure calculations over the visible event prefix. Size is in venue units.
const positive = (n) => Number.isFinite(n) && n > 0;
export function validate(events) {
  if (!Array.isArray(events) || !events.length || events.length > 25000)
    throw Error('Choose 1 to 25,000 events.');
  let last = 0;
  const ids = new Set();
  for (const [index, e] of events.entries()) {
    const bad = () => {
      throw Error(
        'Check event ' + (index + 1) + ' for an invalid timestamp, price, side or duplicate trade.',
      );
    };
    if (!e || !Number.isSafeInteger(e.t) || e.t < 1e12 || e.t > 4102444800000 || e.t < last) bad();
    if (
      ['price', 'size', 'oi', 'bid', 'ask'].some(
        (k) => e[k] != null && (!Number.isFinite(e[k]) || e[k] < 0),
      )
    )
      bad();
    if (e.kind !== 'trade' && e.side != null) bad();
    if (e.kind !== 'book' && (e.bids != null || e.asks != null)) bad();
    last = e.t;
    if (e.kind === 'trade') {
      if (!positive(e.price) || !positive(e.size) || !['buy', 'sell', 'unknown'].includes(e.side)) bad();
      if (e.id != null) {
        if (!/^[A-Za-z0-9_-]{1,72}$/.test(e.id) || ids.has(String(e.id))) bad();
        ids.add(String(e.id));
      }
    } else if (e.kind === 'book') {
      for (const side of [e.bids, e.asks]) {
        if (
          !Array.isArray(side) ||
          side.length > 100 ||
          !side.every((p) => Array.isArray(p) && p.length === 2 && p.every(positive))
        )
          bad();
      }
      if (
        e.bids.some((p, i) => i && p[0] >= e.bids[i - 1][0]) ||
        e.asks.some((p, i) => i && p[0] <= e.asks[i - 1][0])
      )
        bad();
      if (e.bids[0]?.[0] > e.asks[0]?.[0]) bad();
    } else if (e.kind === 'quote') {
      if (!positive(e.bid) || !positive(e.ask) || e.bid > e.ask) bad();
    } else bad();
  }
  return events;
}

export function demo() {
  const events = [],
    start = Date.parse('2026-12-18T09:15:00+05:30');
  for (let i = 0; i < 30; i++) {
    const t = start + i * 60000,
      base = 25630 + Math.round(15 * Math.sin(i / 4)) + i;
    for (let j = 0; j < 12; j++) {
      const price = base + Math.round(3 * Math.sin(j / 2 + i));
      if (j % 4 === 0) {
        const side = (sign) =>
          Array.from({ length: 5 }, (_, k) => [
            price + sign * (k + 1),
            65 * (2 + ((i + j + sign * k + 10) % 8) + (k === 2 ? 15 : 0)),
          ]);
        events.push({ t: t + j * 5000, kind: 'book', bids: side(-1), asks: side(1) });
      }
      events.push({
        t: t + j * 5000 + 100,
        kind: 'trade',
        price,
        size: 65 * (j === 6 && i % 5 === 0 ? 30 : 1 + ((i + j) % 4)),
        side: j === 11 ? 'unknown' : i % 7 === 0 ? 'buy' : (i + j) % 7 < 4 ? 'buy' : 'sell',
      });
    }
  }
  return events;
}

function band(levels) {
  if (!levels.length) return {};
  const ranked = [...levels].sort((a, b) => a.price - b.price);
  const peak = ranked.reduce((a, b) => (a.total >= b.total ? a : b));
  let lo = ranked.indexOf(peak),
    hi = lo,
    volume = peak.total;
  const limit = 0.7 * ranked.reduce((a, r) => a + r.total, 0);
  while (volume < limit && (lo > 0 || hi < ranked.length - 1)) {
    if ((ranked[lo - 1]?.total || 0) >= (ranked[hi + 1]?.total || 0)) volume += ranked[--lo].total;
    else volume += ranked[++hi].total;
  }
  return { poc: peak.price, low: ranked[lo].price, high: ranked[hi].price };
}

export function analyse(events, seconds = 60, step = 5, multiple = 3) {
  if (!positive(step) || !positive(seconds) || !positive(multiple))
    throw Error('Use positive intervals.');
  const buckets = new Map(),
    profile = new Map(),
    large = [],
    alerts = [],
    recent = [];
  let buy = 0,
    sell = 0,
    unknown = 0,
    trades = 0,
    books = 0,
    quote = null,
    previous = null,
    gaps = 0;
  const width = seconds * 1000,
    level = (x) => Number((Math.floor(x / step + 1e-8) * step).toFixed(8));
  const add = (map, price, side, size) => {
    if (!map.has(price))
      map.set(price, { price, buy: 0, sell: 0, unknown: 0, total: 0, bid: 0, ask: 0 });
    const r = map.get(price);
    r[side] += size;
    if (['buy', 'sell', 'unknown'].includes(side)) r.total += size;
  };
  for (const e of events) {
    if (previous != null && e.t - previous > 60000) gaps++;
    previous = e.t;
    const at = Math.floor(e.t / width) * width;
    if (!buckets.has(at))
      buckets.set(at, {
        at,
        cells: new Map(),
        depth: new Map(),
        delta: 0,
        n: 0,
        known: 0,
        classified: 0,
        high: -Infinity,
        low: Infinity,
      });
    const b = buckets.get(at);
    if (e.kind === 'trade') {
      const d = e.side === 'buy' ? e.size : e.side === 'sell' ? -e.size : 0;
      if (d > 0) buy += d;
      else if (d < 0) sell -= d;
      else unknown += e.size;
      b.delta += d;
      b.n++;
      b.known += Math.abs(d);
      b.classified += Number(d !== 0);
      trades++;
      b.open ??= e.price;
      b.high = Math.max(b.high, e.price);
      b.low = Math.min(b.low, e.price);
      b.close = e.price;
      add(profile, level(e.price), e.side, e.size);
      add(b.cells, level(e.price), e.side, e.size);
      if (recent.length === 20) {
        const ratio = e.size / (recent.reduce((a, n) => a + n, 0) / 20);
        if (ratio >= multiple) large.push({ ...e, ratio });
        recent.shift();
      }
      recent.push(e.size);
    } else if (e.kind === 'book') {
      books++;
      quote = e;
      b.depth.clear();
      for (const [name, side] of [
        ['bid', e.bids],
        ['ask', e.asks],
      ])
        for (const [price, size] of side) add(b.depth, level(price), name, size);
    } else quote = e;
    b.cvd = buy - sell;
  }
  const bars = [...buckets.values()];
  for (const [i, b] of bars.entries()) {
    // Require a later event before declaring a time bucket closed.
    if (i === bars.length - 1 || !b.classified) continue;
    if (b.classified >= 5 && Math.abs(b.delta) >= 0.7 * b.known && b.delta * (b.close - b.open) <= 0)
      alerts.push({
        at: b.at,
        label: b.delta > 0 ? 'Buy pressure stalled' : 'Sell pressure stalled',
        price: b.close,
      });
    const prior = bars.slice(Math.max(i - 3, 0), i);
    if (prior.length !== 3 || prior.some((r) => !r.n) || b.at - prior[0].at !== 3 * width) continue;
    const high = Math.max(...prior.map((r) => r.high)),
      low = Math.min(...prior.map((r) => r.low));
    if (b.high > high && b.close < high) alerts.push({ at: b.at, label: 'High swept', price: high });
    if (b.low < low && b.close > low) alerts.push({ at: b.at, label: 'Low swept', price: low });
  }
  const levels = [...profile.values()].sort((a, b) => b.price - a.price);
  const total = (side) => side?.reduce((a, r) => a + r[1], 0);
  const bid = total(quote?.bids),
    ask = total(quote?.asks);
  return {
    bars,
    levels,
    buy,
    sell,
    unknown,
    trades,
    books,
    large,
    alerts,
    gaps,
    quote,
    bid: quote?.bid ?? quote?.bids?.[0]?.[0],
    ask: quote?.ask ?? quote?.asks?.[0]?.[0],
    delta: buy + sell ? buy - sell : null,
    imbalance: bid + ask ? (bid - ask) / (bid + ask) : null,
    ...band(levels),
  };
}

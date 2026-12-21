import assert from 'node:assert/strict';
import { analyse, demo, validate } from '../web/tape.js';
const all = validate(demo());
let cvd = 0;
for (let i = 1; i <= all.length; i++) {
  const r = all[i - 1];
  if (r.kind === 'trade') cvd += (r.side === 'buy' ? 1 : r.side === 'sell' ? -1 : 0) * r.size;
  const a = analyse(all.slice(0, i));
  assert.equal(a.delta ?? 0, cvd);
  assert.equal(a.bars.at(-1).cvd, cvd);
  assert.equal(
    a.levels.reduce((n, l) => n + l.total, 0),
    a.buy + a.sell + a.unknown,
  );
  assert.ok(a.alerts.every((alert) => alert.at < a.bars.at(-1).at));
}
const a = analyse(all);
assert.deepEqual(
  [a.buy, a.sell, a.unknown, a.delta, a.poc, a.large.length],
  [40625, 23595, 4875, 17030, 25630, 5],
);
assert.ok(a.alerts.some((r) => r.label.includes('pressure')));
assert.ok(a.alerts.some((r) => r.label.includes('swept')));
const t = all[0].t;
const book = { kind: 'book', bids: [[100, 9]], asks: [[101, 3]], t };
const quote = { kind: 'quote', t, bid: 100, ask: 101 };
const noFills = analyse([book, book], 60, 1);
assert.equal(noFills.delta, null);
assert.equal(noFills.imbalance, 0.5);
assert.equal(noFills.bars[0].depth.get(100).bid, 9);
assert.equal(noFills.poc, undefined);
assert.equal(analyse([quote]).imbalance, null);
assert.equal(analyse([quote, { ...quote, t: t + 60001 }]).gaps, 1);
const trade = { kind: 'trade', side: 'buy', t, price: 100, size: 1 };
assert.equal(analyse([{ ...trade, side: 'unknown' }]).delta, null);
assert.equal(
  analyse(
    Array(20)
      .fill(trade)
      .concat({ ...trade, size: 3 }),
  ).large.length,
  1,
);
assert.equal(analyse([trade, { ...trade, side: 'sell' }]).delta, 0);
for (const invalid of [
  [{ ...trade, size: 0 }],
  [{ ...trade, side: 'bad' }],
  [{ ...quote, side: 'buy' }],
  [{ ...book, bids: [[103, 1]] }],
  [{ ...trade, t: t + 1 }, trade],
  [
    { ...trade, id: '9' },
    { ...trade, id: '9' },
  ],
]) {
  assert.throws(() => validate(invalid));
}
console.log(
  'PASS',
  all.length,
  'replay prefixes, buyer',
  a.buy,
  'seller',
  a.sell,
  'unknown',
  a.unknown,
  'delta',
  a.delta,
  'POC',
  a.poc,
  'large',
  a.large.length,
  'closed alerts',
  a.alerts.length,
);
console.log(
  'PASS quotes, depth replacement, missing size, gap, print threshold, ordering and duplicate checks',
);

// Run with Node 24 or Node 22 with --experimental-default-type=module.
import assert from 'node:assert/strict';
import { StrataFeed, strataInterval } from '../vendor/wickline/js/strata.js';
import { tfById } from '../vendor/wickline/js/timeframes.js';

assert.equal(strataInterval(tfById('1D'), false), '1d');
assert.equal(strataInterval(tfById('45m'), false), '15m');
assert.equal(strataInterval(tfById('2m'), true), '1m');
assert.throws(() => strataInterval(tfById('1m'), false), /5 minutes/);

const id = 'a'.repeat(32);
const t = '2026-12-17T09:15:00';
const run = {
  symbol: 'NIFTY', offset: 19800, interval: '5m', market: 'NIFTY',
  strategy: 'ema', source: 'Fixture', bars: [[t, 100, 102, 99, 101, null]],
  fills: [{t, side:'Buy', right:'CE', strike:100, price:8}],
};
globalThis.localStorage = { strataId: 'b'.repeat(32) };
globalThis.fetch = async (url, opts) => {
  assert.equal(url, '/api/run/' + id + '/wickline');
  assert.equal(opts.headers['X-Workspace'], localStorage.strataId);
  return Response.json(run);
};
const frozen = new StrataFeed('NIFTY@' + id, tfById('5m'));
const { bars, meta } = await frozen.loadInitial();
assert.equal(bars[0].utcTime, Date.parse('2026-12-17T03:45:00Z') / 1000);
assert.equal(bars[0].time - bars[0].utcTime, meta.tzOffset);
assert.equal(frozen.strataMarkers[0].time, bars[0].time);
assert.equal(frozen.strataMarkers[0].text, 'CE');
assert.equal(frozen.fillsAt.get(bars[0].time), 'Buy 100 CE @ 8');
let label;
frozen.subscribe({status: (s) => label = s});
assert.equal(label, 'Backtest');
await assert.rejects(new StrataFeed('NIFTY@' + id, tfById('1m')).loadInitial(), /5m/);
run.interval = '1m';
await assert.rejects(new StrataFeed('NIFTY@' + id, tfById('1M')).loadInitial(), /1m/);
frozen.close();

globalThis.fetch = async (url) => url === '/api/live/catalog'
  ? Response.json({instruments:[{symbol:'NIFTY',market:'NSE'}, {symbol:'BTCUSDT',market:'Crypto'}]})
  : Response.json({
    market:'NSE', interval:'5m', symbol:'NIFTY', label:'NIFTY 50', is_live:false,
    candles: [
      { t, o:100, h:102, l:99, c:101, v:50 },
      { t:'2026-12-17T09:20:00', o:101, h:105, l:100, c:103, v:25 },
    ],
  });
const live = new StrataFeed('NIFTY', tfById('10m'));
const candle = (await live.loadInitial()).bars;
assert.deepEqual(candle, [{ time: bars[0].time, utcTime: bars[0].utcTime,
  open:100, high:105, low:99, close:103, volume:75 }]);
live.subscribe({status: (s) => label = s});
assert.equal(label, 'Last session');
live.close();
console.log('PASS Strata feed, session aggregation, IST/UTC, frozen fills, timeframe validation');

globalThis.fetch = async (url) => {
  assert.match(url, /symbol=BTCUSDT&interval=1h/);
  return Response.json({
    market:'Crypto', interval:'1h', symbol:'BTCUSDT', label:'BTC/USDT', is_live:true,
    candles: [
      { t:'2026-12-17T05:30:00', o:100, h:101, l:99, c:100, v:12 },
      { t:'2026-12-17T06:30:00', o:100, h:103, l:98, c:102, v:15 },
    ],
  });
};
const crypto = new StrataFeed('BTCUSDT', tfById('2h'));
const result = await crypto.loadInitial();
assert.equal(result.meta.type, 'crypto');
assert.equal(result.bars.length, 1);
assert.equal(result.bars[0].utcTime, Date.parse('2026-12-17T00:00Z') / 1000);
assert.equal(result.bars[0].time - result.bars[0].utcTime, 19800);
assert.equal(result.bars[0].volume, 27);
crypto.subscribe({status: (s) => label = s});
assert.equal(label, 'polling');
crypto.close();
console.log('PASS crypto UTC aggregation, polling and metadata');

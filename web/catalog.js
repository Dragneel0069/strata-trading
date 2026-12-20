import { rules, parameters } from './rules.js';
const catalog = Object.fromEntries(Object.entries(rules).filter(([, v]) => v.group !== 'Order flow'));
function extra(key, name, description, param, group = 'SMC patterns') {
  catalog[key] = { name, description, group, params: param ? [param] : [] };
}
extra(
  'nr7',
  'Narrow range breakout',
  'Trade a close beyond the previous candle if it had the smallest range in the lookback. Use seven bars for NR7.',
  'nr_length',
  'Breakout',
);
extra(
  'adx',
  'ADX pullback',
  'When 14-period ADX exceeds the threshold, follow a cross back through the 10-bar EMA in the direction of the stronger directional indicator.',
  'adx_floor',
  'Trend',
);
extra(
  'squeeze',
  'Volatility squeeze',
  'Look for 20-bar Bollinger bands (2σ) inside the 20-bar Keltner channel (1.5 ATR). On release follow the five-bar price change.',
  'squeeze_bars',
  'Momentum',
);
extra(
  'sweep',
  'Sweep reversal',
  'If price pierces one side of the previous range and reclaims the level, look for a close past the opposite edge of the sweep candle within three bars.',
);
extra(
  'follow',
  'Sweep continuation',
  'After a one-sided sweep and reclaim, look for a close past the swept edge of the sweep candle within three bars.',
);
extra(
  'bos',
  'Structure retest',
  'Use swings confirmed by two bars on each side. After a break in a sequence of rising or falling swings, trade a successful retest within six bars.',
);
extra(
  'fvg',
  'Fair value gap',
  'Identify a three-bar gap with a directional middle candle. Follow a retest that closes back beyond the gap within six bars.',
);
extra(
  'block',
  'Order block retest',
  'After a confirmed swing breaks, mark the most recent opposite candle in the prior five bars. Trade a rejected retest of its range within six bars.',
);
function summary(c, k) {
  if (k === 'nr7') return 'NR' + c.nr_length;
  if (k === 'adx') return 'ADX > ' + c.adx_floor + ' · EMA 10';
  if (k === 'squeeze') return c.squeeze_bars + ' bars · 5-bar momentum';
  return catalog[k].params.length ? parameters(c, k) : 'View rule';
}

export { catalog, summary };

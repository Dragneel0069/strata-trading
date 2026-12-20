// Use the same field labels, strategy names and units across the backtester and Quant Lab.
export const quantInputs = {
  er_period: ['Lookback', 2, 250, 1],
  er_threshold: ['Minimum ratio', 0.001, 1, 'any'],
  kc_period: ['EMA & ATR period', 2, 250, 1],
  kc_width: ['Band width', 0.1, 10, 'any', 'ATR'],
  opening_minutes: ['Range minutes', 15, 120, 15],
  opening_buffer: ['Buffer', 0, 500, 'any', 'bps'],
  channel_period: ['Lookback', 2, 250, 1],
  channel_buffer: ['Buffer', 0, 500, 'any', 'bps'],
  macd_fast: ['Fast EMA', 2, 249, 1],
  macd_slow: ['Slow EMA', 3, 250, 1],
  macd_signal: ['Signal EMA', 2, 100, 1],
  atr_period: ['ATR period', 2, 250, 1],
  atr_factor: ['ATR multiplier', 0.1, 20, 'any'],
  band_period: ['Band period', 3, 250, 1],
  band_width: ['Std deviations', 0.1, 10, 'any'],
  roc_period: ['Lookback', 1, 250, 1],
  roc_percent: ['Threshold', 0.001, 100, 'any', '%'],
  regression_period: ['Lookback', 3, 250, 1],
  min_r2: ['Minimum R²', 0.001, 1, 'any'],
  vol_period: ['Volatility period', 3, 250, 1],
  cusum_limit: ['Trigger', 0.1, 50, 'any'],
  cusum_drift: ['Drift allowance', 0, 5, 'any'],
};
export const rules = {
  ema: {
    name: 'EMA crossover',
    group: 'Trend',
    params: ['fast', 'slow'],
    unit: '%',
    metric: 'EMA gap',
    description:
      'Bullish when the fast exponential average is above the slow average and bearish below it.',
  },
  macd: {
    name: 'MACD crossover',
    group: 'Trend',
    params: ['macd_fast', 'macd_slow', 'macd_signal'],
    metric: 'MACD histogram',
    description:
      'Compare the fast minus slow EMA with its signal EMA. A positive histogram is bullish and a negative histogram is bearish.',
  },
  supertrend: {
    name: 'Supertrend',
    group: 'Trend',
    params: ['atr_period', 'atr_factor'],
    metric: 'Supertrend',
    description:
      'Follow trailing bands based on Wilder’s average true range. A close above the upper band turns bullish and a close below the lower band turns bearish.',
  },
  regression: {
    name: 'Regression trend',
    group: 'Trend',
    params: ['regression_period', 'min_r2'],
    metric: 'Signed R²',
    description:
      'Fit a line to log prices. Trade the slope direction when the fit meets the R² threshold. Exit if the slope reverses without a strong opposite signal.',
  },
  efficiency: {
    name: 'Kaufman efficiency',
    group: 'Trend',
    params: ['er_period', 'er_threshold'],
    metric: 'Signed efficiency',
    description:
      'Divide net movement by the sum of absolute price changes. Follow its direction if the absolute ratio meets the minimum. Exit when direction reverses.',
  },
  keltner: {
    name: 'Keltner breakout',
    group: 'Breakout',
    params: ['kc_period', 'kc_width'],
    metric: 'Distance in ATR',
    description:
      'Follow a close outside the EMA channel. The width uses Wilder’s average true range. Exit when price returns to the center.',
  },
  orb: {
    name: 'Opening range breakout',
    group: 'Breakout',
    params: ['opening_minutes', 'opening_buffer'],
    metric: 'From opening midpoint',
    unit: '%',
    description:
      'Build the range from 09:15 IST. Trade a close beyond either boundary plus the buffer. Exit on a return to the midpoint. Requires the session open.',
  },
  channel: {
    name: 'Donchian breakout',
    group: 'Breakout',
    params: ['channel_period', 'channel_buffer'],
    metric: 'From channel midpoint',
    unit: '%',
    description:
      'Trade a close above the prior highs or below the prior lows, allowing for the buffer. The current bar is excluded from the channel. Exit at its midpoint.',
  },
  roc: {
    name: 'Rate of change',
    group: 'Momentum',
    params: ['roc_period', 'roc_percent'],
    metric: 'Rate of change',
    unit: '%',
    description:
      'Compare the percentage change over the lookback with positive and negative thresholds. Exit when momentum crosses back through zero.',
  },
  cusum: {
    name: 'CUSUM momentum',
    group: 'Momentum',
    params: ['vol_period', 'cusum_limit', 'cusum_drift'],
    metric: 'CUSUM',
    description:
      'Accumulate positive and negative log returns in units of prior volatility. The drift allowance filters small changes. Trade at either trigger and reset both sums.',
  },
  rsi: {
    name: 'RSI reversal',
    group: 'Mean reversion',
    params: ['period', 'lower', 'upper'],
    metric: 'RSI',
    description:
      'Turn bullish at or below the lower RSI level and bearish at or above the upper level. Hold between levels.',
  },
  bollinger: {
    name: 'Bollinger reversion',
    group: 'Mean reversion',
    params: ['band_period', 'band_width'],
    metric: 'Band z-score',
    description:
      'Buy the lower band and take a bearish signal at the upper band. Exit at the moving average. Bands use the population standard deviation of closes.',
  },
  delta: {
    name: 'Volume delta',
    group: 'Order flow',
    params: ['window', 'threshold'],
    metric: 'Volume delta',
    unit: '%',
    description:
      'Use aggressive buys minus sells as a percentage of volume over the lookback. Requires classified traded volume.',
  },
  book: {
    name: 'Book imbalance',
    group: 'Order flow',
    params: ['window', 'threshold'],
    metric: 'Book imbalance',
    unit: '%',
    description:
      'Use the rolling bid and ask size difference as a percentage of combined size. Requires two-sided book snapshots.',
  },
};
export const strategies = Object.fromEntries(Object.entries(rules).map(([k, r]) => [k, r.name]));
export const strategyParams = Object.fromEntries(Object.entries(rules).map(([k, r]) => [k, r.params]));
export function ruleOptions(nifty) {
  const groups = new Map();
  for (const [k, r] of Object.entries(rules)) {
    if ((!nifty && k === 'orb') || (nifty && r.group === 'Order flow')) continue;
    if (!groups.has(r.group)) groups.set(r.group, []);
    groups.get(r.group).push(`<option value="${k}">${r.name}</option>`);
  }
  return [...groups]
    .map(([title, items]) => `<optgroup label="${title}">${items.join('')}</optgroup>`)
    .join('');
}
export function parameters(c, k = c.strategy) {
  switch (k) {
    case 'efficiency':
      return `${c.er_period} bars · ER ≥ ${c.er_threshold}`;
    case 'keltner':
      return `${c.kc_period} bars · ${c.kc_width} ATR`;
    case 'ema':
      return averages('fast', 'slow');
    case 'macd':
      return averages('macd_fast', 'macd_slow', 'macd_signal');
    case 'rsi':
      return `${c.period} bars · ${c.lower} / ${c.upper}`;
    case 'orb':
      return `${c.opening_minutes} min · ${c.opening_buffer} bps`;
    case 'channel':
      return `${c.channel_period} bars · ${c.channel_buffer} bps`;
    case 'supertrend':
      return `ATR ${c.atr_period} × ${c.atr_factor}`;
    case 'bollinger':
      return `${c.band_period} bars · ${c.band_width}σ`;
    case 'regression':
      return `${c.regression_period} bars · R² ≥ ${c.min_r2}`;
    case 'roc':
      return `${c.roc_period} bars · ±${c.roc_percent}%`;
    case 'cusum':
      return `${c.vol_period} bars · ${c.cusum_limit} trigger · ${c.cusum_drift} drift`;
    default:
      return `${c.window} bars · ±${c.threshold}%`;
  }
  function averages(...keys) {
    return 'EMA ' + keys.map((key) => c[key]).join(' / ');
  }
}
export const ruleGuide = Object.values(rules)
  .map((r) => `<h3>${r.name}</h3><p>${r.description}</p>`)
  .join('');
export const usesRanges = (k) => ['orb', 'channel', 'supertrend', 'keltner'].includes(k);

import { rules } from './rules.js';
export { strategies } from './rules.js';
export const $ = (id) => document.getElementById(id);
export const icon = (name) =>
  `<svg class="icon" aria-hidden="true"><use href="/static/icons.svg#${name}"/></svg>`;
export const num = (x, d = 2, min = d) =>
  x == null ? '—' : x.toLocaleString('en-US', { maximumFractionDigits: d, minimumFractionDigits: min });
export const sign = (x) => (x < 0 ? '−' : x > 0 ? '+' : '');
export const pct = (x, signed = true) =>
  x == null ? '—' : (signed ? sign(x) : x < 0 ? '−' : '') + num(Math.abs(x)) + '%';
export const cls = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : '');
export const currency = (c) =>
  ['NIFTY', 'NSE'].includes(c.market)
    ? '₹'
    : c.market === 'Crypto' && c.symbol.endsWith('USDT')
      ? '₮'
      : '$';
export const money = (c, v, signed = false, d = 2) =>
  (signed ? sign(v) : v < 0 ? '−' : '') + currency(c) + num(Math.abs(v), d);
export const price = (c, v) => money(c, v, false, c.market === 'Forex' ? 5 : v < 1 ? 6 : 2);
export const when = (t) =>
  new Date(t.slice(0, 10) + 'T00:00:00Z').toLocaleDateString('en-GB', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  }) + (t.length > 10 && !t.endsWith('T00:00:00') ? ' ' + t.slice(11, 23) : '');
export const intervals = {
  '1d': '1 day',
  '1h': '1 hour',
  '15m': '15 min',
  '5m': '5 min',
  '1m': '1 min',
  tick: 'Snapshot',
};

let current,
  kind = 'equity',
  compare = true,
  focus = 0,
  priceStyle = 'candles',
  ind = { ema: true, sma20: false, bb: false, rsi: true },
  viewStart = 0,
  viewEnd = 0,
  dragging = false,
  dragX = 0,
  dragStartIdx = 0;

const green = '#009a78',
  red = '#df5363',
  gray = '#a1adbe',
  blue = '#2563eb',
  amber = '#d97706',
  violet = '#7c3aed';

function minmax(items) {
  let lo = Infinity,
    hi = -Infinity;
  for (const v of items) {
    if (v == null || Number.isNaN(v)) continue;
    lo = Math.min(v, lo);
    hi = Math.max(v, hi);
  }
  return lo === Infinity ? [0, 1] : [lo, hi];
}

function calcEMA(values, period) {
  const out = new Array(values.length).fill(null);
  if (values.length < period) return out;
  // Seed from the first observation, like NautilusTrader.
  let ema = values[0];
  const k = 2 / (period + 1);
  for (let i = 0; i < values.length; i++) {
    ema = (values[i] - ema) * k + ema;
    if (i >= period - 1) out[i] = ema;
  }
  return out;
}

function calcSMA(values, period) {
  const out = new Array(values.length).fill(null);
  let sum = 0;
  for (let i = 0; i < values.length; i++) {
    sum += values[i];
    if (i >= period) sum -= values[i - period];
    if (i >= period - 1) out[i] = sum / period;
  }
  return out;
}

function calcBollinger(values, period = 20, mult = 2) {
  const mid = calcSMA(values, period);
  const upper = new Array(values.length).fill(null);
  const lower = new Array(values.length).fill(null);
  for (let i = period - 1; i < values.length; i++) {
    const m = mid[i];
    let variance = 0;
    for (let j = i - period + 1; j <= i; j++) {
      const d = values[j] - m;
      variance += d * d;
    }
    const sd = Math.sqrt(variance / period);
    upper[i] = m + mult * sd;
    lower[i] = m - mult * sd;
  }
  return { mid, upper, lower };
}

function calcRSI(values, period = 14) {
  const out = new Array(values.length).fill(null);
  if (values.length <= period) return out;
  let gains = 0,
    losses = 0;
  for (let i = 1; i <= period; i++) {
    const diff = values[i] - values[i - 1];
    if (diff >= 0) gains += diff;
    else losses -= diff;
  }
  let avgG = gains / period;
  let avgL = losses / period;
  out[period] = avgL === 0 ? 100 : 100 - 100 / (1 + avgG / avgL);
  for (let i = period + 1; i < values.length; i++) {
    const diff = values[i] - values[i - 1];
    const g = diff > 0 ? diff : 0;
    const l = diff < 0 ? -diff : 0;
    avgG = (avgG * (period - 1) + g) / period;
    avgL = (avgL * (period - 1) + l) / period;
    out[i] = avgL === 0 ? 100 : 100 - 100 / (1 + avgG / avgL);
  }
  return out;
}

function resetTip() {
  $('tip').hidden = true;
  if ($('cursor')) $('cursor').style.display = 'none';
  if ($('cursorH')) $('cursorH').style.display = 'none';
  if ($('cursorTag')) $('cursorTag').style.display = 'none';
}

function syncToolbar() {
  const isPrice = kind === 'price';
  const tb = $('techToolbar');
  const plotEl = $('plot');
  if (tb) tb.hidden = !isPrice;
  if (plotEl) {
    plotEl.classList.toggle('tech-mode', isPrice);
    plotEl.classList.toggle('with-rsi', isPrice && ind.rsi);
  }
}

function clampView(total) {
  if (total <= 0) return [0, 0];
  if (viewEnd <= 0 || viewEnd > total) viewEnd = total;
  const minSpan = Math.min(total, 15);
  if (viewStart < 0) viewStart = 0;
  if (viewEnd - viewStart < minSpan) viewStart = Math.max(0, viewEnd - minSpan);
  if (viewEnd > total) {
    viewEnd = total;
    viewStart = Math.max(0, total - minSpan);
  }
  return [viewStart, viewEnd];
}

function plot() {
  resetTip();
  syncToolbar();
  if (!current?.curve.length || $('results').hidden) return;
  const { config: c, curve } = current,
    chart = $('chart'),
    w = chart.clientWidth,
    h = chart.clientHeight;
  if (w < 100 || h < 100) return;

  const isDD = kind === 'dd',
    isPrice = kind === 'price',
    nifty = c.market === 'NIFTY',
    comparison = nifty ? 'NIFTY 50 baseline' : 'Buy &amp; hold';

  // Full indicator series computed over entire history so values stay accurate when zoomed.
  const allCloses = curve.map((r) => r[7]);
  const ema5All = isPrice && ind.ema ? calcEMA(allCloses, 5) : null;
  const ema13All = isPrice && ind.ema ? calcEMA(allCloses, 13) : null;
  const sma20All = isPrice && ind.sma20 ? calcSMA(allCloses, 20) : null;
  const bbAll = isPrice && ind.bb ? calcBollinger(allCloses, 20, 2) : null;
  const rsiAll = isPrice && ind.rsi ? calcRSI(allCloses, 14) : null;

  let startIdx = 0,
    endIdx = curve.length;
  if (isPrice) {
    [startIdx, endIdx] = clampView(curve.length);
  } else if (focus) {
    startIdx = Math.max(0, curve.length - focus);
  }
  // A manual pan or zoom need not match any of the trailing range presets.
  for (const button of $('range').querySelectorAll('[data-n]')) {
    const span = Number(button.dataset.n) || curve.length;
    button.classList.toggle('active', endIdx === curve.length && startIdx === curve.length - span);
  }
  const hasOHLC = !nifty || curve.every((r) => r[4] != null && r[5] != null && r[6] != null);
  const candlesButton = document.querySelector('[data-style="candles"]');
  candlesButton.disabled = !hasOHLC;
  const candle = isPrice && hasOHLC && priceStyle === 'candles';
  candlesButton.classList.toggle('active', candle);
  document.querySelector('[data-style="line"]').classList.toggle('active', !candle);
  const rows = curve.slice(startIdx, endIdx);
  const ema5 = ema5All ? ema5All.slice(startIdx, endIdx) : null;
  const ema13 = ema13All ? ema13All.slice(startIdx, endIdx) : null;
  const sma20 = sma20All ? sma20All.slice(startIdx, endIdx) : null;
  const bbU = bbAll ? bbAll.upper.slice(startIdx, endIdx) : null;
  const bbL = bbAll ? bbAll.lower.slice(startIdx, endIdx) : null;
  const bbM = bbAll ? bbAll.mid.slice(startIdx, endIdx) : null;
  const rsi = rsiAll ? rsiAll.slice(startIdx, endIdx) : null;

  const ix = isDD ? 3 : isPrice ? 7 : 1,
    n = rows.length,
    last = rows.at(-1);
  const color = isDD ? red : green;
  const benchmark = kind === 'equity' && compare;

  let rangeVals;
  if (isPrice) {
    rangeVals = rows.flatMap((r) => [r[5] ?? r[7], r[6] ?? r[7]]);
    if (bbU) rangeVals = rangeVals.concat(bbU, bbL);
    if (ema5) rangeVals = rangeVals.concat(ema5, ema13);
    if (sma20) rangeVals = rangeVals.concat(sma20);
  } else {
    const series = rows.map((r) => r[ix]);
    rangeVals = benchmark ? series.concat(rows.map((r) => r[2])) : series;
  }
  const [bottom, top] = minmax(rangeVals);

  const legendItems = [];
  if (kind === 'equity') {
    legendItems.push(
      `<span class="legenditem"><i class="swatch"></i>Strategy <strong>${money(c, last[1])}</strong></span>`,
      `<button class="legenditem ${compare ? '' : 'off'}" id="bench" aria-pressed="${compare}" title="Toggle comparison"><i class="swatch gray"></i>${comparison} <strong>${money(c, last[2])}</strong></button>`,
    );
  } else if (isDD) {
    legendItems.push(
      `<span class="legenditem"><i class="swatch red"></i>Drawdown <strong>${pct(last[3])}</strong></span>`,
    );
  } else {
    legendItems.push(
      `<span class="legenditem"><i class="swatch"></i>${nifty ? 'NIFTY 50' : c.symbol} <strong>${nifty ? num(last[7]) : price(c, last[7])}</strong></span>`,
      `<span class="legenditem">${n} / ${curve.length} bars · ${intervals[c.interval]}</span>`,
    );
    if (!hasOHLC) legendItems.push('<span class="legenditem">Line only · incomplete OHLC</span>');
    if (ind.ema && ema5.at(-1) != null) {
      legendItems.push(
        `<span class="legenditem"><i class="swatch" style="background:${blue};height:3px"></i>EMA5 <strong>${num(ema5.at(-1))}</strong></span>`,
        `<span class="legenditem"><i class="swatch" style="background:${amber};height:3px"></i>EMA13 <strong>${num(ema13.at(-1))}</strong></span>`,
      );
    }
    if (ind.sma20 && sma20.at(-1) != null) {
      legendItems.push(
        `<span class="legenditem"><i class="swatch" style="background:${violet};height:3px"></i>SMA20 <strong>${num(sma20.at(-1))}</strong></span>`,
      );
    }
    if (ind.bb) {
      legendItems.push(`<span class="legenditem"><i class="swatch" style="background:#94a3b866"></i>BB(20,2)</span>`);
    }
    if (ind.rsi && rsi.at(-1) != null) {
      legendItems.push(
        `<span class="legenditem">RSI(14) <strong>${num(rsi.at(-1), 1)}</strong></span>`,
      );
    }
  }
  $('legend').innerHTML = legendItems.join('');
  if ($('bench'))
    $('bench').onclick = () => {
      compare = !compare;
      plot();
    };

  const diff = top - bottom || Math.abs(top) * 0.02 || 1;
  const padding = diff * 0.09;
  const low = bottom - padding - (top === bottom ? diff * 0.4 : 0),
    high = isDD ? 0 : top + padding + (top === bottom ? diff * 0.4 : 0);
  const raw = (high - low) / 5;
  const base = 10 ** Math.floor(Math.log10(raw));
  const stride = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((v) => v * base).find((v) => v >= raw) || raw;
  const digits = Math.max(0, Math.min(9, -Math.floor(Math.log10(stride)) + 1));
  const fmt = (v) =>
    isDD ? num(v, digits, 0) + '%' : (isPrice && nifty ? '' : currency(c)) + num(v, digits, 0);

  const lastLabel = isPrice ? (nifty ? num(last[7]) : num(last[7], digits)) : '';
  const l = 6,
    t = 14,
    rsiPaneH = isPrice && ind.rsi ? 92 : 0,
    axisH = 26,
    b = h - axisH - rsiPaneH - (rsiPaneH ? 14 : 0),
    right = w - Math.max(68, lastLabel.length * 7.2 + 18, fmt(high).length * 6.8 + 14, fmt(low).length * 6.8 + 14);

  const x = (i) => l + (candle || n === 1 ? (i + 0.5) / n : i / (n - 1)) * (right - l);
  const y = (v) => b - ((b - t) * (v - low)) / (high - low || 1);
  const line = (x1, y1, x2, y2, stroke, more = '') =>
    `<line x1="${x1}" x2="${x2}" y1="${y1}" y2="${y2}" stroke="${stroke}" ${more}/>`;

  let svg = `<defs><linearGradient id="wash" x1="0" y1="${isDD ? 1 : 0}" x2="0" y2="${isDD ? 0 : 1}"><stop stop-color="${color}" stop-opacity=".22"/><stop offset="1" stop-color="${color}" stop-opacity=".015"/></linearGradient></defs>`;

  // Grid lines & right price axis
  for (let tick = 0; tick < 10; tick++) {
    const k = Math.ceil(low / stride) + tick;
    if (k > Math.floor(high / stride)) break;
    const v = k * stride,
      yy = y(v);
    if (yy < t - 2 || yy > b + 2) continue;
    svg +=
      line(l, yy, right, yy, '#e2e8ed', 'stroke-dasharray="4 4"') +
      `<text x="${right + 10}" y="${yy + 4}">${fmt(v)}</text>`;
  }

  // Bollinger shaded band behind candles
  if (isPrice && ind.bb && bbU && bbL) {
    const topPts = [];
    const botPts = [];
    for (let i = 0; i < n; i++) {
      if (bbU[i] == null || bbL[i] == null) continue;
      topPts.push(`${x(i).toFixed(1)},${y(bbU[i]).toFixed(1)}`);
      botPts.unshift(`${x(i).toFixed(1)},${y(bbL[i]).toFixed(1)}`);
    }
    if (topPts.length > 1) {
      svg += `<polygon points="${topPts.concat(botPts).join(' ')}" fill="#94a3b822"/>`;
      svg += `<path d="M${topPts.join(' L')}" stroke="#64748b88" stroke-width="1" fill="none"/>`;
      svg += `<path d="M${botPts.slice().reverse().join(' L')}" stroke="#64748b88" stroke-width="1" fill="none"/>`;
      svg += overlayPath(bbM, '#64748b88', 1, 'stroke-dasharray="3 3"');
    }
  }

  function overlayPath(arr, stroke, width = 1.6, extra = '') {
    let d = '';
    let started = false;
    for (let i = 0; i < arr.length; i++) {
      if (arr[i] == null) continue;
      d += (started ? ' L' : 'M') + `${x(i).toFixed(1)},${y(arr[i]).toFixed(1)}`;
      started = true;
    }
    return d ? `<path d="${d}" stroke="${stroke}" stroke-width="${width}" fill="none" stroke-linejoin="round" ${extra}/>` : '';
  }

  function path(col) {
    const step = Math.max(1, Math.floor(n / (right - l))),
      output = [];
    for (let s = 0; s < n; s += step) {
      let a = s,
        z = s;
      for (let i = s + 1; i < Math.min(n, s + step); i++) {
        if (rows[i][col] < rows[a][col]) a = i;
        if (rows[i][col] > rows[z][col]) z = i;
      }
      const points =
        step === 1 ? [s] : [s, Math.min(a, z), Math.max(a, z), Math.min(s + step - 1, n - 1)];
      for (const i of points) output.push(x(i).toFixed(2) + ',' + y(rows[i][col]).toFixed(2));
    }
    return 'M' + output.join(' L');
  }

  // Price candles or area/line series
  if (candle) {
    const width = Math.max(1.2, Math.min(13, ((right - l) / n) * 0.68));
    for (let i = 0; i < n; i++) {
      const r = rows[i];
      const up = r[7] >= r[4];
      const col = up ? green : red;
      const cx = x(i);
      const yTop = y(Math.max(r[4], r[7]));
      const yBot = y(Math.min(r[4], r[7]));
      svg +=
        line(cx, y(r[5]), cx, y(r[6]), col, 'stroke-width="1"') +
        `<rect x="${(cx - width / 2).toFixed(2)}" width="${width.toFixed(2)}" y="${yTop.toFixed(2)}" height="${Math.max(1.1, yBot - yTop).toFixed(2)}" fill="${col}"/>`;
    }
  } else {
    const route = path(ix);
    svg += `<path d="${route} L${x(n - 1)},${isDD ? t : b} L${x(0)},${isDD ? t : b}Z" fill="url(#wash)"/>`;
    if (benchmark)
      svg += `<path d="${path(2)}" stroke="${gray}" stroke-width="1.7" fill="none" stroke-dasharray="5 5" stroke-linecap="round"/>`;
    svg += `<path d="${route}" stroke="${color}" stroke-width="2.2" fill="none" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${x(n - 1)}" cy="${y(last[ix])}" r="4" fill="${color}" stroke="white" stroke-width="1.5"/>`;
  }

  // Moving average overlays on top of candles
  if (isPrice && ind.ema && ema5 && ema13) {
    svg += overlayPath(ema5, blue, 1.55);
    svg += overlayPath(ema13, amber, 1.55);
  }
  if (isPrice && ind.sma20 && sma20) {
    svg += overlayPath(sma20, violet, 1.5, 'stroke-dasharray="4 3"');
  }

  // Last price dashed marker on price chart
  if (isPrice) {
    const ly = y(last[7]);
    svg += line(l, ly, right, ly, '#18243355', 'stroke-dasharray="3 3"');
    svg += `<rect x="${right + 2}" y="${ly - 9}" width="${Math.max(46, w - right - 4)}" height="18" rx="4" fill="#182433"/>`;
    svg += `<text x="${right + 8}" y="${ly + 4}" style="fill:#fff;font-weight:600">${lastLabel}</text>`;
  }

  // Trade entry/exit markers
  if (isPrice) {
    const byTime = new Map(rows.map((r, i) => [r[0], i]));
    for (const event of current.events) {
      const i = byTime.get(event.t);
      if (i == null || event.side === 'Skip') continue;
      const buy = event.side === 'Buy';
      if (nifty) {
        if (buy) {
          const call = event.right === 'CE';
          const yy = y(rows[i][call ? 6 : 5] ?? rows[i][7]) + (call ? 8 : -8);
          svg += `<path d="M0 0l-5.5 9h11Z" transform="translate(${x(i)} ${yy}) rotate(${call ? 0 : 180})" fill="${call ? green : '#7653c4'}" stroke="white" stroke-width="1"/>`;
        } else {
          svg += `<circle cx="${x(i)}" cy="${y(rows[i][7])}" r="3.6" fill="#475569" stroke="white" stroke-width="1"/>`;
        }
        continue;
      }
      const cy = y(rows[i][candle ? (buy ? 6 : 5) : 7]) + (buy ? 8 : -8);
      svg += `<path d="M0 0l-5 8h10Z" transform="translate(${x(i)} ${cy}) rotate(${buy ? 0 : 180})" fill="${buy ? green : red}" stroke="white" stroke-width="1"/>`;
    }
    $('legend').insertAdjacentHTML(
      'beforeend',
      nifty
        ? '<span class="legenditem"><span class="pos">▲ CE</span> <span style="color:#7653c4">▼ PE</span> ● Exit</span>'
        : '<span class="legenditem"><span class="pos">▲ Buy</span> <span class="neg">▼ Sell</span></span>',
    );
  }

  // RSI(14) oscillator sub-pane
  if (rsiPaneH && rsi) {
    const rt = b + 14;
    const rb = h - axisH;
    const ry = (v) => rb - ((rb - rt) * v) / 100;
    svg += `<rect x="${l}" y="${rt}" width="${right - l}" height="${rb - rt}" fill="#f8fafc" stroke="#e2e8ed"/>`;
    svg += line(l, ry(70), right, ry(70), '#df536355', 'stroke-dasharray="3 3"');
    svg += line(l, ry(50), right, ry(50), '#cbd5e1', 'stroke-dasharray="2 3"');
    svg += line(l, ry(30), right, ry(30), '#009a7855', 'stroke-dasharray="3 3"');
    svg += `<text x="${right + 10}" y="${ry(70) + 3}" style="font-size:10px">70</text>`;
    svg += `<text x="${right + 10}" y="${ry(30) + 3}" style="font-size:10px">30</text>`;
    svg += `<text x="${l + 6}" y="${rt + 12}" style="font-size:10px;fill:#6d7889;font-weight:600">RSI (14)</text>`;
    let rd = '';
    let started = false;
    for (let i = 0; i < n; i++) {
      if (rsi[i] == null) continue;
      rd += (started ? ' L' : 'M') + `${x(i).toFixed(1)},${ry(rsi[i]).toFixed(1)}`;
      started = true;
    }
    if (rd) svg += `<path d="${rd}" stroke="${violet}" stroke-width="1.5" fill="none"/>`;
  }

  // Bottom time axis
  const dates = rows.map((r) => r[0]);
  const months = [0];
  for (let i = 1; i < n; i++) if (dates[i].slice(0, 7) !== dates[i - 1].slice(0, 7)) months.push(i);
  const intraday = dates[0].slice(0, 10) === dates.at(-1).slice(0, 10);
  const maxLabels = Math.max(2, Math.floor((right - l) / (intraday ? 88 : 58)));
  const byMonth = months.length >= 4;
  const count = Math.min(maxLabels, n);
  const marks = byMonth
    ? months.filter((_, i) => i % Math.ceil(months.length / maxLabels) === 0)
    : Array.from({ length: count }, (_, i) => Math.round((i * (n - 1)) / (count - 1 || 1)));
  let prev = -100;
  for (const i of marks) {
    const d = dates[i];
    const month = when(d).slice(3, 6);
    const label = byMonth
      ? month + (months.length > 12 ? ' ’' + d.slice(2, 4) : '')
      : intraday
        ? d.slice(11, 19) || month
        : when(d).slice(0, 6);
    if (x(i) - prev < (intraday ? 80 : 46)) continue;
    svg += `<text text-anchor="${x(i) < l + 24 ? 'start' : x(i) > right - 18 ? 'end' : 'middle'}" x="${x(i)}" y="${h - 6}">${label}</text>`;
    prev = x(i);
  }

  // Crosshair (vertical + horizontal + value tag)
  svg += line(l, 0, right, 0, '#76869966', 'id="cursorH" style="display:none" stroke-dasharray="3 3"');
  svg += `<g id="cursor" style="display:none">${line(0, t, 0, rsiPaneH ? h - axisH : b, '#768699', 'stroke-dasharray="3 3"')}<circle cx="0" r="4" stroke="#fff" stroke-width="1.8" fill="${color}"/></g>`;
  svg += `<g id="cursorTag" style="display:none"><rect x="${right + 2}" y="-9" width="${Math.max(46, w - right - 4)}" height="18" rx="4" fill="#475569"/><text x="${right + 8}" y="4" style="fill:#fff;font-size:11px;font-weight:600"></text></g>`;
  chart.innerHTML = svg;

  // Interactive hover crosshair + drag pan + wheel zoom
  chart.onpointerleave = () => {
    dragging = false;
    resetTip();
  };
  chart.onpointerdown = (e) => {
    if (!isPrice) return;
    dragging = true;
    dragX = e.clientX;
    dragStartIdx = startIdx;
    chart.setPointerCapture?.(e.pointerId);
  };
  chart.onpointerup = () => {
    dragging = false;
  };
  chart.onpointermove = (e) => {
    if (dragging && isPrice) {
      const span = endIdx - startIdx;
      const dx = e.clientX - dragX;
      const barShift = Math.round((-dx / (right - l)) * span);
      let ns = Math.max(0, Math.min(curve.length - span, dragStartIdx + barShift));
      viewStart = ns;
      viewEnd = ns + span;
      plot();
      return;
    }
    const px = e.clientX - chart.getBoundingClientRect().left;
    const i = Math.max(
      0,
      Math.min(n - 1, Math.round(((px - l) / (right - l)) * (candle ? n : n - 1) - (candle ? 0.5 : 0))),
    );
    const r = rows[i],
      cy = y(r[ix]),
      tip = $('tip');
    $('cursor').style.display = '';
    $('cursor').setAttribute('transform', 'translate(' + x(i) + ' 0)');
    $('cursor').lastChild.setAttribute('cy', cy);
    $('cursorH').style.display = '';
    $('cursorH').setAttribute('y1', cy);
    $('cursorH').setAttribute('y2', cy);
    $('cursorTag').style.display = '';
    $('cursorTag').setAttribute('transform', 'translate(0 ' + cy + ')');
    $('cursorTag').lastChild.textContent = isDD ? pct(r[3]) : num(r[ix], digits, 0);

    let html = `<b>${when(r[0])}</b><br>`;
    if (isDD) {
      html += 'Drawdown ' + pct(r[3]);
    } else if (isPrice && nifty) {
      html +=
        `O ${num(r[4])} · H ${num(r[5])}<br>L ${num(r[6])} · C ${num(r[7])}` +
        `<br>Strike ${num(r[9], 0)} · CE ${r[10] ? price(c, r[10]) : '—'} · PE ${r[11] ? price(c, r[11]) : '—'}`;
    } else if (isPrice) {
      html += `O ${price(c, r[4])} · H ${price(c, r[5])}<br>L ${price(c, r[6])} · C ${price(c, r[7])}`;
    } else {
      html += 'Strategy ' + money(c, r[1]) + (benchmark ? '<br>' + comparison + ' ' + money(c, r[2]) : '');
    }
    if (isPrice && ind.ema && ema5[i] != null) {
      html += `<br>EMA5 ${num(ema5[i], digits)} · EMA13 ${num(ema13[i], digits)}`;
    }
    if (isPrice && ind.sma20 && sma20[i] != null) {
      html += `<br>SMA20 ${num(sma20[i], digits)}`;
    }
    if (isPrice && ind.rsi && rsi[i] != null) {
      html += `<br>RSI(14) ${num(rsi[i], 1)}`;
    }
    if (r[8] != null) {
      html +=
        '<br>' +
        rules[c.strategy].metric +
        ' ' +
        num(r[8], c.strategy === 'macd' && c.market === 'Forex' ? 6 : 3, 2) +
        (rules[c.strategy].unit || '');
    }
    tip.innerHTML = html;
    tip.hidden = false;
    tip.style.left =
      Math.min(
        w - tip.offsetWidth,
        Math.max(0, x(i) + 18 + tip.offsetWidth < w ? x(i) + 18 : x(i) - tip.offsetWidth - 16),
      ) + 'px';
    tip.style.top = '12px';
  };

  chart.onwheel = (e) => {
    if (!isPrice || curve.length <= 15) return;
    e.preventDefault();
    const span = endIdx - startIdx;
    const factor = e.deltaY < 0 ? 0.78 : 1.28;
    const newSpan = Math.max(15, Math.min(curve.length, Math.round(span * factor)));
    const rect = chart.getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (e.clientX - rect.left - l) / (right - l)));
    const anchor = startIdx + frac * span;
    viewStart = Math.round(anchor - frac * newSpan);
    viewEnd = viewStart + newSpan;
    if (viewStart < 0) {
      viewStart = 0;
      viewEnd = newSpan;
    }
    if (viewEnd > curve.length) {
      viewEnd = curve.length;
      viewStart = Math.max(0, curve.length - newSpan);
    }
    plot();
  };
}

function zoomBy(factor) {
  if (!current?.curve.length) return;
  const total = current.curve.length;
  const [s, e] = clampView(total);
  const span = e - s;
  const newSpan = Math.max(15, Math.min(total, Math.round(span * factor)));
  const mid = (s + e) / 2;
  viewStart = Math.max(0, Math.round(mid - newSpan / 2));
  viewEnd = Math.min(total, viewStart + newSpan);
  viewStart = Math.max(0, viewEnd - newSpan);
  plot();
}

export function renderChart(data, reset = false) {
  current = data;
  if (reset) {
    focus = 0;
    viewStart = 0;
    viewEnd = data.curve.length;
  } else if (focus) {
    viewStart = Math.max(0, data.curve.length - focus);
    viewEnd = data.curve.length;
  }
  const ranges = [30, 90, 180].filter((n) => n < data.curve.length);
  $('range').innerHTML = [...ranges, 0]
    .map(
      (n) =>
        `<button title="${n ? 'Last ' + n + ' observations' : 'Entire period'}" data-n="${n}" class="${focus === n ? 'active' : ''}">${n ? n + (data.config.interval === 'tick' ? ' quotes' : ' bars') : 'All'}</button>`,
    )
    .join('');
  $('range').onclick = (e) => {
    if (e.target.dataset.n != null) {
      focus = +e.target.dataset.n;
      viewStart = focus ? Math.max(0, current.curve.length - focus) : 0;
      viewEnd = current.curve.length;
      renderChart(current);
    }
  };
  plot();
}

$('tabs').onclick = (e) => {
  const button = e.target.closest('[data-chart]');
  if (!button) return;
  kind = button.dataset.chart;
  for (const item of $('tabs').children) item.classList.toggle('active', item === button);
  plot();
};

if ($('techToolbar')) {
  $('techToolbar').onclick = (e) => {
    const styleBtn = e.target.closest('[data-style]');
    if (styleBtn) {
      priceStyle = styleBtn.dataset.style;
      plot();
      return;
    }
    const indBtn = e.target.closest('[data-ind]');
    if (indBtn) {
      const k = indBtn.dataset.ind;
      ind[k] = !ind[k];
      indBtn.classList.toggle('active', ind[k]);
      plot();
    }
  };
}
if ($('zoomIn')) $('zoomIn').onclick = () => zoomBy(0.7);
if ($('zoomOut')) $('zoomOut').onclick = () => zoomBy(1.4);
if ($('zoomReset'))
  $('zoomReset').onclick = () => {
    focus = 0;
    viewStart = 0;
    viewEnd = current?.curve.length || 0;
    renderChart(current);
  };

new ResizeObserver(plot).observe($('plot'));

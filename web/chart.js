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
  focus = 0;
const green = '#009a78',
  red = '#df5363',
  gray = '#a1adbe';
function minmax(items) {
  let lo = Infinity,
    hi = -Infinity;
  for (const v of items) {
    lo = Math.min(v, lo);
    hi = Math.max(v, hi);
  }
  return [lo, hi];
}
function resetTip() {
  $('tip').hidden = true;
  if ($('cursor')) $('cursor').style.display = 'none';
}
function plot() {
  resetTip();
  if (!current?.curve.length || $('results').hidden) return;
  const { config: c, curve } = current,
    chart = $('chart'),
    w = chart.clientWidth,
    h = chart.clientHeight;
  if (w < 100) return;
  const nifty = c.market === 'NIFTY';
  const comparison = nifty ? 'NIFTY 50 baseline' : 'Buy &amp; hold';
  const rows = focus ? curve.slice(-focus) : curve;
  const isDD = kind === 'dd',
    isPrice = kind === 'price',
    ix = isDD ? 3 : isPrice ? 7 : 1,
    n = rows.length,
    last = rows.at(-1);
  const color = isDD ? red : green;
  const benchmark = kind === 'equity' && compare;
  const series = rows.map((r) => r[ix]);
  const [bottom, top] = minmax(
    isPrice
      ? rows.flatMap((r) => [r[5], r[6]])
      : benchmark
        ? series.concat(rows.map((r) => r[2]))
        : series,
  );
  const labels =
    kind === 'equity'
      ? `<span class="legenditem"><i class="swatch"></i>Strategy <strong>${money(c, last[1])}</strong></span><button class="legenditem ${compare ? '' : 'off'}" id="bench" aria-pressed="${compare}" title="Toggle comparison"><i class="swatch gray"></i>${comparison} <strong>${money(c, last[2])}</strong></button>`
      : isDD
        ? `<span class="legenditem"><i class="swatch red"></i>Drawdown <strong>${pct(last[3])}</strong></span>`
        : `<span class="legenditem"><i class="swatch"></i>${nifty ? 'NIFTY 50' : c.symbol} <strong>${nifty ? num(last[7]) : price(c, last[7])}</strong></span><span class="legenditem">${nifty ? 'IST' : n > 220 ? 'Close price' : 'OHLC'} · ${intervals[c.interval]}</span>`;
  $('legend').innerHTML = labels;
  if ($('bench'))
    $('bench').onclick = () => {
      compare = !compare;
      plot();
    };
  const diff = top - bottom || Math.abs(top) * 0.02 || 1;
  const padding = diff * 0.11;
  const low = bottom - padding - (top === bottom ? diff * 0.4 : 0),
    high = isDD ? 0 : top + padding + (top === bottom ? diff * 0.4 : 0);
  const raw = (high - low) / 5;
  const base = 10 ** Math.floor(Math.log10(raw));
  const stride = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].map((v) => v * base).find((v) => v >= raw) || raw;
  const digits = Math.max(0, Math.min(9, -Math.floor(Math.log10(stride)) + 1));
  const fmt = (v) =>
    isDD ? num(v, digits, 0) + '%' : (isPrice && nifty ? '' : currency(c)) + num(v, digits, 0);
  const l = 6,
    t = 15,
    b = h - 29,
    right = w - Math.max(48, fmt(high).length * 6.8 + 12, fmt(low).length * 6.8 + 12);
  const candle = isPrice && !nifty && n <= 220;
  const x = (i) => l + (candle || n === 1 ? (i + 0.5) / n : i / (n - 1)) * (right - l);
  const y = (v) => b - ((b - t) * (v - low)) / (high - low || 1);
  const line = (x1, y1, x2, y2, stroke, more = '') =>
    `<line x1="${x1}" x2="${x2}" y1="${y1}" y2="${y2}" stroke="${stroke}" ${more}/>`;
  let svg = `<defs><linearGradient id="wash" x1="0" y1="${isDD ? 1 : 0}" x2="0" y2="${isDD ? 0 : 1}"><stop stop-color="${color}" stop-opacity=".23"/><stop offset="1" stop-color="${color}" stop-opacity=".015"/></linearGradient></defs>`;
  for (let tick = 0; tick < 10; tick++) {
    const k = Math.ceil(low / stride) + tick;
    if (k > Math.floor(high / stride)) break;
    const v = k * stride,
      yy = y(v);
    svg +=
      line(l, yy, right, yy, '#e2e8ed', 'stroke-dasharray="4 4"') +
      `<text x="${right + 11}" y="${yy + 4}">${fmt(v)}</text>`;
  }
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
    const d = dates[i],
      same = intraday;
    const month = when(d).slice(3, 6);
    const label = byMonth
      ? month + (months.length > 12 ? ' ’' + d.slice(2, 4) : '')
      : same
        ? d.slice(11, 19) || month
        : when(d).slice(0, 6);
    if (x(i) - prev < (intraday ? 80 : 46)) continue;
    svg += `<text text-anchor="${x(i) < l + 24 ? 'start' : x(i) > right - 18 ? 'end' : 'middle'}" x="${x(i)}" y="${h - 4}">${label}</text>`;
    prev = x(i);
  }
  function path(col) {
    // Retain local minima and maxima in time order when more than two points occupy a pixel.
    const step = Math.max(1, Math.floor(n / (right - l))),
      output = [];
    for (let start = 0; start < n; start += step) {
      let a = start,
        z = start;
      for (let i = start + 1; i < Math.min(n, start + step); i++) {
        if (rows[i][col] < rows[a][col]) a = i;
        if (rows[i][col] > rows[z][col]) z = i;
      }
      const points =
        step === 1 ? [start] : [start, Math.min(a, z), Math.max(a, z), Math.min(start + step - 1, n - 1)];
      for (const i of points) output.push(x(i).toFixed(2) + ',' + y(rows[i][col]).toFixed(2));
    }
    return 'M' + output.join(' L');
  }
  if (candle) {
    const width = Math.max(1, ((right - l) / n) * 0.64);
    rows.forEach((r, i) => {
      const col = r[7] >= r[4] ? green : red;
      svg +=
        line(x(i), y(r[5]), x(i), y(r[6]), col) +
        `<rect x="${x(i) - width / 2}" width="${width}" y="${y(Math.max(r[4], r[7]))}" height="${Math.max(1, Math.abs(y(r[7]) - y(r[4])))}" fill="${col}"/>`;
    });
  } else {
    const route = path(ix);
    svg += `<path d="${route} L${x(n - 1)},${isDD ? t : b} L${x(0)},${isDD ? t : b}Z" fill="url(#wash)"/>`;
    if (benchmark)
      svg += `<path d="${path(2)}" stroke="${gray}" stroke-width="1.7" fill="none" stroke-dasharray="5 5" stroke-linecap="round"/>`;
    svg += `<path d="${route}" stroke="${color}" stroke-width="2.35" fill="none" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${x(n - 1)}" cy="${y(last[ix])}" r="4.2" fill="${color}" stroke="white" stroke-width="1.6"/>`;
  }
  if (isPrice) {
    const byTime = new Map(rows.map((r, i) => [r[0], i]));
    for (const event of current.events) {
      const i = byTime.get(event.t);
      if (i == null || event.side === 'Skip') continue;
      const buy = event.side === 'Buy';
      if (nifty) {
        if (buy) {
          const call = event.right === 'CE';
          const yy = y(rows[i][7]) + (call ? 7 : -7);
          svg += `<path d="M0 0l-6 10h12Z" transform="translate(${x(i)} ${yy}) rotate(${call ? 0 : 180})" fill="${call ? green : '#7653c4'}" stroke="white" stroke-width="1"/>`;
        } else
          svg += `<circle cx="${x(i)}" cy="${y(rows[i][7])}" r="3.5" fill="#475569" stroke="white" stroke-width="1"/>`;
        continue;
      }
      const cy = y(rows[i][candle ? (buy ? 6 : 5) : 7]) + (buy ? 5 : -5);
      svg += `<path d="M0 0l-5 8h10Z" transform="translate(${x(i)} ${cy}) rotate(${buy ? 0 : 180})" fill="${buy ? green : red}" stroke="white" stroke-width="1"/>`;
    }
    $('legend').insertAdjacentHTML(
      'beforeend',
      nifty
        ? '<span class="legenditem"><span class="pos">▲ CE</span><span style="color:#7653c4">▼ PE</span> ● Exit</span>'
        : '<span class="legenditem"><span class="pos">▲ Buy</span> <span class="neg">▼ Sell</span></span>',
    );
  }
  svg += `<g id="cursor" style="display:none">${line(0, t, 0, b, '#768699', 'stroke-dasharray="3 3"')}<circle cx="0" r="4.5" stroke="#fff" stroke-width="2" fill="${color}"/></g>`;
  chart.innerHTML = svg;
  chart.onpointerleave = resetTip;
  chart.onpointermove = (e) => {
    const px = e.clientX - chart.getBoundingClientRect().left;
    const i = Math.max(
      0,
      Math.min(n - 1, Math.round(((px - l) / (right - l)) * (candle ? n : n - 1) - (candle ? 0.5 : 0))),
    );
    const r = rows[i],
      tip = $('tip');
    $('cursor').style.display = '';
    $('cursor').setAttribute('transform', 'translate(' + x(i) + ' 0)');
    $('cursor').lastChild.setAttribute('cy', y(r[ix]));
    tip.innerHTML =
      `<b>${when(r[0])}</b><br>` +
      (isDD
        ? 'Drawdown ' + pct(r[3])
        : isPrice && nifty
          ? 'Index ' +
            num(r[7]) +
            (current.sampled_range && r[5] === r[6]
              ? ''
              : '<br>High ' + num(r[5]) + ' · Low ' + num(r[6])) +
            '<br>Strike ' +
            num(r[9], 0) +
            '<br>CE ' +
            (r[10] ? price(c, r[10]) : '—') +
            ' · PE ' +
            (r[11] ? price(c, r[11]) : '—')
          : isPrice
            ? ['Open', 'High', 'Low', 'Close'].map((v, j) => v + ' ' + price(c, r[j + 4])).join('<br>')
            : 'Strategy ' +
              money(c, r[1]) +
              (benchmark ? '<br>' + comparison + ' ' + money(c, r[2]) : '')) +
      (r[8] == null
        ? ''
        : '<br>' +
          rules[c.strategy].metric +
          ' ' +
          num(r[8], c.strategy === 'macd' && c.market === 'Forex' ? 6 : 3, 2) +
          (rules[c.strategy].unit || ''));
    tip.hidden = false;
    tip.style.left =
      Math.min(
        w - tip.offsetWidth,
        Math.max(0, x(i) + 18 + tip.offsetWidth < w ? x(i) + 18 : x(i) - tip.offsetWidth - 16),
      ) + 'px';
    tip.style.top = '12px';
  };
}
export function renderChart(data, reset = false) {
  current = data;
  if (reset) focus = 0;
  const ranges = [30, 90, 180].filter((n) => n < data.curve.length);
  $('range').innerHTML = [...ranges, 0]
    .map(
      (n) =>
        `<button title="${n ? 'Last ' + n + ' observations' : 'Entire period'}" data-n="${n}" class="${focus === n ? 'active' : ''}">${n ? n + (data.config.interval === 'tick' ? ' quotes' : ' bars') : 'All'}</button>`,
    )
    .join('');
  $('range').onclick = (e) => {
    if (e.target.dataset.n) {
      focus = +e.target.dataset.n;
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
new ResizeObserver(plot).observe($('plot'));

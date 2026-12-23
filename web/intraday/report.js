const $ = (id) => document.getElementById(id);
const { summary, curves, rules, info } = window.study;
const names = {
  NIFTY: 'NIFTY · nearest expiry',
  EXTENDED: 'NIFTY · mixed expiries',
  USDINR: 'USD/INR · partial',
};
const all = Object.keys(info),
  pairs = all.filter((k) => !names[k]);
const label = (x) => names[x] || x.slice(0, 3) + '/' + x.slice(3);
const symbol = () => $('instrument').value;
const opts = (arr) => arr.map(([k, n]) => `<option value="${k}">${n}</option>`).join('');
const money = (x, dp = 0, rupee = names[symbol()] && symbol() !== 'USDINR') =>
  (x < 0 ? '−' : '') +
  (rupee ? '₹' : '$') +
  Math.abs(x).toLocaleString(rupee ? 'en-IN' : 'en-US', {
    minimumFractionDigits: dp,
    maximumFractionDigits: dp,
  });
const pct = (x) => (x == null ? '—' : (x < 0 ? '−' : '') + Math.abs(x).toFixed(2) + '%');
const date = (d) =>
  d
    ? new Date(d + 'T00:00:00Z').toLocaleDateString('en-GB', {
        day: 'numeric',
        month: 'short',
        year: '2-digit',
        timeZone: 'UTC',
      })
    : '—';
const cls = (x) => (x < 0 ? 'loss' : x > 0 ? 'gain' : '');
const rows = (m) =>
  summary
    .filter((r) => r.market === m)
    .sort((a, b) => Number(a.category === 'Control') - Number(b.category === 'Control') || b.net - a.net);
const stat = (m, k) => summary.find((r) => r.market === m && r.key === k);
const profitable = (m) => rows(m).filter((r) => r.category !== 'Control' && r.net > 0).length;
const blocks = (rows) =>
  rows.map(([key, v, c]) => `<div><span>${key}</span><b class="${cls(c)}">${v}</b></div>`).join('');
let studyTools;
let mode = 0,
  base,
  days,
  line,
  raw,
  halt;
$('instrument').innerHTML = opts(all.map((x) => [x, label(x)]));
function switchAsset(m, k) {
  $('instrument').value = m;
  const data = rows(m);
  for (const b of document.querySelectorAll('[data-asset]'))
    b.setAttribute('aria-pressed', b.dataset.asset === (m === 'NIFTY' || m === 'EXTENDED' ? m : 'NZDUSD'));
  $('rule').innerHTML = opts(data.map((r) => [r.key, r.strategy]));
  if (k) $('rule').value = k;
  $('gridTitle').textContent = label(m) + ' results';
  $('gridNote').textContent =
    `${profitable(m)} of 18 strategies were profitable at base costs. Select a row to inspect the strategy. Controls are shown last.`;
  $('grid').innerHTML = data
    .map(
      (r) =>
        `<tr data-rule="${r.key}"><td><button class="pick">${r.strategy}</button><small>${r.category}</small></td><td class="${r.unpriced ? 'warn' : ''}">${r.trades} / ${r.signals}</td><td>${pct(r.win_pct)}</td><td class="${cls(r.net)}">${money(r.net, 2)}</td><td class="${cls(r.net)}">${pct(r.return_pct)}</td><td>${pct(r.max_dd_pct)}</td><td class="${cls(r.stress_net)}">${money(r.stress_net, 2)}</td><td class="${cls(r.net_with_halt)}">${money(r.net_with_halt, 2)}</td></tr>`,
    )
    .join('');
  show();
}
function show() {
  const s = symbol(),
    k = $('rule').value,
    r = stat(s, k),
    opt = r.currency === 'INR',
    dp = opt ? 0 : 2;
  base = r.base;
  days = info[s].calendar;
  raw = curves[s][k];
  line = raw.map((v) => v[mode]);
  halt = mode === 2 ? r.halt_date : null;
  $('title').textContent = r.strategy;
  $('status').textContent =
    label(s) +
    ' · ' +
    r.category +
    ' · ' +
    r.sessions +
    ' sessions · ' +
    date(days[0]) +
    ' – ' +
    date(days.at(-1));
  $('metrics').innerHTML = blocks([
    ['Fixed-size P&L', money(r.net, dp), r.net],
    ['Net return', pct(r.return_pct), r.net],
    ['Max drawdown', pct(r.max_dd_pct)],
    ['Win rate', pct(r.win_pct)],
    ['Priced / signals', r.trades + ' / ' + r.signals],
    ['Profit factor', r.profit_factor?.toFixed(2) ?? '—'],
  ]);
  $('detail').innerHTML = blocks([
    ['Gross P&L', money(r.gross, dp), r.gross],
    ['All costs', money(r.total_cost, dp)],
    ['Avg. net trade', money(r.avg, 2), r.avg],
    ['Worst trade', money(r.worst, dp), r.worst],
    ['Higher costs', money(r.stress_net, dp), r.stress_net],
    ['With 20% halt', money(r.net_with_halt, dp), r.net_with_halt],
  ]);
  $('ending').textContent = 'End balance ' + money(line.at(-1), 2);
  $('read').textContent =
    mode === 0
      ? 'All priced trades'
      : mode === 2
        ? r.halt_date
          ? 'Stopped ' + date(halt)
          : 'Halt never triggered'
        : opt
          ? '25 bp per side'
          : '2 bp per side';
  $('interpret').textContent =
    `${r.bullish} ${opt ? 'calls' : 'long'} · ${r.bearish} ${opt ? 'puts' : 'short'} · ${r.unpriced} unpriced · ${r.sessions - r.signals} without a signal`;
  const words = opt
    ? rules[k]
    : rules[k]
        .replace(/Buy a call/g, 'Go long')
        .replace(/buy a call/g, 'go long')
        .replace(/a call/g, 'a long')
        .replace(/a put/g, 'a short')
        .replace('Buy one call', 'Go long')
        .replace('Buy one put', 'Go short');
  $('definition').textContent =
    words +
    (r.trades < 15 ? ' Very few trades qualified. Interpret this estimate cautiously.' : '') +
    (r.halt_date
      ? ' The 20% risk limit would have stopped this test on ' +
        date(r.halt_date) +
        ' after ' +
        r.trades_with_halt +
        ' trades.'
      : '') +
    (r.unpriced ? ' Orange markers show missing trades.' : '');
  for (const b of document.querySelectorAll('#grid tr')) b.classList.toggle('chosen', b.dataset.rule === k);
  for (const b of document.querySelectorAll('[data-mode]'))
    b.setAttribute('aria-pressed', Number(b.dataset.mode) === mode);
  chart();
}
function focusAsset(m, k) {
  switchAsset(m, k);
  $('focus').scrollIntoView({ block: 'start' });
}
$('grid').onclick = (e) => {
  const row = e.target.closest('tr');
  if (row) focusAsset(symbol(), row.dataset.rule);
};
$('instrument').onchange = (e) => switchAsset(e.target.value, $('rule').value);
$('rule').onchange = show;
for (const b of document.querySelectorAll('[data-mode]'))
  b.onclick = () => {
    mode = Number(b.dataset.mode);
    show();
  };
for (const b of document.querySelectorAll('[data-asset]')) b.onclick = () => switchAsset(b.dataset.asset);
$('rupee').onclick = () => focusAsset('USDINR');
$('headfx').innerHTML =
  '<tr><th>Strategy</th>' + pairs.map((x) => '<th>' + label(x) + '</th>').join('') + '</tr>';
$('fx').innerHTML = summary
  .filter((r) => r.market === 'EURUSD' && r.category !== 'Control')
  .map(
    (r) =>
      `<tr><td>${r.strategy}</td>${pairs
        .map((s) => {
          const x = stat(s, r.key);
          return `<td><button title="${x.trades} trades" data-pair="${s}" data-k="${r.key}" class="${cls(x.net)}">${pct(x.return_pct)}</button></td>`;
        })
        .join('')}</tr>`,
  )
  .join('');
$('fx').onclick = (e) => {
  const b = e.target.closest('button');
  if (b) focusAsset(b.dataset.pair, b.dataset.k);
};
for (const [s, id] of [
  ['NIFTY', 'front'],
  ['EXTENDED', 'wide'],
]) {
  $(id).innerHTML = profitable(s) + ' <em>of 18 positive</em>';
  $(id + 'days').textContent = info[s].priced + ' of 246 sessions with fills';
}
$('headline').innerHTML =
  `<strong>Coverage matters.</strong> Nearest-expiry premiums cover ${info.NIFTY.priced} sessions. The mixed-expiry test includes longer-dated contracts where entry prices were missing. Neither calculation assigns a profit or loss to unpriced signals.`;
$('gap').textContent =
  `Across all 18 strategies and two controls, the nearest-expiry run is missing prices for ${rows('NIFTY').reduce((sum, r) => sum + r.unpriced, 0)} signals. The mixed-expiry run is missing prices for ${rows('EXTENDED').reduce((sum, r) => sum + r.unpriced, 0)}. The session coverage file lists the contracts and sources by day.`;
const best = rows('NIFTY')[0];
$('finding').textContent =
  `${best.strategy} led the nearest-expiry sample with ${money(best.net, 2, true)} across ${best.trades} trades. Applying the 20% risk halt gives ${money(best.net_with_halt, 2, true)}. In the mixed-expiry test, fair value gap retests earned ₹80,331 with a 53.83% maximum drawdown. The 20% halt would have locked in a ₹27,081 loss. Structure break and retest earned ₹44,798 with a 12.18% maximum drawdown under either setting. Among the seven forex majors, no strategy was profitable across all pairs combined. None of the eight positive pair results remained positive at 2 bp per side.`;
if (location.protocol === 'file:')
  document.querySelectorAll('a[href$=".zip"]').forEach((a) => (a.hidden = true));
switchAsset('NIFTY');
new ResizeObserver(chart).observe($('svg'));
if (location.protocol !== 'file:') {
  import('../chart-tools.js').then(({ chartTools }) => {
    studyTools = chartTools($('svg'), chart);
    chart();
  });
}

function chart() {
  const svg = $('svg'),
    w = svg.clientWidth,
    h = svg.clientHeight,
    left = 71,
    right = w - 14,
    top = 17,
    bottom = h - 32;
  $('tip').hidden = true;
  if (w <= 0) return;
  const a = [base, ...line],
    [start, end] = studyTools?.range(a.length, symbol() + ':' + $('rule').value + ':' + mode) ?? [0, a.length],
    shown = a.slice(start, end),
    min = Math.min(...shown),
    max = Math.max(...shown),
    pad = (max - min) * 0.08 || 10;
  const x = (i) => left + ((right - left) * (i - start)) / (shown.length - 1 || 1);
  const y = (v) => bottom - ((bottom - top) * (v - min + pad)) / (max - min + 2 * pad);
  studyTools?.coordinates({
    width: w, height: h, left, right, top, bottom, x, y,
    value: (py) => min - pad + (bottom - py) * (max - min + 2 * pad) / (bottom - top),
  });
  const path = shown.map((v, i) => (i ? 'H' + x(start + i) + 'V' : 'M' + left + ' ') + y(v)).join('');
  const color = a.at(-1) > base ? '#00826b' : '#ca4d55';
  const labels = Array.from({ length: 5 }, (_, i) => {
    const v = min + ((max - min) * i) / 4;
    return `<path d="M${left} ${y(v)}H${right}" stroke="#e1e7ec"/><text x="${left - 7}" y="${y(v) + 4}" text-anchor="end">${money(v)}</text>`;
  }).join('');
  const cols = w < 540 ? 3 : 6;
  const dates = Array.from({ length: cols + 1 }, (_, i) => {
    const k = Math.max(0, start + Math.round((i * (shown.length - 1)) / cols) - 1);
    return `<text x="${x(k + 1)}" y="${h - 8}" text-anchor="${i === 0 ? 'start' : i === cols ? 'end' : 'middle'}">${date(days[k])}</text>`;
  }).join('');
  let marker = raw
    .map((v, i) =>
      v[1] === -1 && i + 1 >= start && i + 1 < end
        ? '<path d="M' + x(i + 1) + ' ' + (bottom - 4) + 'v4" stroke="#bd6c12" stroke-width="2"/>'
        : '',
    )
    .join('');
  if (halt && days.indexOf(halt) + 1 >= start && days.indexOf(halt) + 1 < end) {
    const xx = x(days.indexOf(halt) + 1);
    marker += `<path d="M${xx} 5V${bottom}" stroke="#b7641f" stroke-dasharray="3,3"/><text x="${xx + (xx > right - 72 ? -6 : 6)}" text-anchor="${xx > right - 72 ? 'end' : 'start'}" y="12" style="fill:#95501d">Halt</text>`;
  }
  svg.innerHTML = `<defs><linearGradient id="fill" x1="0" x2="0" y1="0" y2="1"><stop stop-color="${color}" stop-opacity=".18"/><stop offset="1" stop-color="${color}" stop-opacity=".01"/></linearGradient></defs>${labels}${dates}${y(base) >= top && y(base) <= bottom ? `<path d="M${left} ${y(base)}H${right}" stroke="#8997a7" stroke-dasharray="5,4"/>` : ''}<path d="${path}V${bottom}H${left}Z" fill="url(#fill)"/><path d="${path}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>${marker}<g id="cross" visibility="hidden"><path d="M0 ${top}V${bottom}" stroke="#6e7484"/><circle r="4" fill="${color}" /></g>`;
  svg.onpointermove = (e) => {
    const i = Math.max(
      Math.max(0, start - 1),
      Math.min(
        start + Math.round(((e.clientX - svg.getBoundingClientRect().left - left) / (right - left)) * (shown.length - 1)) - 1,
        end - 2,
      ),
    );
    $('cross').setAttribute('visibility', 'visible');
    $('cross').setAttribute('transform', 'translate(' + x(i + 1) + ' 0)');
    $('cross').lastChild.setAttribute('cy', y(line[i]));
    $('tip').textContent =
      date(days[i]) + ' · ' + money(line[i], 2) + (raw[i][1] === -1 ? ' · unpriced' : '');
    $('tip').hidden = false;
    $('tip').style.left = Math.max(0, Math.min(w - $('tip').offsetWidth, x(i + 1) - 80)) + 'px';
  };
  svg.onpointerleave = () => {
    $('tip').hidden = true;
    $('cross').setAttribute('visibility', 'hidden');
  };
}

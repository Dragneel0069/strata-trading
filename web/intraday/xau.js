'use strict';
const $ = (id) => document.getElementById(id);
const { days, hm, tape, codes, fields, rows } = window.gold;
const n = days.length;
const entries = Int8Array.from(atob(codes), (c) => c.charCodeAt(0));
const money = (x) =>
  (x < 0 ? '−' : '') +
  '$' +
  Math.abs(x).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const color = (x) => (x < 0 ? 'loss' : x > 0 ? 'good' : '');
const pct = (v) => (v == null ? '—' : v.toFixed(2) + '%');
const dt = (s, year = true) =>
  new Date(s + 'T00:00:00Z').toLocaleDateString('en-GB', {
    month: 'short',
    day: 'numeric',
    ...(year ? { year: 'numeric' } : {}),
    timeZone: 'UTC',
  });
const split = days.findIndex((d) => d > '2026-09-18');
let goldTools;
let active = 0,
  page = 0,
  series = [],
  ledger = [];
function select(i) {
  active = i;
  const [rank, name, req, num, count, win, net, dd, train, test, cost, lag, pf, ddUsd, nt, testwin] =
    rows[i];
  $('name').textContent = name;
  $('spec').textContent =
    `Year rank ${rank} · ${req} of ${num} votes · ${count} trades · 1 oz${count ? '' : ' · No fills'}`;
  const stat = (a, v, small, cls = '') =>
    `<div><span>${a}</span><b class="${cls}">${v}</b><small>${small}</small></div>`;
  $('metrics').innerHTML =
    stat('Net profit', money(net), pct(net / 100) + ' return', color(net)) +
    stat('Win rate', pct(win), rows[i][19] + ' wins') +
    stat('Daily drawdown', pct(dd), money(ddUsd)) +
    stat('Profit factor', pf === null ? '—' : pf.toFixed(2), 'After costs');
  $('sub').innerHTML =
    `<span><i style="background:#008568"></i>First nine months &nbsp;<b>${money(train)}</b></span><span><i style="background:#5667cb"></i>Final three months &nbsp;<b>${money(test)}</b></span>`;
  $('checks').textContent =
    `With $0.50 slippage per side, net profit was ${money(cost)}. With a one-second delay at both fills and standard costs, it was ${money(lag)}.`;
  ledger = [];
  let balance = 10000000;
  series = [balance / 1000];
  days.forEach((d, j) => {
    const code = entries[i * n + j],
      sign = Math.sign(code),
      k = Math.abs(code);
    if (sign) {
      const a = tape[j][k],
        b = tape[j][72];
      const enter = a[sign > 0 ? 1 : 0] + 100 * sign,
        exit = b[sign > 0 ? 0 : 1] - 100 * sign;
      const net = sign * (exit - enter);
      balance += net;
      ledger.push([
        rows[i][18],
        d,
        sign > 0 ? 'Long' : 'Short',
        hm[k - 1],
        hm[k],
        a[2],
        hm[72],
        b[2],
        (enter / 1000).toFixed(3),
        (exit / 1000).toFixed(3),
        (net / 1000).toFixed(3),
        (balance / 1000).toFixed(3),
      ]);
    }
    series.push(balance / 1000);
  });
  if (Math.abs(series.at(-1) - 10000 - net) > 0.001 || ledger.length !== count)
    throw Error('Replay mismatch');
  $('log').disabled = !count;
  plot();
  list();
}
function plot() {
  const svg = $('chart'),
    w = svg.clientWidth,
    h = svg.clientHeight;
  if (w < 150) return;
  const l = w < 500 ? 59 : 72,
    r = w - 10,
    b = h - 30;
  const [start, end] = goldTools?.range(series.length, active) ?? [0, series.length];
  const shown = series.slice(start, end);
  const min = Math.min(...shown), max = Math.max(...shown);
  const raw = Math.max(1, (max - min) / 4.5);
  const scale = 10 ** Math.floor(Math.log10(raw));
  const tick = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((t) => t * scale >= raw) * scale;
  const low = Math.floor(min / tick) * tick - (min === max ? 2 * tick : 0),
    high = Math.ceil(max / tick) * tick + (min === max ? 2 * tick : 0);
  const x = (j) => l + ((r - l) * (j - start)) / (shown.length - 1 || 1),
    y = (v) => 10 + ((b - 10) * (high - v)) / (high - low);
  goldTools?.coordinates({
    width: w, height: h, left: l, right: r, top: 10, bottom: b, x, y,
    value: (py) => high - (py - 10) * (high - low) / (b - 10),
  });
  const splitX = Math.max(l, Math.min(r, x(split)));
  let html = `<defs><linearGradient id="shade" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#008568" stop-opacity=".18"/><stop offset="100%" stop-color="#008568" stop-opacity=".01"/></linearGradient></defs><rect x="${splitX}" y="10" width="${r - splitX}" height="${b - 10}" fill="#f4f5ff"/>`;
  for (let v = low; v <= high; v += tick)
    html += `<path stroke="#e4e9ec" d="M${l} ${y(v)}H${r}"/><text x="${l - 8}" y="${y(v) + 4}" text-anchor="end">$${v.toLocaleString('en-US')}</text>`;
  const labels = w > 600 ? 6 : w > 380 ? 4 : 3;
  for (let k = 0; k < labels; k++) {
    const j = Math.max(0, start + Math.round((k * (shown.length - 1)) / (labels - 1)) - 1);
    html += `<text text-anchor="${k === labels - 1 ? 'end' : k ? 'middle' : 'start'}" x="${x(j + 1)}" y="${h - 6}">${dt(days[j], false)}</text>`;
  }
  function path(a, z) {
    return series
      .slice(a, z + 1)
      .map((v, j) => (j ? 'L' : 'M') + x(a + j).toFixed(1) + ' ' + y(v).toFixed(1))
      .join(' ');
  }
  html += `<path stroke="#a1a9b5" stroke-dasharray="4 4" d="M${l} ${y(10000)}H${r}M${splitX} 10V${b}"/><path fill="url(#shade)" d="${start <= split ? path(start, Math.min(split, end - 1)) + `V${b}H${l}Z` : ''}"/><path fill="none" stroke="#008568" stroke-width="2" d="${start <= split ? path(start, Math.min(split, end - 1)) : ''}"/><path fill="none" stroke="#5667cb" stroke-width="2" d="${end > split ? path(Math.max(start, split), end - 1) : ''}"/><g id="pointer"></g>`;
  svg.innerHTML = html;
  const tip = $('tip');
  tip.hidden = true;
  svg.onpointermove = (e) => {
    const j = Math.max(
      Math.max(1, start),
      Math.min(end - 1, start + Math.round(((e.clientX - svg.getBoundingClientRect().left - l) * (shown.length - 1)) / (r - l))),
    );
    $('pointer').innerHTML =
      `<path d="M${x(j)} 10V${b}" stroke="#8298a7"/><circle cx="${x(j)}" cy="${y(series[j])}" r="4" fill="#193347"/>`;
    tip.innerHTML = `${dt(days[j - 1])}<br/><b>${money(series[j])}</b><br/>Day net &nbsp;${money(series[j] - series[j - 1])}`;
    tip.hidden = false;
    tip.style.left =
      Math.max(2, Math.min(w - tip.offsetWidth, x(j) + (x(j) > w / 2 ? -tip.offsetWidth : 20))) + 'px';
  };
  svg.onpointerleave = () => {
    tip.hidden = true;
    $('pointer').replaceChildren();
  };
}
function list() {
  const term = $('find').value.trim().toLowerCase(),
    size = +$('size').value,
    sort = +$('sort').value;
  const items = rows
    .map((r, i) => i)
    .filter((i) => (!size || rows[i][3] === size) && rows[i][1].toLowerCase().includes(term))
    .sort((a, b) => rows[b][sort] - rows[a][sort]);
  const from = page * 10;
  $('netLabel').textContent = sort === 10 ? 'Higher-cost net' : 'Year net';
  $('rows').innerHTML =
    items
      .slice(from, from + 10)
      .map((i) => {
        const [rank, name, req, num, count, win, base, dd, train, test] = rows[i];
        const net = sort === 10 ? rows[i][10] : base;
        return `<tr data-i="${i}" class="${i === active ? 'active' : ''}"><td>${rank}</td><td><button>${name}</button></td><td>${req} of ${num}</td><td>${count}</td><td>${pct(win)}</td><td>${pct(dd)}</td><td class="${color(train)}">${money(train)}</td><td class="${color(test)}">${money(test)}</td><td class="${color(net)}"><b>${money(net)}</b></td></tr>`;
      })
      .join('') || '<tr><td colspan="9">No matching strategy</td></tr>';
  $('count').textContent = items.length
    ? `${from + 1}–${Math.min(items.length, from + 10)} of ${items.length.toLocaleString('en-US')} setups`
    : '0 setups';
  $('prev').disabled = page === 0;
  $('next').disabled = from + 10 >= items.length;
}
function csv(name, data) {
  const s = data.map((line) => line.map((v) => '"' + (v ?? '') + '"').join(',')).join('\r\n');
  const a = document.createElement('a');
  a.download = 'XAUUSD-' + name + '.csv';
  a.href = URL.createObjectURL(new Blob([s], { type: 'text/csv' }));
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}
$('download').onclick = () => csv('rankings', [fields, ...rows]);
$('log').onclick = () =>
  csv('trades-' + rows[active][18], [
    [
      'strategy_id',
      'date',
      'direction',
      'signal_bar_IST',
      'entry_IST',
      'entry_delay_ms',
      'exit_IST',
      'exit_delay_ms',
      'entry_fill',
      'exit_fill',
      'net_usd',
      'equity_usd',
    ],
    ...ledger,
  ]);
for (const id of ['find', 'size', 'sort'])
  $(id).oninput = () => {
    page = 0;
    list();
  };
$('prev').onclick = () => {
  page--;
  list();
};
$('next').onclick = () => {
  page++;
  list();
};
$('rows').onclick = (e) => {
  const tr = e.target.closest('[data-i]');
  if (tr) {
    select(+tr.dataset.i);
    $('name').closest('section').scrollIntoView({ block: 'start' });
  }
};
$('leader').onclick = () => {
  $('find').value = '';
  $('size').value = '0';
  $('sort').value = '6';
  page = 0;
  select(0);
  $('name').closest('section').scrollIntoView({ block: 'start' });
};
select(0);
new ResizeObserver(plot).observe($('chart'));
if (location.protocol !== 'file:') {
  import('../chart-tools.js').then(({ chartTools }) => {
    goldTools = chartTools($('chart'), plot);
    plot();
  });
}

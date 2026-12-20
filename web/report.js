import { parameters, usesRanges } from './rules.js';
import { describe } from './nifty.js';
import {
  $,
  icon,
  num,
  pct,
  cls,
  money,
  price,
  when,
  strategies,
  intervals,
  renderChart,
} from './chart.js';
let data,
  table = 'trades',
  page = 0,
  openDialog;
const labels = {
  trades: ['Entry', 'Exit', 'Entry price', 'Exit price', 'Quantity', 'Net P&L', 'Return'],
  events: ['Time', 'Side', 'Price', 'Quantity', 'Fee', 'Reason'],
};
export const rowsHTML = (rows) =>
  `<div class="summary">${rows.map(([k, v]) => `<div class="row"><span>${k}</span><b>${v}</b></div>`).join('')}</div>`;
function summary() {
  const { config: c, stats: s, curve, events, trades } = data;
  return [
    ['Instrument', c.symbol + ' · ' + c.market],
    ...(c.market === 'NIFTY'
      ? [
          ['Index signal', strategies[c.strategy]],
          ['Expiry', when(c.expiry)],
          ['Strike', c.selection === 'atm' ? 'ATM at entry' : num(c.strike, 0)],
          ['Order quantity', c.lots + ' × ' + c.lot_size],
          ['Intraday exit', c.square_off + ' IST'],
          ['Premium target', c.target ? c.target + '%' : 'Off'],
          [
            'Call P&L',
            money(
              c,
              trades.filter((t) => t.right === 'CE').reduce((v, t) => v + t.pnl, 0),
              true,
            ),
          ],
          [
            'Put P&L',
            money(
              c,
              trades.filter((t) => t.right === 'PE').reduce((v, t) => v + t.pnl, 0),
              true,
            ),
          ],
        ]
      : [['Strategy', strategies[c.strategy]]]),
    ['Signal parameters', parameters(c).replace(' bars', c.interval === 'tick' ? ' samples' : ' bars')],
    ['Warm-up', c.strategy === 'orb' ? c.opening_minutes + ' minutes' : data.warmup + ' observations'],
    ...(usesRanges(c.strategy)
      ? [
          [
            'Range data',
            data.sampled_range || c.interval === 'tick' ? 'Sampled prices' : 'Bar highs and lows',
          ],
        ]
      : []),
    ['First observation', when(curve[0][0])],
    ['Last observation', when(curve.at(-1)[0])],
    ['Data', data.name],
    ['Observations', num(curve.length, 0)],
    ['Starting balance', money(c, c.capital)],
    ['Ending equity', money(c, s.equity)],
    ['Net return', pct(s.pct)],
    [
      c.market === 'NIFTY' ? 'NIFTY 50 change' : 'Buy & hold',
      pct((curve.at(-1)[2] / c.capital - 1) * 100),
    ],
    ['Max drawdown', pct(s.drawdown)],
    ['Exposure', pct(s.exposure, false)],
    ['Fees paid', money(c, s.fees)],
    [
      'Average closed P&L',
      trades.length ? money(c, trades.reduce((sum, t) => sum + t.pnl, 0) / trades.length) : '—',
    ],
    ['Orders skipped', events.filter((t) => t.side === 'Skip').length],
    ['Drawdown halt', data.halted ? 'Triggered' : 'No'],
    ['Allocation', c.allocation + '%'],
    ['Stop loss', c.stop ? c.stop + '%' : 'Off'],
    [
      'Fee / slippage',
      (c.market === 'NIFTY' && c.cost_model === 'zerodha' ? 'Zerodha' : c.fee + ' bps') +
        ' / ' +
        c.slip +
        ' bps',
    ],
    ['Drawdown limit', c.loss_limit + '%'],
  ];
}
function ledger() {
  for (const button of document.querySelectorAll('[data-table]'))
    button.classList.toggle('active', button.dataset.table === table);
  $('tradesCount').textContent = data.trades.length;
  const content = $('table'),
    c = data.config;
  if (table === 'stats') {
    content.innerHTML = rowsHTML(summary());
    $('export').disabled = false;
    return;
  }
  const rows = data[table],
    n = rows.length,
    trade = table === 'trades';
  $('export').disabled = !n;
  if (!n) {
    content.innerHTML =
      '<div class="empty">' +
      (trade ? 'No closed trades in this run.' : 'No orders yet.') +
      (data.position ? ' There is one open position.' : '') +
      (data.has_fill_window === false
        ? ' Warm-up left no time for an entry before the session ended.'
        : '') +
      '</div>';
    return;
  }
  const end = n - page * 8,
    start = Math.max(0, end - 8);
  const nifty = c.market === 'NIFTY';
  const stamp = (t) =>
    nifty && data.curve[0][0].slice(0, 10) === data.curve.at(-1)[0].slice(0, 10)
      ? t.slice(11, c.interval === 'tick' ? 19 : 16)
      : when(t);
  const leg = (r) =>
    nifty
      ? `<td class="left"><span class="contract ${r.right === 'PE' ? 'pe' : ''}">${num(r.strike, 0)} ${r.right}</span></td>`
      : '';
  const head = nifty
    ? trade
      ? ['Entry IST', 'Contract', 'Exit IST', 'Buy', 'Sell', 'Qty', 'Net P&L', 'Return']
      : ['Time IST', 'Contract', 'Side', 'Price', 'Qty', 'Fee', 'Reason']
    : labels[table];
  const body = rows
    .slice(start, end)
    .reverse()
    .map((r, i) =>
      trade
        ? `<tr data-detail="${end - i - 1}" tabindex="0" title="View trade"><td>${stamp(r.entry)}</td>${leg(r)}<td class="left">${stamp(r.exit)}</td><td>${price(c, r.buy)}</td><td>${price(c, r.sell)}</td><td>${num(r.qty, 8, 0)}</td><td class="${cls(r.pnl)}">${money(c, r.pnl, true)}</td><td class="${cls(r.pnl)}">${pct(r.pct)}</td></tr>`
        : `<tr><td>${stamp(r.t)}</td>${leg(r)}<td class="left ${r.side === 'Buy' ? 'pos' : r.side === 'Sell' ? 'neg' : ''}">${r.side}</td><td>${price(c, r.price)}</td><td>${num(r.qty, 8, 0)}</td><td>${money(c, r.fee)}</td><td>${r.reason}</td></tr>`,
    )
    .join('');
  content.innerHTML =
    `<div class="scroll"><table><thead><tr>${head.map((k, i) => `<th class="${i === 1 || (nifty && i === 2) ? 'left' : ''}">${k}</th>`).join('')}</tr></thead><tbody>${body}</tbody></table></div>` +
    (n > 8
      ? `<div class="row pagination"><span>${n - end + 1}–${n - start} of ${n}</span><span><button class="iconbtn" data-page="-1" aria-label="Previous" ${!page ? 'disabled' : ''}>${icon('chevron-left')}</button><button class="iconbtn" data-page="1" aria-label="Next" ${!start ? 'disabled' : ''}>${icon('chevron-right')}</button></span></div>`
      : '');
}
export function download(name, body) {
  const url = URL.createObjectURL(new Blob([body], { type: 'text/csv;charset=utf-8' }));
  const a = document.createElement('a');
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 5000);
}
$('export').onclick = () => {
  const rows =
    table === 'stats'
      ? [['Metric', 'Value'], ...summary()]
      : [Object.keys(data[table][0]), ...data[table].map(Object.values)];
  const csv = rows
    .map((row) =>
      row
        .map((v) => {
          const s = String(v);
          return (
            '"' + (typeof v === 'string' && /^[=+@-]/.test(s) ? "'" : '') + s.replaceAll('"', '""') + '"'
          );
        })
        .join(','),
    )
    .join('\r\n');
  download('Strata-' + data.config.symbol + '-' + table + '.csv', csv);
};
document.querySelector('.tabs').onclick = (e) => {
  const b = e.target.closest('[data-table]');
  if (!b) return;
  table = b.dataset.table;
  page = 0;
  ledger();
};
$('table').onclick = (e) => {
  const btn = e.target.closest('[data-page]'),
    detail = e.target.closest('[data-detail]');
  if (btn) {
    page += +btn.dataset.page;
    ledger();
  }
  if (detail) {
    const i = +detail.dataset.detail,
      r = data.trades[i],
      c = data.config;
    openDialog(
      'Trade ' + (i + 1) + ' · ' + c.symbol,
      rowsHTML([
        ...(r.contract
          ? [
              ['Contract', r.contract],
              ['Expiry', when(r.expiry)],
              ['Lots', r.lots + ' × ' + r.lot_size],
            ]
          : []),
        ['Entry time', when(r.entry)],
        ['Entry price', price(c, r.buy)],
        ['Quantity', num(r.qty, 8, 0)],
        ['Exit time', when(r.exit)],
        ['Exit price', price(c, r.sell)],
        ['Exit reason', r.reason],
        ['Fees', money(c, r.fee)],
        ['Net P&L', money(c, r.pnl, true)],
        ['Return on cost', pct(r.pct)],
      ]),
    );
  }
};
$('table').onkeydown = (e) => {
  if (e.key === 'Enter' && e.target.dataset.detail) e.target.click();
};
function metric(title, value, sub, style = '', info = '') {
  return `<div class="metric"><div class="label">${title}${info ? `<button class="bare" data-info="${title}" aria-label="About ${title}" title="${info}">${icon('info')}</button>` : ''}</div><strong class="${style}">${value}</strong><div class="sub">${sub}</div></div>`;
}
const explanations = {
  'Net profit': 'Ending equity less starting capital, after simulated fees and slippage.',
  'Max drawdown': 'Largest percentage decline from a previous peak in marked portfolio equity.',
  'Win rate': 'Profitable round trips after costs divided by all closed trades.',
  'Profit factor':
    'Total profits divided by absolute losses on closed trades. With no losing trades the ratio is undefined.',
};
$('metrics').onclick = (e) => {
  const b = e.target.closest('[data-info]');
  if (b) openDialog(b.dataset.info, explanations[b.dataset.info]);
};
function metrics() {
  const { config: c, stats: s, position: p, trades, curve } = data;
  const n = trades.length,
    losses = trades.filter((t) => t.pnl < 0).length;
  const chip = `<span class="chip ${cls(s.pct)}">${icon(s.pct < 0 ? 'arrow-down-right' : 'arrow-up-right')}${pct(s.pct)}</span>`;
  const drawdown = metric(
    'Max drawdown',
    pct(s.drawdown),
    'Peak to trough',
    cls(s.drawdown),
    explanations['Max drawdown'],
  );
  const amount = (v) => money(c, v, false, Math.abs(v) >= 100000 ? 0 : 2);
  $('metrics').innerHTML =
    metric('Net profit', amount(s.pnl), chip, cls(s.pnl), explanations['Net profit']) +
    drawdown +
    metric(
      'Win rate',
      pct(s.win_rate, false),
      s.wins + ' of ' + n + ' trades',
      '',
      explanations['Win rate'],
    ) +
    metric(
      'Profit factor',
      num(s.factor),
      losses ? 'Gross profit / loss' : 'No losing trades',
      '',
      explanations['Profit factor'],
    );
  for (const item of document.querySelectorAll('.metric strong')) {
    if (item.scrollWidth > item.clientWidth)
      item.style.fontSize =
        Math.max(
          12,
          ((parseFloat(getComputedStyle(item).fontSize) * item.clientWidth) / item.scrollWidth) * 0.97,
        ) + 'px';
  }
  $('caption').innerHTML =
    `${icon('database')} <b>${c.market === 'NIFTY' ? when(curve[0][0].slice(0, 10)) + ' IST' : c.symbol}</b> · ${intervals[c.interval]} · ${num(curve.length, 0)} ${c.interval === 'tick' ? 'quotes' : 'bars'} · ${data.name}${data.sampled_range && usesRanges(c.strategy) ? ' · Sampled range' : ''}${data.halted ? ' · Risk halt' : ''}`;
}
export function report(output, dialog, reset = true) {
  data = output;
  describe(output);
  openDialog = dialog;
  if (reset) {
    page = 0;
    table = 'trades';
  }
  $('empty').hidden = true;
  $('results').hidden = false;
  metrics();
  renderChart(data, reset);
  ledger();
}

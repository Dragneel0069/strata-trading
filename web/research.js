import { catalog, summary } from './catalog.js';
import { quantInputs } from './rules.js';
import { drawChart } from './quant-chart.js';
const $ = (id) => document.getElementById(id);
const icon = (name) =>
  `<svg class="icon" aria-hidden="true"><use href="/static/icons.svg#${name}"/></svg>`;
for (const i of document.querySelectorAll('[data-icon]')) i.outerHTML = icon(i.dataset.icon);
const esc = (v) =>
  String(v ?? '—')
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
const opt = (v, label) => `<option value="${esc(v)}">${esc(label)}</option>`;
const num = (v, d = 2) =>
  v == null ? '—' : v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
const pct = (v) => (v == null ? '—' : num(v) + '%');
const sign = (v) => (v < 0 ? 'neg' : v > 0 ? 'pos' : '');
const money = (v, market, d = 2) =>
  (v < 0 ? '−' : '') + (market === 'NIFTY' ? '₹' : '$') + num(Math.abs(v), d);
const day = (s, year = true) =>
  new Date(s + 'T00:00:00Z').toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: year ? 'numeric' : undefined,
    timeZone: 'UTC',
  });
const metric = (title, value, foot, v = 0) =>
  `<div><span>${esc(title)}</span><b class="${sign(v)}">${esc(value)}</b><small>${esc(foot)}</small></div>`;
const markets = [
  'NIFTY',
  'XAUUSD',
  'EURUSD',
  'GBPUSD',
  'AUDUSD',
  'NZDUSD',
  'USDJPY',
  'USDCHF',
  'USDCAD',
  'USDINR',
];
const marketName = (m) => (m === 'NIFTY' ? 'NIFTY options' : m.slice(0, 3) + '/' + m.slice(3));
const marketOptions = markets.map((m) => opt(m, marketName(m))).join('');
const colors = ['#008568', '#566ad6', '#c07b18', '#9951b3', '#147da2', '#bc486c', '#697887'];
const axesLabels = {
  fast: 'Fast EMA',
  slow: 'Slow EMA',
  period: 'RSI period',
  lower: 'RSI lower',
  upper: 'RSI upper',
  nr_length: 'NR lookback',
  squeeze_bars: 'Squeeze bars',
  adx_floor: 'ADX minimum',
  stop_pct: 'Stop loss %',
  target_pct: 'Take profit %',
};
const axisName = (k) => axesLabels[k] || quantInputs[k]?.[0] || k;
const suggestions = {
  fast: [3, 5, 8],
  slow: [13, 21, 34],
  period: [7, 10, 14],
  lower: [20, 25, 30],
  upper: [65, 70, 75],
  channel_period: [5, 10, 20],
  channel_buffer: [0, 2, 5],
  opening_minutes: [15, 30, 45],
  opening_buffer: [0, 2, 5],
  macd_fast: [4, 6, 8],
  macd_slow: [12, 15, 21],
  macd_signal: [3, 5, 9],
  er_threshold: [0.35, 0.45, 0.55],
  min_r2: [0.4, 0.55, 0.7],
};
const riskKeys = ['stop_pct', 'target_pct'];
const store = 'strata.portfolio.v1';
const read = (storage, key, fallback) => {
  try {
    return JSON.parse(window[storage].getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
};
const known = (c) =>
  c &&
  markets.includes(c.market) &&
  Array.isArray(c.rules) &&
  c.rules.length &&
  c.rules.every((k) => Object.hasOwn(catalog, k));
let sid = crypto.randomUUID().replaceAll('-', '');
try {
  if (/^[a-f0-9]{32}$/.test(localStorage.strataId)) sid = localStorage.strataId;
  else localStorage.strataId = sid;
} catch {}
let defaults,
  library = [],
  base,
  baseCutoff,
  legs = [],
  mix = false,
  active = null,
  chartData,
  mode = 'equity',
  requestId = 0,
  rowsCsv,
  dailyCsv,
  tradesCsv,
  gapsCsv,
  matrixCsv;
const config = (rule, market) => ({
  ...defaults,
  market,
  rules: [rule],
  required: 1,
  slip: market === 'NIFTY' ? 5 : 1,
});
const describe = (c) => c.rules.map((k) => catalog[k].name).join(' + ');
const template = (name, config, trained_through = null) => ({ name, config, trained_through });
const rawLeg = (rule, m, w) => ({
  ...template(m + ' · ' + catalog[rule].name, config(rule, m)),
  weight: w,
});
const examples = () => [
  rawLeg('ema', 'NIFTY', 40),
  rawLeg('channel', 'XAUUSD', 35),
  rawLeg('rsi', 'EURUSD', 25),
];
function warn(msg = '') {
  $('warning').hidden = !msg;
  $('warning').textContent = msg;
  if (msg) $('warning').scrollIntoView({ block: 'nearest' });
}
function changed() {
  warn();
  $('dirty').hidden = !active;
  $('toMix').disabled = $('openLab').disabled = !!active;
  $('savedNote').textContent = '';
}
function setRange(from, to) {
  for (const id of ['start', 'end']) {
    $(id).min = defaults.start;
    $(id).max = defaults.end;
  }
  $('start').value = from;
  $('end').value = to;
}
function ruleOptions() {
  return (
    library.map((v, i) => opt('lib' + i, v.name)).join('') +
    '<optgroup label="Single signals">' +
    Object.entries(catalog)
      .map(([k, v]) => opt(k, v.name))
      .join('') +
    '</optgroup>'
  );
}
function chooseSetup(value, market) {
  return value.startsWith('lib') ? structuredClone(library[+value.slice(3)]) : rawLeg(value, market, 0);
}
function choices(key) {
  const v = base[key];
  if (riskKeys.includes(key))
    return base.market === 'NIFTY'
      ? key === 'stop_pct'
        ? [10, 20, 30]
        : [20, 40, 60]
      : key === 'stop_pct'
        ? [0.1, 0.3, 0.5]
        : [0.2, 0.6, 1];
  if (suggestions[key]) return suggestions[key];
  const step = quantInputs[key]?.[3] === 'any' ? Math.max(0.01, Math.round(v * 20) / 100) : 1;
  return [Math.max(1 * step, v - step), v, v + step].map((n) => Number(n.toFixed(5)));
}
function fillAxis(i) {
  const key = $('axis' + i).value,
    field = $('values' + i);
  field.hidden = field.disabled = !key;
  field.required = !!key;
  field.value = key ? choices(key).join(', ') : '';
  sizeHint();
}
function sizeHint() {
  const n =
    $('values1').value.split(',').length * ($('axis2').value ? $('values2').value.split(',').length : 1);
  $('gridSize').textContent = n + ' combinations · comma-separated values · max 36';
}
function initAxes() {
  const params = [...new Set(base.rules.flatMap((k) => catalog[k].params).concat(riskKeys))];
  const options = params.map((k) => opt(k, axisName(k))).join('');
  $('axis1').innerHTML = options;
  $('axis2').innerHTML = opt('', 'One parameter only') + options;
  $('axis2').value = params[1];
  fillAxis(1);
  fillAxis(2);
  $('assumptions').textContent =
    describe(base) +
    ' · ' +
    base.required +
    ' of ' +
    base.rules.length +
    ' votes · ' +
    base.first_entry +
    '–' +
    base.last_entry +
    ' IST · ' +
    (base.slip ?? (base.market === 'NIFTY' ? 5 : 1)) +
    ' bp per side' +
    (baseCutoff ? ' · Trained through ' + baseCutoff : '') +
    (base.halt ? ' · Halt ' + base.halt + '%' : '') +
    (base.stop_pct ? ' · Stop ' + base.stop_pct + '%' : '') +
    (base.target_pct ? ' · Target ' + base.target_pct + '%' : '');
}
function selectSetup() {
  const choice = chooseSetup($('setup').value, $('market').value);
  base = choice.config;
  baseCutoff = choice.trained_through;
  $('market').value = base.market;
  if ($('setup').value.startsWith('lib')) setRange(base.start, base.end);
  initAxes();
}
$('setup').onchange = selectSetup;
$('market').onchange = () => {
  base.market = $('market').value;
  base.slip = base.market === 'NIFTY' ? 5 : 1;
  if ($('setup').value.startsWith('lib')) {
    base.stop_pct = null;
    base.target_pct = null;
  }
  initAxes();
};
for (const i of [1, 2]) {
  $('axis' + i).onchange = () => fillAxis(i);
  $('values' + i).oninput = sizeHint;
}
function searchInput() {
  if (baseCutoff && $('start').value <= baseCutoff)
    throw Error('This strategy was trained through ' + baseCutoff + '. Choose a later start.');
  const axes = {};
  for (const i of [1, 2]) {
    const k = $('axis' + i).value;
    if (!k) continue;
    if (Object.hasOwn(axes, k))
      throw Error('Choose two different parameters or use one parameter only.');
    axes[k] = $('values' + i)
      .value.split(',')
      .map((s) => {
        if (!s.trim() || !Number.isFinite(Number(s)))
          throw Error('Enter numbers separated by commas for ' + axisName(k) + '.');
        return Number(s);
      });
  }
  return {
    config: { ...base, start: $('start').value, end: $('end').value },
    train_pct: +$('split').value,
    objective: $('objective').value,
    min_trades: +$('minimum').value,
    axes,
  };
}
function total() {
  const sum = legs.reduce((v, r) => v + r.weight, 0);
  $('total').textContent = num(sum) + '%';
  $('total').className = Math.abs(sum - 100) < 1e-7 ? 'ok' : 'bad';
}
function equal() {
  const w = Math.floor(10000 / legs.length);
  legs.forEach((leg, i) => (leg.weight = (w + (i < 10000 - w * legs.length ? 1 : 0)) / 100));
}
function renderLegs() {
  $('addLeg').disabled = legs.length >= 6;
  $('allocations').innerHTML = legs
    .map((leg, i) => {
      const c = leg.config;
      const fixed = !!leg.trained_through;
      return `<section class="leg"><div class="legTop">
 <h3><i class="swatch" style="--shade:${colors[i + 1]}"></i>Strategy ${i + 1}</h3>
 <button type="button" class="iconbtn bare" data-remove="${i}" aria-label="Remove strategy ${i + 1}" ${legs.length === 2 ? 'disabled' : ''}>${icon('x')}</button></div>
 <div class="select"><select data-model="${i}" aria-label="Strategy ${i + 1}"><option value="current">${esc(leg.name)}</option>${ruleOptions()}</select></div>
 <div class="legRow"><div class="select"><select aria-label="Market ${i + 1}" data-market="${i}" ${fixed ? 'disabled' : ''}>${marketOptions}</select></div>
 <div class="weight"><input type="number" aria-label="Weight ${i + 1}" data-weight="${i}" required min="0.01" max="100" step="0.01" value="${leg.weight}"/><span>%</span></div></div>
 <p class="muted">${esc(c.rules.map((k) => summary(c, k)).join(' · '))}${fixed ? ' · Trained through ' + esc(leg.trained_through) : ''}</p></section>`;
    })
    .join('');
  $('allocations')
    .querySelectorAll('[data-market]')
    .forEach((el, i) => (el.value = legs[i].config.market));
  $('mixTerms').textContent =
    'Fixed starting weights · 100-point index. Shared sessions only. The portfolio date range applies to every strategy.';
  total();
}
$('allocations').oninput = (e) => {
  if (e.target.dataset.weight != null) {
    legs[+e.target.dataset.weight].weight = +e.target.value;
    total();
  }
};
$('allocations').onchange = (e) => {
  const el = e.target;
  if (el.dataset.model != null && el.value !== 'current') {
    const i = +el.dataset.model;
    legs[i] = { ...chooseSetup(el.value, legs[i].config.market), weight: legs[i].weight };
    renderLegs();
  }
  if (el.dataset.market != null) {
    const leg = legs[+el.dataset.market],
      c = leg.config;
    c.market = el.value;
    c.slip = c.market === 'NIFTY' ? 5 : 1;
    c.stop_pct = c.target_pct = null;
    leg.name = c.market + ' · ' + describe(c);
    renderLegs();
  }
};
$('allocations').onclick = (e) => {
  const button = e.target.closest('[data-remove]');
  if (button && legs.length > 2) {
    legs.splice(+button.dataset.remove, 1);
    equal();
    renderLegs();
    changed();
  }
};
$('equalize').onclick = () => {
  equal();
  renderLegs();
  changed();
};
$('addLeg').onclick = () => {
  const m = markets.find((m) => !legs.some((l) => l.config.market === m));
  legs.push(rawLeg('macd', m, 1));
  equal();
  renderLegs();
  changed();
};
function mixInput() {
  return {
    legs: structuredClone(legs),
    start: $('start').value,
    end: $('end').value,
    halt: +$('halt').value,
  };
}
function applyMix(data) {
  if (
    !Array.isArray(data?.legs) ||
    data.legs.length < 2 ||
    data.legs.length > 6 ||
    data.legs.some((l) => !known(l.config) || !Number.isFinite(l.weight))
  )
    throw Error('The saved mix is incomplete. Save a valid mix and try again.');
  legs = structuredClone(data.legs);
  setRange(data.start, data.end);
  $('halt').value = data.halt;
  renderLegs();
}
$('saveMix').onclick = () => {
  if (!$('researchForm').reportValidity()) return;
  if (Math.abs(legs.reduce((x, y) => x + y.weight, 0) - 100) > 1e-7)
    return warn('Weights must add up to 100% before saving.');
  if (legs.some((leg) => leg.trained_through && $('start').value <= leg.trained_through))
    return warn('Start after every optimized strategy’s training period.');
  if ($('start').value > $('end').value) return warn('Choose dates in order.');
  if (new Set(legs.map((l) => l.name.trim().toLowerCase())).size !== legs.length)
    return warn('Give each strategy a distinct name.');
  try {
    localStorage.setItem(store, JSON.stringify(mixInput()));
    $('savedNote').textContent = 'Mix saved in this browser.';
  } catch {
    warn('Enable browser storage to save this mix.');
  }
};
$('loadMix').onclick = () => {
  try {
    const data = read('localStorage', store, null);
    if (!data) throw Error('No portfolio saved yet. Save a mix first.');
    applyMix(data);
    changed();
    $('savedNote').textContent = 'Saved mix loaded. Run to update results.';
  } catch (e) {
    warn(e.message);
  }
};

function csv(name, rows) {
  if (!rows?.length) return;
  const header = [...new Set(rows.flatMap((row) => Object.keys(row)))];
  function field(value) {
    let s = value == null ? '' : typeof value === 'object' ? JSON.stringify(value) : String(value);
    if (typeof value === 'string' && /^\s*[=+@-]/.test(s)) s = "'" + s;
    return '"' + s.replaceAll('"', '""') + '"';
  }
  const text = [header, ...rows.map((row) => header.map((k) => row[k]))]
    .map((row) => row.map(field).join(','))
    .join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\uFEFF', text], { type: 'text/csv;charset=utf-8' }));
  a.download = 'research-' + (mix ? 'portfolio' : 'optimizer') + '-' + name + '.csv';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
}
$('exportTable').onclick = () => csv(mix ? 'allocations' : 'training', rowsCsv);
$('exportMatrix').onclick = () => csv('correlations', matrixCsv);
$('tradesCsv').onclick = () => csv('trades', tradesCsv);
$('dailyCsv').onclick = () => csv('daily', dailyCsv);
$('gapsCsv').onclick = () => csv('gaps', gapsCsv);

function table(id, head, rows) {
  $(id).innerHTML =
    '<table><thead><tr>' +
    head.map((h) => '<th scope="col">' + esc(h) + '</th>').join('') +
    '</tr></thead><tbody>' +
    rows.map((row) => '<tr>' + row.map((v) => '<td>' + v + '</td>').join('') + '</tr>').join('') +
    '</tbody></table>';
}
const signed = (n, value) => `<span class="${sign(n)}">${esc(value)}</span>`;
const tag = (i, name) => `<i class="swatch" style="--shade:${colors[i]}"></i>${esc(name)}`;
const params = (r) =>
  Object.entries(r.params)
    .map(([k, v]) => axisName(k) + ' ' + v)
    .join(' · ');
function plot() {
  if (!chartData) return;
  drawChart($('equity'), $('hover'), chartData, 0, mode, {
    day,
    cash: (v, d) => (mix ? num(v, d) : money(v, active.winner.market, d)),
    label: esc,
    color: (i) => colors[i],
  });
  if (mix)
    $('equity').setAttribute(
      'aria-label',
      mode === 'equity' ? 'Portfolio and strategy indices from 100' : 'Percentage below peak index',
    );
}
function chartMode(m) {
  mode = m;
  for (const id of ['drawdown', 'growth']) {
    const match = id === 'drawdown' ? mode === 'drawdown' : mode === 'equity';
    $(id).classList.toggle('active', match);
    $(id).setAttribute('aria-pressed', match);
  }
  plot();
}
$('growth').onclick = () => chartMode('equity');
$('drawdown').onclick = () => chartMode('drawdown');
new ResizeObserver(plot).observe($('equity'));
function coverage(text, warn, halt, trades) {
  $('coverage').className = warn || halt || !trades ? 'caution' : '';
  $('coverage').textContent =
    text +
    (halt ? ' Halt triggered on ' + day(halt) + '.' : '') +
    (!trades ? ' No trades filled. Zero return reflects inactivity.' : '');
}
function showSearch(r) {
  const t = r.test,
    train = r.training,
    m = r.winner.market,
    top = r.ranking[0];
  $('resultTitle').textContent = 'Out-of-sample test · ' + marketName(m);
  $('metrics').innerHTML =
    metric('Net return', pct(t.pct), money(t.net, m) + ' after costs', t.pct) +
    metric('Max drawdown', pct(t.dd), 'Daily closes') +
    metric('Test trades', t.trades, t.trades ? pct(t.win) + ' winners' : 'No fills') +
    metric('Test sessions', t.sessions + ' / ' + t.calendar, 'Included / total');
  const missing = t.calendar - t.sessions;
  coverage(
    day(r.winner.start) +
      ' – ' +
      day(r.winner.end) +
      '. ' +
      (missing
        ? missing + ' sessions excluded for missing prices. Incomplete coverage can bias this result.'
        : 'All test sessions included.'),
    missing,
    t.halt,
    t.trades,
  );
  $('winner').textContent = 'Winner · ' + params(top);
  $('tableTitle').textContent = 'Training results · ' + r.ranking.length + ' combinations';
  const comparable = top.sessions;
  $('tableNote').textContent =
    day(train.start) +
    ' – ' +
    day(train.end) +
    ' · ' +
    comparable +
    ' of ' +
    train.sessions +
    ' training sessions shared by all candidates. Minimum ' +
    r.request.min_trades +
    ' trades. ' +
    {
      profit: 'Highest return wins.',
      adjusted: 'Ranked by return minus drawdown.',
      drawdown: 'Ranked by lowest drawdown.',
    }[r.request.objective] +
    ' Test results were withheld from selection.';
  rowsCsv = r.ranking.map(({ params, ...row }, i) => ({
    rank: row.eligible ? i + 1 : '',
    market: m,
    rules: r.winner.rules.join('+'),
    ...params,
    ...row,
    objective: r.request.objective,
    config: {
      ...r.request.config,
      ...Object.fromEntries(
        Object.entries(params).map(([k, v]) => [k, riskKeys.includes(k) && v === 0 ? null : v]),
      ),
      start: train.start,
      end: train.end,
    },
  }));
  table(
    'table',
    ['Rank', 'Settings', 'Return', 'Net P&L', 'Max DD', 'Trades', 'Win rate', 'Costs'],
    r.ranking.map((s, i) => [
      s.eligible ? i + 1 : 'Below min',
      esc(params(s)),
      signed(s.net, pct(s.pct)),
      money(s.net, m),
      pct(s.dd),
      s.trades,
      pct(s.win),
      money(s.cost, m),
    ]),
  );
  chartData = {
    capital: r.capital,
    days: t.days,
    results: [{ key: marketName(m) + ' · test', curve: t.curve }],
  };
  tradesCsv = t.ledger.map((row) => ({ market: m, ...row }));
  let peak = r.capital;
  dailyCsv = t.days.map((day, i) => {
    const equity = t.curve[i];
    peak = Math.max(peak, equity);
    return {
      day,
      market: m,
      equity,
      net: +(equity - (i ? t.curve[i - 1] : r.capital)).toFixed(2),
      drawdown_pct: +(100 * (1 - equity / peak)).toFixed(6),
    };
  });
  gapsCsv = [
    ...Object.entries(train.excluded).map(([day, reasons]) => ({ day, period: 'training', reasons })),
    ...Object.entries(t.excluded).map(([day, reasons]) => ({ day, period: 'test', reasons })),
  ].sort((a, b) => a.day.localeCompare(b.day));
}
function showPortfolio(r) {
  const n = r.daily.length,
    missing = r.shared - n;
  $('resultTitle').textContent = 'Portfolio performance';
  $('metrics').innerHTML =
    metric('Net return', pct(r.pct), 'Fixed weights', r.pct) +
    metric('Max drawdown', pct(r.dd), 'Daily closes') +
    metric('Final index', num(r.end_index), 'Started at 100') +
    metric('Trades', r.ledger.length, r.active_days + ' active sessions');
  coverage(
    day(r.daily[0].day) +
      ' – ' +
      day(r.daily.at(-1).day) +
      '. ' +
      n +
      ' of ' +
      r.shared +
      ' shared sessions included. ' +
      missing +
      ' missing prices, ' +
      r.unshared.length +
      ' dates outside the shared calendar.',
    missing,
    r.halt,
    r.ledger.length,
  );
  $('tableTitle').textContent = 'Return by strategy';
  $('tableNote').textContent =
    'Contribution is the change in portfolio index points. Each strategy’s P&L is shown at its original size, before weighting. Individual chart lines start at 100 and show unweighted performance.';
  rowsCsv = r.legs.map((leg, i) => ({
    id: i + 1,
    ...leg,
    trained_through: r.request.legs[i].trained_through,
    config: { ...r.request.legs[i].config, start: r.request.start, end: r.request.end },
  }));
  table(
    'table',
    ['Strategy', 'Weight', 'Return', 'Contribution', 'Trades', 'Net P&L', 'Costs', 'Halt'],
    r.legs.map((s, i) => [
      tag(i + 1, i + 1 + '. ' + s.name),
      pct(s.weight),
      signed(s.pct, pct(s.pct)),
      signed(s.contribution, num(s.contribution, 3) + ' pt'),
      s.trades,
      money(s.net, s.market),
      money(s.cost, s.market),
      esc(s.halted),
    ]),
  );
  const labels = r.legs.map((l, i) => i + 1 + '. ' + l.name);
  table(
    'correlations',
    ['Strategy', ...r.legs.map((l, i) => '#' + (i + 1))],
    r.correlation.map((row, i) => [tag(i + 1, labels[i]), ...row.map((v) => num(v, 3))]),
  );
  matrixCsv = r.correlation.map((row, i) => ({
    strategy: labels[i],
    ...Object.fromEntries(row.map((v, j) => [labels[j], v])),
  }));
  chartData = {
    capital: 100,
    days: r.daily.map((d) => d.day),
    results: [
      { key: 'Portfolio', curve: r.daily.map((d) => d.index) },
      ...r.legs.map((leg, i) => {
        let index = 100;
        return {
          key: i + 1 + '. ' + marketName(leg.market),
          curve: r.daily.map((d) => (index += (100 * d.contributions[i]) / leg.weight)),
        };
      }),
    ],
  };
  tradesCsv = r.ledger;
  dailyCsv = r.daily.map(({ contributions, ...d }) => ({
    ...d,
    ...Object.fromEntries(contributions.map((v, i) => [labels[i] + ' (pt)', v])),
  }));
  gapsCsv = [
    ...Object.entries(r.excluded).map(([day, reasons]) => ({ day, reasons })),
    ...r.unshared.map((day) => ({ day, reasons: 'No shared session' })),
  ].sort((a, b) => a.day.localeCompare(b.day));
}
function display(data) {
  active = data;
  $('dirty').hidden = true;
  $('toMix').disabled = $('openLab').disabled = false;
  $('handoff').hidden = mix;
  $('matrix').hidden = !mix;
  $('table').classList.toggle('ranked', !mix);
  if (mix) showPortfolio(data);
  else showSearch(data);
  $('legend').innerHTML = chartData.results.map((r, i) => '<span>' + tag(i, r.key) + '</span>').join('');
  $('gapCount').textContent = gapsCsv.length + ' dates excluded across this run';
  $('gapsCsv').disabled = !gapsCsv.length;
  $('tradesCsv').disabled = !tradesCsv.length;
  $('logTitle').textContent =
    (mix ? 'Portfolio' : 'Test') +
    ' trades · ' +
    (tradesCsv.length > 20 ? 'last 20 of ' : '') +
    tradesCsv.length;
  table(
    'trades',
    ['Date', 'Market', 'Side', 'Entry', 'Exit', 'Reason', 'Costs', 'Net P&L'],
    tradesCsv
      .slice(-20)
      .reverse()
      .map((t) => [
        day(t.day),
        (mix ? '#' + t.leg + ' · ' : '') + marketName(t.market),
        esc(t.side),
        esc(t.entry),
        esc(t.exit),
        esc(t.reason),
        money(t.cost, t.market),
        signed(t.pnl, money(t.pnl, t.market)),
      ]),
  );
  $('results').hidden = false;
  chartMode('equity');
}

let ranges = {},
  pendingMix;
function busy(value) {
  $('researchForm').inert = value;
  $('run').disabled = $('runAgain').disabled = $('resetResearch').disabled = value;
  $('busy').hidden = !value;
  $('busy').textContent = mix
    ? 'Aligning sessions and pricing positions…'
    : 'Comparing training settings, then testing one winner…';
  for (const id of ['run', 'runAgain'])
    $(id).innerHTML = icon('play') + (value ? 'Running…' : mix ? 'Run portfolio' : 'Run search');
}
async function run(scroll = false) {
  const id = ++requestId;
  warn();
  try {
    const body = mix ? mixInput() : searchInput();
    busy(true);
    const response = await fetch('/api/research/' + (mix ? 'portfolio' : 'optimize'), {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Workspace': sid },
      body: JSON.stringify(body),
    });
    const result = await response.json();
    if (id !== requestId) return;
    if (!response.ok) throw Error(result.error || 'Backtest failed. Check the settings.');
    display(result);
    if (scroll) requestAnimationFrame(() => $('results').scrollIntoView({ block: 'start' }));
  } catch (e) {
    if (id === requestId) warn(e.message);
  } finally {
    if (id === requestId) busy(false);
  }
}
$('researchForm').onsubmit = (e) => {
  e.preventDefault();
  run(true);
};
$('researchForm').oninput = changed;
$('resetResearch').onclick = () => {
  setRange(defaults.start, defaults.end);
  if (mix) {
    legs = examples();
    $('halt').value = 0;
    renderLegs();
  } else {
    $('split').value = 70;
    $('minimum').value = 10;
    $('objective').value = 'profit';
    $('market').value = 'NIFTY';
    $('setup').value = 'ema';
    selectSetup();
  }
  changed();
};
$('openLab').onclick = () => {
  try {
    sessionStorage.setItem(
      'strata.winner',
      JSON.stringify({ config: active.winner, trained_through: active.training.end }),
    );
    location.href = '/quant?winner=1';
  } catch {
    warn('Enable browser storage to inspect this winner.');
  }
};
$('toMix').onclick = () => {
  const c = active.winner;
  const name = (
    'Optimized · ' +
    c.market +
    ' · ' +
    describe(c) +
    ' · ' +
    Object.values(active.ranking[0].params).join('/')
  ).slice(0, 80);
  if (legs.some((l) => l.name === name))
    return warn('That winner is already in the portfolio. Remove it before adding it again.');
  if (legs.length >= 6) return warn('Remove a strategy from the portfolio first. Six is the maximum.');
  const selected = template(name, c, active.training.end);
  const other = legs.filter((l) => l.trained_through);
  const start = [c.start, ...other.map((l) => l.config.start)].sort().at(-1);
  const end = [c.end, ...other.map((l) => l.config.end)].sort()[0];
  if (start > end)
    return warn('These winners have no overlapping test period. Remove the previous winner first.');
  legs.push(selected);
  equal();
  pendingMix = [start, end];
  location.hash = 'portfolio';
};
$('help').onclick = () => $('guide').showModal();
$('closeGuide').onclick = () => $('guide').close();
function switchMode(first = false) {
  if (!first) ranges[mix] = [$('start').value, $('end').value];
  mix = location.hash === '#portfolio';
  active = chartData = null;
  $('results').hidden = true;
  $('dirty').hidden = true;
  $('savedNote').textContent = '';
  $('heading').textContent = mix ? 'Portfolio backtest' : 'Strategy optimizer';
  $('subtitle').textContent = mix
    ? 'Combine strategies on shared dates and measure their contribution to risk and return.'
    : 'Compare settings on earlier sessions, then test the winner on later dates.';
  document.title = $('heading').textContent + ' · Strata';
  for (const [id, hide] of [
    ['searchForm', mix],
    ['splitBox', mix],
    ['mixForm', !mix],
    ['haltBox', !mix],
  ]) {
    $(id).hidden = hide;
    for (const el of $(id).querySelectorAll('select,input')) el.disabled = hide || el.hidden;
  }
  $(mix ? 'optimizerLink' : 'portfolioLink').removeAttribute('aria-current');
  $(mix ? 'portfolioLink' : 'optimizerLink').setAttribute('aria-current', 'page');
  if (mix) renderLegs();
  setRange(...(pendingMix || ranges[mix] || [defaults.start, defaults.end]));
  pendingMix = null;
  window.scrollTo(0, 0);
  run();
}
async function init() {
  defaults = (await (await fetch('/api/quant')).json()).defaults;
  const transfer = read('sessionStorage', 'strata.researchDraft', null);
  const draft = transfer?.config || transfer;
  if (known(draft)) {
    library.push(
      template(
        ('Quant Lab · ' + draft.market + ' · ' + describe(draft)).slice(0, 80),
        draft,
        transfer.trained_through,
      ),
    );
    sessionStorage.removeItem('strata.researchDraft');
    ranges[false] = [draft.start, draft.end];
  }
  const saved = read('localStorage', 'strata.lab.v1', []);
  if (Array.isArray(saved))
    for (const v of saved)
      if (known(v?.cfg) && typeof v.name === 'string')
        library.push(template(v.name.slice(0, 80), v.cfg, v.trained_through));
  $('market').innerHTML = marketOptions;
  $('setup').innerHTML = ruleOptions();
  $('setup').value = known(draft) ? 'lib0' : 'ema';
  selectSetup();
  legs = examples();
  if (location.hash === '#portfolio' && known(draft)) {
    legs[0] = { ...structuredClone(library[0]), weight: 40 };
    ranges[true] = [draft.start, draft.end];
  }
  $('optimizerLink').onclick = (e) => {
    e.preventDefault();
    if (mix) location.hash = 'optimizer';
  };
  window.onhashchange = () => switchMode();
  switchMode(true);
}
init().catch((e) => {
  $('busy').hidden = true;
  warn('Could not load the research settings. ' + e.message);
});

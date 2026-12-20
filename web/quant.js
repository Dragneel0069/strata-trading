import { catalog, summary } from './catalog.js';
import { quantInputs } from './rules.js';
import { drawChart, palette } from './quant-chart.js';

const $ = (id) => document.getElementById(id);
const icon = (name) =>
  `<svg class="icon" aria-hidden="true"><use href="/static/icons.svg#${name}"/></svg>`;
for (const i of document.querySelectorAll('[data-icon]')) i.outerHTML = icon(i.dataset.icon);
const inputs = {
  ...quantInputs,
  fast: ['Fast EMA', 2, 499, 1],
  slow: ['Slow EMA', 3, 500, 1],
  period: ['Period', 2, 500, 1],
  lower: ['Lower', 1, 99, 'any'],
  upper: ['Upper', 1, 99, 'any'],
  nr_length: ['Lookback', 2, 50, 1],
  adx_floor: ['Minimum ADX', 1, 99, 'any'],
  squeeze_bars: ['Minimum bars', 1, 40, 1],
};
const templates = {
  revert: ['Mean reversion', ['rsi', 'bollinger'], 2],
  trend: ['Trend confirmation', ['ema', 'macd', 'regression'], 2],
  strength: ['Trend strength', ['efficiency', 'keltner'], 2],
  volatility: ['Volatility breakout', ['nr7', 'squeeze', 'adx'], 2],
  morning: ['Opening momentum', ['orb', 'roc'], 2],
  retest: ['Structure & trend', ['bos', 'ema'], 2],
  single: ['Single signal', ['ema'], 1],
};
const fields = [
  'market',
  'start',
  'end',
  'expiry',
  'first_entry',
  'last_entry',
  'slip',
  'halt',
  'stop_pct',
  'target_pct',
  'required',
];
let defaults,
  draft,
  result,
  selected = 0,
  page = 0,
  mode = 'equity',
  saved = [],
  sid;
const storeKey = 'strata.lab.v1';
const esc = (v) =>
  String(v)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
const opt = (value, label = value, disable = false) =>
  `<option value="${value}" ${disable ? 'disabled' : ''}>${label}</option>`;
const numeric = (v) => (Number.isFinite(v) ? v : '');
const day = (d, year = true) =>
  new Date(d + 'T00:00:00Z').toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    ...(year ? { year: 'numeric' } : {}),
    timeZone: 'UTC',
  });
const tone = (v) => (v < 0 ? 'neg' : v > 0 ? 'pos' : '');
const percent = (v) => (v == null ? '—' : v.toFixed(2) + '%');
const nifty = () => result.config.market === 'NIFTY';
const cash = (n, digits = 2) =>
  n == null
    ? '—'
    : (n < 0 ? '−' : '') +
      (nifty() ? '₹' : '$') +
      Math.abs(n).toLocaleString(nifty() ? 'en-IN' : 'en-US', {
        minimumFractionDigits: digits,
        maximumFractionDigits: digits,
      });
const quote = (n) =>
  n == null
    ? '—'
    : n.toFixed(
        nifty() ? 2 : result.config.market === 'USDJPY' || result.config.market === 'USDINR' ? 4 : 6,
      );
const marketName = (m) => (m === 'NIFTY' ? 'NIFTY options' : m.slice(0, 3) + '/' + m.slice(3));
const label = (k) => (k === 'combined' ? 'Combined signal' : catalog[k].name);
const color = (i) => palette[result.results.length === 1 ? 1 : i];
const current = () => result.results[selected];
function modal(title, html) {
  $('modalTitle').textContent = title;
  $('content').innerHTML = html;
  if (!$('modal').open) $('modal').showModal();
}
$('closeModal').onclick = () => $('modal').close();
function error(msg = '') {
  $('problem').textContent = msg;
  $('problem').hidden = !msg;
  if (msg) $('problem').scrollIntoView({ block: 'nearest' });
}
function updateMarket() {
  const option = draft.market === 'NIFTY';
  $('contracts').hidden = !option;
  $('riskHint').textContent = option
    ? 'Stops use the option premium. Stops, targets and common dates require complete five-minute candles.'
    : 'Stops and targets use the adjusted entry price. Common dates exclude missing data for every strategy.';
  $('fx').hidden = option;
  $('assumptions').textContent =
    (option
      ? '₹1,00,000 start · 1 lot · fees added separately.'
      : draft.market === 'XAUUSD'
        ? '$10,000 start · 1 oz of spot gold.'
        : '$10,000 start · ~$9,500 per trade.') +
    ' 1 bp = 0.01%. A halt of 0 disables the limit. Fixed sizing can exhaust capital.';
}
function controls() {
  const count = draft.rules.length;
  $('ruleList').innerHTML = draft.rules
    .map((k, i) => {
      const rule = catalog[k],
        groups = new Map();
      for (const [id, v] of Object.entries(catalog)) {
        if (!groups.has(v.group)) groups.set(v.group, []);
        groups.get(v.group).push(opt(id, v.name, id !== k && draft.rules.includes(id)));
      }
      const desc = rule.description.replace(/ Exit [^.]*\./g, '').replace(' Hold between levels.', '');
      return `<div class="rule" style="--shade:${palette[i + 1]}"><div class="ruleTop">
 <label for="rule${i}" class="badge">${i + 1}</label>
 <div class="select"><select aria-label="Signal ${i + 1}" id="rule${i}" data-rule="${i}">${[...groups].map(([g, x]) => `<optgroup label="${g}">${x.join('')}</optgroup>`).join('')}</select></div>
 ${count > 1 ? `<button type="button" data-remove="${i}" class="bare iconbtn" aria-label="Remove signal ${i + 1}">${icon('x')}</button>` : ''}
 </div><details><summary>${icon(rule.params.length ? 'sliders-horizontal' : 'info')}<span id="setting${i}">${summary(draft, k)}</span>${icon('chevron-down')}</summary>
 <p class="hint">${desc}</p>
 ${
   rule.params.length
     ? `<div class="double">${rule.params
         .map((p) => {
           const [name, min, max, step, unit] = inputs[p];
           return `<div><label for="${p}">${name}${unit ? ' · ' + unit : ''}</label><input id="${p}" data-param="${i}" type="number" required min="${min}" max="${max}" step="${step}" value="${numeric(draft[p])}"/></div>`;
         })
         .join('')}</div>`
     : ''
 }</details></div>`;
    })
    .join('');
  draft.rules.forEach((k, i) => ($('rule' + i).value = k));
  $('add').hidden = count === 3;
  $('voteBox').hidden = count === 1;
  $('required').innerHTML = draft.rules
    .map((_, i) =>
      opt(
        i + 1,
        i + 1 === count
          ? count === 2
            ? 'Both signals agree'
            : `All ${count} signals agree`
          : i === 0
            ? 'Any signal · ties skipped'
            : 'At least 2 of 3 agree',
      ),
    )
    .join('');
  $('required').value = draft.required;
  $('logic').textContent =
    'Votes must align on the same five-minute bar. Ties are skipped. One entry per session.';
}
function fresh() {
  return { ...defaults, rules: [...defaults.rules], slip: 5 };
}
let trainedThrough = null,
  resultCutoff = null;
function setDraft(c, preset = 'custom', cutoff = null) {
  trainedThrough = cutoff;
  draft = { ...defaults, ...structuredClone(c) };
  $('coverageMode').value = draft.coverage;
  $('template').value = preset;
  controls();
  for (const id of fields) $(id).value = draft[id];
  updateMarket();
  changed();
}
function changed() {
  error();
  $('changed').hidden = !result || JSON.stringify(draft) === JSON.stringify(result.config);
}
function setRules(keys, required = Math.min(keys.length, draft.required)) {
  for (const k of draft.rules)
    if (!keys.includes(k)) for (const p of catalog[k].params) draft[p] = defaults[p];
  draft.rules = keys;
  draft.required = required;
  $('template').value = 'custom';
  controls();
  changed();
}
$('ruleList').onclick = (e) => {
  const btn = e.target.closest('[data-remove]');
  if (btn) setRules(draft.rules.filter((_, i) => i !== +btn.dataset.remove));
};
$('add').onclick = () => {
  const k = Object.keys(catalog).find((k) => !draft.rules.includes(k));
  setRules([...draft.rules, k]);
  $('rule' + (draft.rules.length - 1)).focus();
};
$('builder').addEventListener(
  'invalid',
  (e) => {
    const box = e.target.closest('details');
    if (box) box.open = true;
  },
  true,
);
$('builder').oninput = (e) => {
  const t = e.target;
  if (t.dataset.param !== undefined) {
    const i = +t.dataset.param;
    draft[t.id] = t.valueAsNumber;
    $('setting' + i).textContent = t.validity.valid
      ? summary(draft, draft.rules[i])
      : 'Check parameters';
    $('template').value = 'custom';
  } else if (t.id === 'coverageMode') {
    draft.coverage = t.value;
  } else if (fields.includes(t.id)) {
    draft[t.id] =
      t.type === 'number'
        ? t.value === ''
          ? null
          : t.valueAsNumber
        : t.id === 'required'
          ? +t.value
          : t.value;
    if (t.id === 'market') {
      draft.slip = t.value === 'NIFTY' ? 5 : 1;
      $('slip').value = draft.slip;
      draft.expiry = $('expiry').value = 'nearest';
      updateMarket();
    }
    if (t.id === 'required') $('template').value = 'custom';
  } else return;
  changed();
};
$('ruleList').onchange = (e) => {
  if (e.target.dataset.rule === undefined) return;
  const keys = [...draft.rules];
  keys[+e.target.dataset.rule] = e.target.value;
  setRules(keys);
};
$('template').onchange = () => {
  const name = $('template').value;
  const [, keys, n] = templates[name];
  for (const p of Object.keys(inputs)) draft[p] = defaults[p];
  setRules([...keys], n);
  $('template').value = name;
};
$('reset').onclick = () => setDraft(fresh(), 'revert');
$('revert').onclick = () => setDraft(result.config, 'custom', resultCutoff);
function setBusy(v) {
  $('builder').inert = v;
  for (const id of ['save', 'saved', 'execute', 'runAgain']) $(id).disabled = v;
  $('busy').hidden = !v;
  $('execute').innerHTML = icon('play') + (v ? 'Running…' : 'Run backtest');
}
async function request(payload) {
  const reply = await fetch(
    '/api/quant',
    payload
      ? {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Workspace': sid },
          body: JSON.stringify(payload),
        }
      : {},
  );
  if (!reply.headers.get('content-type')?.includes('application/json'))
    throw Error('Could not reach Strata. Refresh the page and try again.');
  const data = await reply.json();
  if (!reply.ok) throw Error(data.error || 'Unable to run this setup.');
  return data;
}
async function run(scroll) {
  error();
  setBusy(true);
  $('busy').textContent = 'Replaying five-minute sessions…';
  try {
    const data = await request(draft);
    result = data;
    resultCutoff = trainedThrough;
    $('last').hidden = false;
    $('changed').hidden = true;
    choose(0);
    if (scroll && (innerWidth <= 830 || $('output').getBoundingClientRect().top < 0))
      $('output').scrollIntoView({ block: 'start' });
  } catch (e) {
    error(e.message);
  } finally {
    setBusy(false);
  }
}
$('builder').onsubmit = (e) => {
  e.preventDefault();
  run(true);
};
function persist(next) {
  try {
    localStorage.setItem(storeKey, JSON.stringify(next));
    saved = next;
    countSaved();
    return true;
  } catch {
    modal('Storage unavailable', '<p>Enable browser storage to keep strategies on this device.</p>');
    return false;
  }
}
function countSaved() {
  $('saveCount').textContent = saved.length ? '(' + saved.length + ')' : '';
}
$('save').onclick = () => {
  if (!$('builder').reportValidity()) return;
  modal(
    'Save setup',
    `<form id="saveForm"><div><label for="nickname">Strategy name</label><input id="nickname" maxlength="60" placeholder="My strategy" required pattern=".*\\S.*" /></div><p class="hint">Saves these settings in this browser. Saving with the same name replaces the previous setup.</p><button class="primary">Save setup</button></form>`,
  );
  $('nickname').value =
    marketName(draft.market) +
    ' · ' +
    ($('template').value === 'custom'
      ? draft.rules.map(label).join(' + ')
      : $('template').selectedOptions[0].textContent
    ).slice(0, 40);
  $('nickname').select();
  $('saveForm').onsubmit = (e) => {
    e.preventDefault();
    const name = $('nickname').value.trim();
    if (
      persist([
        { name, cfg: structuredClone(draft), trained_through: trainedThrough },
        ...saved.filter((o) => o.name !== name),
      ])
    )
      $('modal').close();
  };
};
function library() {
  modal(
    'My strategies',
    saved
      .map(
        ({ name, cfg }, i) =>
          `<div class="library"><button data-load="${i}"><b>${esc(name)}</b><span class="hint">${marketName(cfg.market)} · ${cfg.rules.map(label).join(' + ')}</span></button><button type="button" class="iconbtn bare" aria-label="Delete ${esc(name)}" data-delete="${i}">${icon('x')}</button></div>`,
      )
      .join('') +
      '<p class="hint">Choose a saved setup to load its rules and dates. Use Run backtest to refresh results. Setups stay in this browser.</p>',
  );
  for (const btn of $('content').querySelectorAll('[data-load]'))
    btn.onclick = () => {
      const item = saved[+btn.dataset.load];
      setDraft(item.cfg, 'custom', item.trained_through);
      $('modal').close();
    };
  for (const btn of $('content').querySelectorAll('[data-delete]'))
    btn.onclick = () => {
      const i = +btn.dataset.delete;
      if (
        confirm('Delete “' + saved[i].name + '” from this browser?') &&
        persist(saved.filter((_, index) => index !== i))
      )
        library();
    };
}
$('saved').onclick = library;

function metric(title, value, foot, cls = '') {
  return `<div><span>${title}</span><strong class="${cls}">${value}</strong><small>${foot}</small></div>`;
}
function chart() {
  if (!result || $('last').hidden) return;
  drawChart($('equity'), $('hover'), result, selected, mode, { cash, day, label, color });
}
new ResizeObserver(chart).observe($('figure'));
function choose(i) {
  selected = i;
  page = 0;
  $('filter').value = 'all';
  const { config: c, days, results, capital } = result;
  const r = current(),
    count = c.rules.length;
  $('title').textContent =
    label(r.key) + (r.key === 'combined' ? ' · ' + c.required + ' of ' + count : '');
  $('context').textContent = [
    marketName(c.market),
    '·',
    day(days[0]),
    '–',
    day(days.at(-1)),
    '·',
    days.length + ' sessions',
  ].join(' ');
  const priced = r.trades + r.missed;
  $('stats').innerHTML =
    metric(
      'Net P&L',
      r.trades ? cash(r.net, 0) : '—',
      r.trades ? percent(r.pct) + ' return' : 'No fills',
      tone(r.net),
    ) +
    metric('Win rate', percent(r.win), r.ledger.filter((t) => t.pnl > 0).length + ' winning trades') +
    metric('Max drawdown', r.trades ? percent(r.dd) : '—', 'Session close') +
    metric('Trades', r.trades, priced ? r.missed + ' excluded' : 'No signals');
  const key = (j) => `<i class="swatch" style="--shade:${color(j)}"></i>${label(results[j].key)}`;
  $('keys').innerHTML = results
    .map(
      (s, j) => `<button type="button" data-select="${j}" aria-pressed="${i === j}">${key(j)}</button>`,
    )
    .join('');
  $('rows').innerHTML = results
    .map(
      (s, j) =>
        `<tr data-select="${j}" class="${i === j ? 'chosen' : ''}"><td><button type="button" aria-pressed="${i === j}">${key(j)}</button></td><td>${s.trades}</td><td>${s.missed}</td><td>${percent(s.win)}</td><td>${s.trades ? percent(s.dd) : '—'}</td><td class="${tone(s.net)}">${s.trades ? cash(s.net) : '—'}</td><td class="${tone(s.net)}">${s.trades ? percent(s.pct) : '—'}</td></tr>`,
    )
    .join('');
  const notes = [];
  if (!priced) notes.push('No signals in this window. Try a longer time range or adjust the rules.');
  if (r.missed)
    notes.push(r.missed + ' of ' + priced + ' signals excluded. See the signal log for details.');
  if (c.stop_pct || c.target_pct)
    notes.push(
      r.stopped +
        ' stops · ' +
        r.targets +
        ' targets · ' +
        cash(r.risk_delta) +
        ' vs time exits on the same trades',
    );
  if (nifty() && c.expiry === 'mixed') notes.push(`${r.fallback} fills used an alternate expiry.`);
  if (c.market === 'USDINR') notes.push('Partial USD/INR history from 29 Sep 2026.');
  if (r.halt) notes.push('Drawdown halt reached on ' + day(r.halt) + '.');
  if (r.dd >= 100 || r.curve.some((x) => x <= 0))
    notes.push('Fixed sizing continued despite depleted capital.');
  $('coverage').innerHTML =
    `<div>${icon('info')}<span>${cash(capital, 0)} start · ${cash(r.cost)} costs · ${c.first_entry}–${c.last_entry} IST entries · ${nifty() ? (c.expiry === 'nearest' ? 'Nearest expiry' : 'Mixed expiries') : c.market === 'XAUUSD' ? 'Spot gold · 1 oz' : 'Indicative FX'}</span></div>` +
    (notes.length
      ? `<div class="notice">${icon('circle-alert')}<span>${notes.join(' ')}</span></div>`
      : '');
  $('filter').querySelector('[value=fallback]').disabled = !nifty() || c.expiry !== 'mixed';
  renderLedger();
  validation();
  chart();
}
for (const id of ['rows', 'keys'])
  $(id).onclick = (e) => {
    const el = e.target.closest('[data-select]');
    if (el) choose(+el.dataset.select);
  };
$('metric').onclick = (e) => {
  const btn = e.target.closest('button');
  if (!btn) return;
  mode = btn.dataset.mode;
  for (const b of $('metric').children) b.classList.toggle('active', b === btn);
  chart();
};
const filtered = () => {
  const status = $('filter').value;
  return current()
    .ledger.filter(
      (r) =>
        status === 'all' ||
        (['sl', 'tp', 'time'].includes(status)
          ? r.reason === status
          : status === 'unpriced'
            ? r.status !== 'filled'
            : status === 'fallback'
              ? r.fallback
              : r.status === 'filled'),
    )
    .reverse();
};
const priceSources = {
  xau: 'Archived spot XAU/USD',
  tt: 'India index options · 1 min',
  ub: 'Upstox via umangbhm · 1 min',
  mb: 'Upstox via manishbaliii · 1 min',
  kite: 'Kite archive · 1 min',
  active: 'Upstox · 5 min',
  ticks: 'Kite tick archive',
  OANDA: 'OANDA-labelled archive',
  Yahoo: 'Yahoo Finance',
};
const side = (t) => [t.strike, t.side, t.fallback ? '*' : ''].filter(Boolean).join(' ');
function renderLedger() {
  const entries = filtered(),
    offset = 8 * page;
  $('ledger').innerHTML =
    entries
      .slice(offset, offset + 8)
      .map(
        (r, j) =>
          `<tr data-log="${offset + j}"><td><button type="button">${day(r.day)}</button></td><td>${side(r)}</td><td>${r.entry}</td><td>${r.exit}${r.reason === 'sl' ? ' · SL' : r.reason === 'tp' ? ' · TP' : ''}</td>${r.status === 'filled' ? `<td>${quote(r.buy)}</td><td>${quote(r.sell)}</td><td class="${tone(r.pnl)}">${cash(r.pnl)}</td>` : `<td colspan="3" class="warn">${r.status}</td>`}<td>${icon('chevron-right')}</td></tr>`,
      )
      .join('') || '<tr><td colspan="8" class="empty">No signals match this filter.</td></tr>';
  $('count').textContent = entries.length
    ? `${offset + 1}–${Math.min(offset + 8, entries.length)} of ${entries.length}`
    : '0 signals';
  $('prev').disabled = page === 0;
  $('next').disabled = offset + 8 >= entries.length;
  $('exportTrades').disabled = !entries.length;
}
$('prev').onclick = () => {
  page--;
  renderLedger();
};
$('next').onclick = () => {
  page++;
  renderLedger();
};
$('filter').onchange = () => {
  page = 0;
  renderLedger();
};
function pair(title, value) {
  return `<div class="pair"><span>${title}</span><b>${value}</b></div>`;
}
$('ledger').onclick = (e) => {
  const el = e.target.closest('[data-log]');
  if (!el) return;
  const t = filtered()[+el.dataset.log],
    c = result.config;
  const votes = t.votes
    .map((v, i) =>
      pair(
        catalog[c.rules[i]].name,
        `<span class="${tone(v)}">${['Bearish', 'Neutral', 'Bullish'][v + 1]}</span>`,
      ),
    )
    .join('');
  modal(
    day(t.day) + ' · ' + side(t),
    `<h3>${label(current().key)} · ${marketName(c.market)}</h3><p>${t.signal_bar}–${t.entry} IST signal bar · close ${quote(t.signal_close)}</p>${votes}` +
      (current().key === 'combined'
        ? `<p>At least ${c.required} of ${c.rules.length} votes required.</p>`
        : `<p>Only ${label(current().key)} determines this trade. Other votes are shown for context.</p>`) +
      (t.expiry ? pair('Expiry', day(t.expiry) + (t.fallback ? ' · alternate' : '')) : '') +
      pair('Price source', priceSources[t.source] || t.source || 'Unavailable') +
      (t.reason
        ? pair('Exit rule', { sl: 'Stop loss', tp: 'Target', time: 'Session close' }[t.reason])
        : '') +
      pair('Entry / exit bar', t.entry + ' / ' + t.exit + ' IST') +
      (t.entry_print && t.exit_print
        ? pair('Observed prints', t.entry_print + ' / ' + t.exit_print)
        : '') +
      (t.status !== 'filled'
        ? `<p class="warn">Skipped · ${t.status}. No P&amp;L recorded.</p>`
        : pair('Units', t.qty) +
          pair('Raw entry / exit', quote(t.raw_entry) + ' / ' + quote(t.raw_exit)) +
          pair('Adjusted entry / exit', quote(t.buy) + ' / ' + quote(t.sell)) +
          pair('Total costs incl. fees', cash(t.cost)) +
          pair('Net P&L', cash(t.pnl))) +
      pair('Closing balance', cash(t.equity)),
  );
};
function csv(name, rows) {
  const cols = [...new Set(rows.flatMap(Object.keys))];
  const encode = (v) => '"' + String(v ?? '').replaceAll('"', '""') + '"';
  const text = [cols.join(','), ...rows.map((o) => cols.map((k) => encode(o[k])).join(','))].join(
    '\r\n',
  );
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob(['\uFEFF', text], { type: 'text/csv;charset=utf-8' }));
  a.download = `Strata-${result.config.market}-${name}.csv`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
function metadata() {
  const { rules, ...cfg } = result.config;
  return {
    ...cfg,
    rules: rules.join(' + '),
    currency: nifty() ? 'INR' : 'USD',
    initial_capital: result.capital,
    timezone: 'Asia/Kolkata',
    sessions: result.days.length,
  };
}
$('exportResults').onclick = () =>
  csv(
    'comparison',
    result.results.map(({ ledger, curve, ...r }) => ({ ...r, ...metadata() })),
  );
$('exportTrades').onclick = () =>
  csv(
    current().key,
    filtered().map(({ day, buy, sell, votes, expiry, ...t }) => ({
      day,
      key: current().key,
      side: t.side,
      status: t.status,
      signal_bar: t.signal_bar,
      signal_close: t.signal_close,
      entry: t.entry,
      exit: t.exit,
      exit_reason: t.reason,
      matched_time_exit_pnl: t.baseline_pnl,
      contract_expiry: expiry,
      strike: t.strike,
      token: t.token,
      fallback: t.fallback,
      source: t.source,
      entry_print: t.entry_print,
      exit_print: t.exit_print,
      qty: t.qty,
      raw_entry: t.raw_entry,
      raw_exit: t.raw_exit,
      adjusted_entry: buy,
      adjusted_exit: sell,
      fees: t.fees,
      cost: t.cost,
      pnl: t.pnl,
      equity: t.equity,
      ...Object.fromEntries(votes.map((v, i) => ['vote_' + result.config.rules[i], v])),
      ...metadata(),
    })),
  );
$('help').onclick = $('method').onclick = () =>
  modal(
    'How Quant Lab works',
    `
<h3>Build a rule</h3><p>Choose a starting point or a single signal. Open the settings beneath a signal to change its parameters. Set how many signals must agree. A tied vote is skipped. Each comparison runs independently. Select a chart label or table row to see that strategy’s signal log.</p>
<h3>Execution</h3><p>Indicators start fresh at 09:15 IST every day. The first eligible five-minute close determines direction. Entry uses the next bar open and the scheduled exit uses the 15:15 IST open unless an earlier stop or target triggers. The log lists planned times. A missing entry or exit skips that signal for the day. Missing prices can bias results.</p>
<h3>NIFTY 50 options</h3><p>Buy one lot of the nearest listed at-the-money call for bullish signals or put for bearish signals. Strike uses the index close. Both trades exit the same contract. Mixed expiries can use an archived later contract (*) if the nearest entry is unavailable. Public Upstox, Kite and tick data supply premiums. Some ticks are a few seconds after the target. NSE contract files identify listings.</p>
<p>Default slippage is 5 basis points per side with adverse ₹0.05 tick rounding. Estimated fees include ₹20 per order, transaction charges, GST, stamp duty and date-dependent STT.</p>
<h3>Spot gold and forex</h3><p>XAU/USD uses one ounce of spot gold. Forex trades go long or short with roughly $9,500 exposure and 1 basis point of adverse costs per side by default. Prices are indicative, from OANDA-labelled public data and Yahoo Finance. Vantage execution and variable spreads can differ. USD/INR history is partial.</p>
<h3>Risk and data limits</h3><p>Fixed size ignores funding limits. Drawdowns use daily balances and can exceed 100%. A positive halt stops future entries after the limit is reached. The loss on the triggering trade can exceed the limit. Optional stops and targets use five-minute highs and lows. An opening gap fills at the open. Stops take priority when both levels are crossed in one bar. The 15:15 candle contributes only its open.</p><p>The archive spans 19 Dec 2025 to 18 Dec 2026. Templates illustrate rules. Testing many settings on the same data can overfit. Reserve separate dates for validation.</p>
<a class="link" href="/static/intraday/report.html">See the study and data sources ↗</a>`,
  );
async function start() {
  const config = await request();
  defaults = config.defaults;
  sid = crypto.randomUUID().replaceAll('-', '');
  try {
    if (/^[a-f0-9]{32}$/.test(localStorage.strataId)) sid = localStorage.strataId;
    else localStorage.strataId = sid;
    saved = JSON.parse(localStorage.getItem(storeKey) || '[]').filter(
      ({ name, cfg }) =>
        typeof name === 'string' &&
        typeof cfg.market === 'string' &&
        Array.isArray(cfg.rules) &&
        cfg.rules.every((k) => Object.hasOwn(catalog, k)) &&
        Object.keys(defaults).every((k) => typeof defaults[k] !== 'number' || Number.isFinite(cfg[k])),
    );
  } catch {
    saved = [];
  }
  countSaved();
  for (const id of ['start', 'end']) {
    $(id).min = defaults.start;
    $(id).max = defaults.end;
  }
  for (const id of ['first_entry', 'last_entry'])
    $(id).innerHTML = config.times.map((t) => opt(t)).join('');
  $('template').innerHTML =
    Object.entries(templates)
      .map(([k, [name]]) => opt(k, name))
      .join('') + opt('custom', 'Custom setup', true);
  const q = new URLSearchParams(location.search),
    k = q.get('rule'),
    m = q.get('market'),
    c = fresh();
  if (q.has('winner')) {
    const serialized = sessionStorage.getItem('strata.winner');
    if (serialized) {
      const w = JSON.parse(serialized);
      setDraft(w.config || w, 'custom', w.trained_through);
      await run(false);
      return;
    }
  }
  if ([...$('market').options].some((o) => o.value === m)) {
    c.market = m;
    c.slip = m === 'NIFTY' ? 5 : 1;
  } else if (m) {
    setDraft(c, 'revert');
    setBusy(false);
    error(
      'That market is unavailable in the five-minute archive. Choose an available market, then run a backtest.',
    );
    return;
  }
  if (k && !Object.hasOwn(catalog, k)) {
    setDraft(c, 'revert');
    setBusy(false);
    error('This signal needs data outside the five-minute archive. Choose another signal.');
    return;
  }
  if (Object.hasOwn(catalog, k)) {
    c.rules = [k];
    c.required = 1;
    for (const p of catalog[k].params) if (q.has(p) && Number.isFinite(+q.get(p))) c[p] = +q.get(p);
    setDraft(c);
  } else setDraft(c, 'revert');
  await run(false);
}
start().catch((e) => {
  error(e.message);
  $('busy').hidden = true;
});

function validation() {
  const v = result.validation;
  const n = Object.keys(result.excluded).length;
  const kept = result.days.length - n;
  $('excludedDates').textContent = n ? 'Download ' + n + ' excluded dates' : 'No dates excluded';
  $('excludedDates').disabled = !n;
  $('foldPanel').hidden = $('downloadFolds').hidden = !!v.unavailable;
  $('validationStats').hidden = !!v.unavailable;
  $('validationNote').textContent =
    v.unavailable ||
    'The first window ranks the strategies. Each later window tests the strategy with the highest net P&L on all earlier common dates. No-signal days count as zero.';
  if (v.unavailable) return;
  if (n)
    $('validationNote').textContent +=
      ' Missing prices exclude the entire date from this test and can bias results.';
  const a = v.out_of_sample;
  $('validationStats').innerHTML =
    metric('Out-of-sample net', a.trades ? cash(a.net) : '—', a.trades + ' trades', tone(a.net)) +
    metric('Test drawdown', percent(a.dd), 'Session close') +
    metric('Common dates', kept + ' / ' + result.days.length, 'Across all windows');
  $('foldRows').innerHTML = v.folds
    .map(
      (f) =>
        `<tr><td>${day(f.train_end)}</td><td>${day(f.test_start, false)} – ${day(f.test_end)}</td><td>${label(v.candidates[f.selected])}</td><td>${f.test_sessions} / ${f.available_sessions}</td><td>${f.results.trades}</td><td class="${tone(f.results.net)}">${cash(f.results.net)}</td></tr>`,
    )
    .join('');
}
$('downloadFolds').onclick = () =>
  csv(
    'walk-forward',
    result.validation.folds.map((f) => ({
      ...metadata(),
      train_from: f.train_start,
      train_to: f.train_end,
      test_from: f.test_start,
      test_to: f.test_end,
      common_test_sessions: f.test_sessions,
      total_test_sessions: f.available_sessions,
      selected: result.validation.candidates[f.selected],
      ...Object.fromEntries(
        result.validation.candidates.map((k, i) => ['training_net_' + k, f.training_net[i]]),
      ),
      ...f.results,
    })),
  );
$('excludedDates').onclick = () =>
  csv(
    'excluded',
    Object.entries(result.excluded).flatMap(([d, rows]) =>
      Object.entries(rows).map(([k, reason]) => {
        const entry = result.results.find((s) => s.key === k)?.ledger.find((t) => t.day === d);
        return {
          day: d,
          market: result.config.market,
          key: k,
          reason,
          entry_ist: entry?.entry,
          side: entry?.side,
          expiry: entry?.expiry,
          strike: entry?.strike,
          token: entry?.token,
        };
      }),
    ),
  );
$('paperPlan').onclick = () => {
  const config = structuredClone(result.config),
    selected = current().key;
  if (!config.stop_pct || config.halt || config.expiry !== 'nearest') {
    modal(
      'Export paper plan',
      '<p>Set a stop loss, choose nearest expiry and turn off the research drawdown halt. Run the backtest again to export the tested settings.</p>',
    );
    return;
  }
  modal(
    'Export paper plan',
    `<form id="planForm">
 <h3>${marketName(config.market)} · ${label(selected)}</h3>
 <p>The file uses the last completed run. It contains the selected signals, parameters, entry times and exits. The monitor uses current broker quotes and the lot size below. Historical costs and dates stay in Quant Lab.</p>
 <div class="double"><div><label for="planSize">${nifty() ? 'NIFTY lots' : 'MT5 lots'}</label><input type="number" id="planSize" min="${nifty() ? 1 : 0.0001}" step="${nifty() ? 1 : 'any'}" required value="${nifty() ? 1 : 0.01}"/></div>
 <div><label for="planSpread">Max spread %</label><input type="number" id="planSpread" min="0.001" max="99" step="any" placeholder="Optional"/></div></div>
 <p>Paper trading only. Downloading a plan starts no service and sends no orders.</p>
 <p class="warn" role="alert" id="planError"></p>
 <div class="actions"><button type="submit" class="primary">Download JSON</button>
 <button id="tryPaper" type="submit" class="secondary">Open in replay</button></div></form>`,
  );
  $('planForm').onsubmit = async (e) => {
    e.preventDefault();
    try {
      const response = await fetch('/api/quant/paper-plan', {
        method: 'POST',
        headers: { 'X-Workspace': sid, 'Content-Type': 'application/json' },
        body: JSON.stringify({
          config,
          selected,
          size: $('planSize').valueAsNumber,
          max_spread_pct: $('planSpread').valueAsNumber || null,
        }),
      });
      const plan = await response.json();
      if (!response.ok || plan.paper_only !== true) throw Error(plan.error || 'Plan validation failed.');
      if (e.submitter?.id === 'tryPaper') {
        sessionStorage.setItem('strata.nextPlan', JSON.stringify(plan));
        location.assign('/monitor');
        return;
      }
      const a = document.createElement('a');
      a.href = URL.createObjectURL(
        new Blob([JSON.stringify(plan, null, 2)], { type: 'application/json' }),
      );
      a.download = 'Strata-' + config.market + '-' + selected + '-paper.json';
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 5000);
      $('modal').close();
    } catch (err) {
      if ($('planError')) $('planError').textContent = err.message;
    }
  };
};

for (const id of ['optimizerLink', 'walkLink', 'portfolioLink']) {
  $(id).onclick = (e) => {
    if (!draft || !$('builder').reportValidity()) {
      e.preventDefault();
      return;
    }
    try {
      sessionStorage.setItem(
        'strata.researchDraft',
        JSON.stringify({ config: draft, trained_through: trainedThrough }),
      );
    } catch {
      e.preventDefault();
      error('Enable browser storage to transfer your settings.');
    }
  };
}

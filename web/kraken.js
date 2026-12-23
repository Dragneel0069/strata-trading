import { catalog, summary } from './catalog.js';
import { rules } from './rules.js';
import { plot } from './kraken-chart.js';
const $ = (id) => document.getElementById(id);
const icon = (name) =>
  `<svg class="icon" aria-hidden="true"><use href="/static/icons.svg#${name}"/></svg>`;
for (const el of document.querySelectorAll('[data-icon]')) el.outerHTML = icon(el.dataset.icon);
const library = { ...catalog, delta: rules.delta };
const preset = {
  gold: ['Gold breakout', ['channel', 'regression', 'nr7'], 2],
  sweep: ['Trend & sweep', ['channel', 'macd', 'sweep'], 2],
  delta: ['Order flow confirmation', ['delta', 'ema'], 2],
  flow: ['Volume delta', ['delta'], 1],
  revert: ['Mean reversion', ['rsi', 'bollinger'], 2],
  smc: ['Structure retest', ['bos', 'ema'], 2],
  single: ['Single signal', ['ema'], 1],
};
const money = (v) => (v == null ? '—' : (v < 0 ? '−' : '') + '$' + Math.abs(v).toFixed(2));
const price = (v) => v.toFixed(2);
const cls = (v) => (v > 0 ? 'pos' : v < 0 ? 'neg' : '');
const dt = (d) =>
  new Date(d + 'T00:00:00Z').toLocaleDateString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    timeZone: 'UTC',
  });
const side = (t) => (t.sign === 1 ? 'Long' : t.sign === -1 ? 'Short' : '—');
const modelName = (m) => (m === 'print' ? 'First trade' : 'Mark price');
const opt = (k, v, dis = false) => `<option value="${k}" ${dis ? 'disabled' : ''}>${v}</option>`;
let info,
  result,
  index,
  page = 0,
  bar = 72,
  timer = null,
  draft,
  workspace = crypto.randomUUID().replaceAll('-', '');
try {
  if (/^[a-f0-9]{32}$/.test(localStorage.strataId)) workspace = localStorage.strataId;
  else localStorage.strataId = workspace;
} catch {}
const desc = (k) => (k === 'delta' ? '5 bars · ±5%' : summary(info.params, k));
function describe(k) {
  return library[k].description.replace(/ Exit [^.]*\./g, '').replace(' Hold between levels.', '');
}
function msg(text = '', fail = false) {
  $('notice').hidden = !text;
  $('notice').textContent = text;
  $('notice').classList.toggle('failure', fail);
}
async function api(path = '', data) {
  const resp = await fetch(
    '/api/kraken' + path,
    data
      ? {
          method: 'POST',
          headers: { 'X-Workspace': workspace, 'Content-Type': 'application/json' },
          body: JSON.stringify(data),
        }
      : {},
  );
  if (!resp.headers.get('content-type')?.includes('json'))
    throw Error('Could not reach Strata. Reload to retry.');
  const json = await resp.json();
  if (!resp.ok) throw Error(json.error || 'Replay unavailable.');
  return json;
}
function lock(busy) {
  for (const id of ['submit', 'edit', 'sync', 'rules']) $(id).disabled = busy;
  $('submit').textContent = busy ? 'Replaying…' : 'Run backtest';
  $('settings').inert = busy;
}
function updated() {
  $('asof').textContent = 'REPLAY · PF_XAUUSD · Verified through ' + dt(info.last) + ' · 15:15 IST exit';
}
async function run(cfg, keepDate) {
  stop();
  const r = await api('', cfg);
  result = r;
  const days = r.days;
  $('date').innerHTML = days
    .map((a, i) => opt(i, dt(a.day)))
    .reverse()
    .join('');
  $('loading').hidden = true;
  $('study').hidden = false;
  const found = days.findIndex((d) => d.day === keepDate);
  pick(found < 0 ? days.length - 1 : found);
  stats();
}
$('sync').onclick = async () => {
  lock(true);
  stop();
  msg('Checking completed mark candles, public executions and hourly funding…');
  try {
    const end = result.config.end;
    const prev = info.last;
    info = await api('/refresh', {});
    updated();
    const next = { ...result.config };
    if (prev === end) {
      next.end = info.last;
      if ((Date.parse(next.end) - Date.parse(next.start)) / 86400000 > 365)
        next.start = info.defaults.start;
    }
    await run(next, end === prev ? null : result.days[index].day);
    msg(info.notice);
  } catch (e) {
    msg(e.message, true);
  } finally {
    lock(false);
  }
};
$('preset').innerHTML =
  Object.entries(preset)
    .map(([k, v]) => opt(k, v[0]))
    .join('') + opt('custom', 'Custom signals', true);
function renderRules() {
  const keys = draft.rules;
  const matching = Object.keys(preset).find(
    (k) => preset[k][1].join() === keys.join() && preset[k][2] === draft.required,
  );
  $('preset').value = matching || 'custom';
  $('ruleOptions').innerHTML = keys
    .map((key, i) => {
      const groups = new Map();
      for (const [k, r] of Object.entries(library)) {
        if (!groups.has(r.group)) groups.set(r.group, []);
        groups.get(r.group).push(opt(k, r.name, k !== key && keys.includes(k)));
      }
      return `<div><div class="actions"><div class="select"><select data-rule="${i}" id="rule${i}" aria-label="Signal ${i + 1}">${[...groups].map(([title, options]) => `<optgroup label="${title}">${options.join('')}</optgroup>`).join('')}</select></div>${keys.length > 1 ? `<button class="bare iconbtn" type="button" aria-label="Remove signal ${i + 1}" data-del="${i}">${icon('x')}</button>` : ''}</div>
 <p>${library[key].params.length ? desc(key) + ' · ' : ''}${describe(key)}</p></div>`;
    })
    .join('');
  keys.forEach((k, i) => ($('rule' + i).value = k));
  $('add').hidden = keys.length === 3;
  $('required').innerHTML = keys
    .map((k, i) => opt(i + 1, `Require ${i + 1} of ${keys.length}${i === 0 ? ' · skip ties' : ''}`))
    .join('');
  $('required').value = draft.required;
}
$('ruleOptions').onchange = (e) => {
  draft.rules[+e.target.dataset.rule] = e.target.value;
  renderRules();
};
$('ruleOptions').onclick = (e) => {
  const btn = e.target.closest('[data-del]');
  if (!btn) return;
  draft.rules.splice(+btn.dataset.del, 1);
  draft.required = Math.min(draft.required, draft.rules.length);
  renderRules();
};
$('add').onclick = () => {
  draft.rules.push(Object.keys(library).find((k) => !draft.rules.includes(k)));
  renderRules();
};
$('required').onchange = () => {
  draft.required = +$('required').value;
  renderRules();
};
$('preset').onchange = () => {
  const [, keys, r] = preset[$('preset').value];
  draft.rules = [...keys];
  draft.required = r;
  renderRules();
};
$('model').onchange = () => {
  $('fillNote').textContent =
    $('model').value === 'mark'
      ? 'Marks are indicative prices. They can move without any trades.'
      : 'Skip a signal if either five-minute window has no trade. The first print may represent a very small quantity.';
};
$('edit').onclick = $('rules').onclick = () => {
  stop();
  draft = structuredClone(result.config);
  for (const id of ['from', 'through']) {
    $(id).min = info.first;
    $(id).max = info.last;
    $(id).value = id === 'from' ? draft.start : draft.end;
  }
  for (const id of ['size', 'fee', 'slip', 'model']) $(id).value = draft[id];
  $('weekends').checked = draft.weekends;
  $('invalid').hidden = true;
  renderRules();
  $('model').onchange();
  $('setup').showModal();
  $('setup').scrollTop = 0;
};
$('settings').onsubmit = async (e) => {
  e.preventDefault();
  lock(true);
  msg();
  $('invalid').hidden = true;
  try {
    Object.assign(draft, {
      start: $('from').value,
      end: $('through').value,
      weekends: $('weekends').checked,
      model: $('model').value,
    });
    for (const id of ['size', 'fee', 'slip']) draft[id] = +$(id).value;
    await run(draft, result.days[index].day);
    $('setup').close();
  } catch (e) {
    $('invalid').hidden = false;
    $('invalid').textContent = e.message;
    $('invalid').scrollIntoView({ block: 'nearest' });
  } finally {
    lock(false);
  }
};
document.querySelectorAll('[data-close]').forEach((b) => (b.onclick = () => b.closest('dialog').close()));
$('help').onclick = $('assumptions').onclick = () => {
  stop();
  $('method').showModal();
};
function time(i, ms, precise = false) {
  const v = result.times[i];
  if (!ms) return v;
  const seconds = Math.floor(ms / 1000);
  return (
    v.slice(0, 3) +
    String(+v.slice(3) + Math.floor(seconds / 60)).padStart(2, '0') +
    ':' +
    String(seconds % 60).padStart(2, '0') +
    (precise ? '.' + String(ms % 1000).padStart(3, '0') : '')
  );
}
function playLabel() {
  $('play').innerHTML =
    icon(timer ? 'pause' : 'play') + (timer ? 'Pause' : bar === 72 ? 'Replay' : 'Play');
}
function stop() {
  clearInterval(timer);
  timer = null;
  playLabel();
}
function move(v) {
  bar = Math.max(0, Math.min(72, v));
  if (bar === 72) stop();
  render();
}
function toggle() {
  if (timer) {
    stop();
    return;
  }
  if (bar === 72) move(0);
  timer = setInterval(() => move(bar + 1), +$('speed').value);
  playLabel();
}
$('speed').onchange = () => {
  if (timer) {
    stop();
    toggle();
  }
};
$('play').onclick = toggle;
$('seek').oninput = () => {
  stop();
  move(+$('seek').value);
};
$('step').onclick = () => {
  stop();
  move(bar + 1);
};
$('restart').onclick = () => {
  stop();
  move(0);
};
function jump(k) {
  stop();
  const t = result.days[index].trade;
  if (k === 'exit') return move(72);
  if (t[k] === undefined) {
    move(72);
    return;
  }
  move(t[k]);
}
$('jump').onclick = () => jump('signal');
$('entry').onclick = () => jump('entry');
$('endbar').onclick = () => jump('exit');
$('earlier').onclick = () => pick(index - 1);
$('later').onclick = () => pick(index + 1);
$('date').onchange = () => pick(+$('date').value);
function pick(i) {
  stop();
  index = i;
  bar = 72;
  $('date').value = i;
  $('earlier').disabled = i <= 0;
  $('later').disabled = i >= result.days.length - 1;
  page = Math.floor((result.days.length - i - 1) / 8);
  list();
  render();
}
function draw() {
  if (!result) return;
  plot(
    $('chart'),
    $('tooltip'),
    result.days[index],
    result.times,
    bar,
    result.config.rules.includes('channel'),
    price,
    Number($('chartInterval').value),
  );
}
$('chartInterval').onchange = draw;
new ResizeObserver(draw).observe($('chart'));
const pair = (k, v, c = '', total = false) =>
  `<div class="krow ${total ? 'total' : ''}"><span>${k}</span><b class="${c}">${v}</b></div>`;
function render() {
  const d = result.days[index],
    t = d.trade,
    b = d.bars[bar],
    c = result.config;
  const decided = bar >= t.signal,
    opened = bar >= t.entry;
  const vi = decided ? t.signal : bar;
  $('historyArea').hidden = bar !== 72;
  $('seek').value = bar;
  $('step').disabled = bar === 72;
  $('progress').textContent = bar + 1 + ' / 73';
  $('bandKey').hidden = !c.rules.includes('channel');
  $('ohlc').innerHTML =
    `<b>${time(bar)} IST</b>` +
    ['o', 'h', 'l', 'c'].map((k) => `<span>${k.toUpperCase()} <b>${price(b[k])}</b></span>`).join('') +
    `<b class="${cls(b.c - b.o)}">${((b.c / b.o - 1) * 100).toFixed(2)}%</b>`;
  $('ruleTitle').textContent = c.required + ' of ' + c.rules.length + ' required';
  $('voteClock').textContent = (decided ? 'Signal · ' : 'Bar · ') + time(vi);
  $('votes').innerHTML = c.rules
    .map((k, i) => {
      const v = d.votes[vi][i];
      return `<div class="vote"><div>${library[k].name}<small>${desc(k)}</small></div><span class="${cls(v)}">${['Bearish', 'Neutral', 'Bullish'][v + 1]}</span></div>`;
    })
    .join('');
  $('modelName').textContent = modelName(c.model);
  let line = '';
  if (!decided) {
    $('explain').textContent =
      bar >= 70
        ? 'No qualifying signal before the last entry.'
        : 'Waiting for agreement on a completed bar. Ties are skipped.';
    line =
      pair('Position', 'Flat') +
      pair('Taker buys', b.buy + ' oz') +
      pair('Taker sells', b.sell + ' oz') +
      pair('Volume delta', (b.buy - b.sell).toFixed(3) + ' oz', cls(b.buy - b.sell));
  } else {
    const agree = d.votes[vi].filter((v) => v === t.sign).length;
    $('explain').textContent =
      `${agree} of ${c.rules.length} voted ${t.sign > 0 ? 'bullish' : 'bearish'} on the ${time(vi)} bar. It closed at ${time(t.entry)} IST. ${opened ? 'Votes locked for this session.' : 'Entry is scheduled for the next bar.'}`;
    line = pair(opened ? 'Direction' : 'Signal', side(t) + ' · ' + c.size + ' oz', cls(t.sign));
    if (!opened) line += pair('Planned entry', time(t.entry) + ' IST');
    else if (t.status === 'Missing entry')
      line += '<p class="warn">No trade in the entry window. Skipped for this session.</p>';
    else {
      line += pair('Entry · ' + time(t.entry, t.delay_in), money(t.price_in));
      if (bar < 72)
        line +=
          pair('Planned exit', '15:15 IST') +
          pair(
            'Open P&L¹',
            money((b.c - t.price_in) * c.size * t.sign),
            cls((b.c - t.price_in) * t.sign),
            true,
          ) +
          '<p>¹ Marked at the last close, including entry slippage. Fees, exit slippage and funding are applied at exit.</p>';
      else if (t.status === 'Missing exit')
        line +=
          '<p class="warn">Exit price missing. P&amp;L excluded. Real exposure could remain open.</p>';
      else {
        line +=
          pair('Exit · ' + time(72, t.delay_out), money(t.price_out)) +
          pair('Fees + slippage', money(t.fees + t.slippage)) +
          pair('Funding cost', money(t.funding)) +
          pair('Net P&L', money(t.pnl), cls(t.pnl), true);
        if (t.thin)
          line +=
            '<p class="warn">No trades in at least one fill window. Mark prices are indicative.</p>';
        else if (Math.min(d.bars[t.entry].size, d.bars[72].size) < c.size)
          line +=
            '<p class="warn">A first trade was smaller than the simulated size. Liquidity is unverified.</p>';
      }
    }
  }
  $('position').innerHTML = line;
  playLabel();
  draw();
}
function stats() {
  const { config: c, stats: s, days, gaps } = result;
  $('scope').textContent =
    `${dt(days[0].day)} – ${dt(days.at(-1).day)} · ${days.length} sessions · ${modelName(c.model)} · ${c.size} oz · ${c.fee} bp fee + ${c.slip} bp slippage per side`;
  const metric = (k, v, css = '') => `<div><small>${k}</small><b class="${css}">${v}</b></div>`;
  $('metrics').innerHTML =
    metric('Net profit', s.trades ? money(s.net) : '—', cls(s.net)) +
    metric('Win rate', s.trades ? ((100 * s.wins) / s.trades).toFixed(2) + '%' : '—') +
    metric('Max daily drawdown', s.trades ? s.dd.toFixed(2) + '%' : '—') +
    metric('Closed trades', s.trades) +
    metric('Unpriced signals', s.missed);
  const thin = days.filter((d) => d.trade.thin).length;
  const notes = [
    c.model === 'mark'
      ? `${thin} signals used a mark in a window without trades.`
      : `${s.missed} signals lacked a trade at entry or exit and were excluded. Results may be biased.`,
  ];
  if (gaps.length)
    notes.push(
      'Incomplete data excluded for ' +
        gaps
          .slice(0, 4)
          .map((d) => (d === '2026-10-30' ? dt(d) + ' (funding)' : dt(d)))
          .join(', ') +
        (gaps.length > 4 ? ' and ' + (gaps.length - 4) + ' other dates' : '') +
        '.',
    );
  $('coverage').textContent = notes.join(' ');
}
function list() {
  const all = result.days.length,
    start = page * 8;
  $('rows').innerHTML = result.days
    .slice()
    .reverse()
    .slice(start, start + 8)
    .map(({ day, trade: t }, i) => {
      const k = all - start - i - 1;
      return `<tr data-day="${k}" class="${k === index ? 'active' : ''}"><td><button>${dt(day)}</button></td><td>${side(t)}</td>${t.status === 'Closed' ? `<td>${time(t.entry, t.delay_in)}</td><td>${time(72, t.delay_out)}</td><td>${money(t.fees)}</td><td>${money(t.funding)}</td><td class="${cls(t.pnl)}">${money(t.pnl)}</td>` : `<td colspan="5">${t.status}</td>`}<td>${money(t.balance)}</td></tr>`;
    })
    .join('');
  $('page').textContent = `${start + 1}–${Math.min(start + 8, all)} of ${all} sessions`;
  $('previous').disabled = page === 0;
  $('next').disabled = start + 8 >= all;
}
$('previous').onclick = () => {
  page--;
  list();
};
$('next').onclick = () => {
  page++;
  list();
};
$('rows').onclick = (e) => {
  const el = e.target.closest('[data-day]');
  if (el) {
    pick(+el.dataset.day);
    $('study').scrollIntoView({ block: 'start' });
  }
};
$('csv').onclick = () => {
  const c = result.config;
  const records = result.days.map(({ day, trade: t, bars, votes }) => ({
    day,
    symbol: 'PF_XAUUSD',
    model: c.model,
    status: t.status,
    side: side(t),
    oz: c.size,
    requires: c.required,
    signal_bar_ist: result.times[t.signal],
    ...Object.fromEntries(c.rules.map((k, i) => [k, votes[t.signal]?.[i]])),
    entry_ist: t.price_in != null ? time(t.entry, t.delay_in, true) : '',
    entry_fill: t.price_in,
    exit_ist: t.price_out != null ? time(72, t.delay_out, true) : '',
    exit_fill: t.price_out,
    entry_volume_oz: t.entry == null ? '' : (bars[t.entry].buy + bars[t.entry].sell).toFixed(3),
    exit_volume_oz: (bars[72].buy + bars[72].sell).toFixed(3),
    fee_bps: c.fee,
    slip_bps: c.slip,
    gross: t.gross,
    fees: t.fees,
    slippage: t.slippage,
    funding_cost: t.funding,
    net_usd: t.pnl,
    balance_usd: t.balance,
  }));
  const content = [
    Object.keys(records[0]).join(','),
    ...records.map((r) => Object.values(r).join(',')),
  ].join('\r\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([content], { type: 'text/csv' }));
  a.download = 'Kraken-XAU-' + c.start + '-' + c.end + '.csv';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 3000);
};
async function start() {
  try {
    info = await api();
    updated();
    await run(info.defaults);
    lock(false);
  } catch (e) {
    $('loading').textContent = e.message + ' Refresh the page to try again.';
  }
}
start();

import { catalog } from './catalog.js';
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
const fmt = (n, d = 2) =>
  n == null ? '—' : n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
const money = (n, rupees) =>
  n == null ? '—' : (n < 0 ? '−' : '') + (rupees ? '₹' : '$') + fmt(Math.abs(n));
const metric = (label, value, v = 0) =>
  `<div>${esc(label)}<strong class="${v < 0 ? 'neg' : v > 0 ? 'pos' : ''}">${esc(value)}</strong></div>`;
const sid = /^[a-f0-9]{32}$/.test(localStorage.strataId)
  ? localStorage.strataId
  : crypto.randomUUID().replaceAll('-', '');
localStorage.strataId = sid;
const templates = {
  NIFTY: { rules: ['ema'], size: 1, stop_pct: 20, target_pct: 40 },
  XAUUSD: { rules: ['channel'], size: 0.01, stop_pct: 0.3, target_pct: 0.6 },
  EURUSD: { rules: ['ema'], size: 0.1, stop_pct: 0.3, target_pct: 0.6 },
};
let dates,
  plan,
  replay,
  busy = false,
  playing = false,
  timer,
  configChanged = false;
let ledger,
  tab = 'orders',
  refreshTimer,
  seq = 0;
async function api(path, body) {
  const reply = await fetch('/api/' + path, {
    signal: path.startsWith('monitor?') ? AbortSignal.timeout(12000) : undefined,
    method: body ? 'POST' : 'GET',
    headers: { 'X-Workspace': sid, 'Content-Type': 'application/json' },
    body: body ? JSON.stringify(body) : undefined,
  });
  const obj = await reply.json();
  if (!reply.ok) throw Error(obj.error || 'Unable to complete request.');
  return obj;
}
function error(msg = '') {
  $('error').textContent = msg;
  $('error').hidden = !msg;
  if (msg) $('error').scrollIntoView({ block: 'nearest' });
}
function table(id, columns, rows, empty) {
  $(id).innerHTML = rows.length
    ? `<table><thead><tr>${Object.values(columns)
        .map((n) => '<th>' + esc(n) + '</th>')
        .join('')}</tr></thead><tbody>${rows
        .map(
          (r) =>
            '<tr>' +
            Object.keys(columns)
              .map((k) => '<td>' + esc(r[k]) + '</td>')
              .join('') +
            '</tr>',
        )
        .join('')}</tbody></table>`
    : `<p class="emptyLine">${esc(empty)}</p>`;
}
function download(name, rows) {
  if (!rows.length) return;
  const keys = Object.keys(rows[0]);
  function encode(v) {
    let t = String(v ?? '');
    if (typeof v === 'string' && /^\s*[=+\-@]/.test(t)) t = "'" + t;
    return '"' + t.replaceAll('"', '""') + '"';
  }
  const csv = [keys.join(','), ...rows.map((r) => keys.map((k) => encode(r[k])).join(','))].join('\r\n');
  const link = document.createElement('a');
  link.download = name + '.csv';
  link.href = URL.createObjectURL(new Blob(['\ufeff' + csv], { type: 'text/csv' }));
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 4000);
}
function buttons() {
  const locked = busy || !replay || replay.done || configChanged;
  for (const id of ['step', 'event', 'finish']) $(id).disabled = locked || playing;
  $('play').disabled = !playing && locked;
  $('play').innerHTML = icon(playing ? 'pause' : 'play') + (playing ? 'Pause' : 'Play');
  $('flatten').disabled = busy || replay?.state !== 'Open';
  $('exportPaper').disabled = !replay;
  $('loadPlan').disabled = busy || !plan;
  $('dirty').hidden = !configChanged;
}
function pause() {
  playing = false;
  clearTimeout(timer);
  buttons();
}
function dirty() {
  configChanged = true;
  pause();
}
function usePlan(p, config) {
  if (
    !Object.hasOwn(dates, p?.market) ||
    p.paper_only !== true ||
    !Array.isArray(p.rules) ||
    !p.rules.length ||
    !p.rules.every((k) => Object.hasOwn(catalog, k))
  )
    throw Error('Choose a paper-only JSON plan exported by Quant Lab.');
  plan = p;
  const m = p.market,
    options = dates[m];
  $('day').replaceChildren(...options.map((d) => new Option(d, d)));
  $('day').value = config?.day || (options.includes('2026-12-17') ? '2026-12-17' : options.at(-1));
  $('strategy').textContent =
    p.rules.map((k) => catalog[k].name).join(' + ') +
    ' · ' +
    p.required +
    ' of ' +
    p.rules.length +
    ' votes · ' +
    (p.first_entry || '09:20') +
    '–' +
    (p.last_entry || '15:10') +
    ' IST';
  $('lots').step = m === 'NIFTY' ? 1 : 'any';
  $('lots').min = m === 'NIFTY' ? 1 : 0.0001;
  $('lots').value = p.size;
  $('limit').value = config?.loss_limit ?? (m === 'NIFTY' ? 3000 : 100);
  document.querySelector('label[for=limit]').textContent = 'Loss limit ' + (m === 'NIFTY' ? '₹' : '$');
  $('unitsBox').hidden = $('units').disabled = m === 'NIFTY';
  $('units').value = config?.contract_size ?? (m === 'XAUUSD' ? 100 : 100000);
  $('spread').value = config?.spread_pct ?? (p.max_spread_pct ? Math.min(0.01, p.max_spread_pct) : 0);
  $('terms').textContent =
    'Stop ' +
    p.stop_pct +
    '% · ' +
    (p.target_pct ? 'Target ' + p.target_pct + '%' : 'No target') +
    (p.max_spread_pct ? ' · Max spread ' + p.max_spread_pct + '%' : '') +
    (p.max_premium ? ' · Premium cap ₹' + p.max_premium : '') +
    ' · Exit by 15:15 IST';
  error();
}
function example() {
  const m = $('preset').value;
  if (m === 'custom') return usePlan(imported);
  usePlan({ market: m, required: 1, paper_only: true, ...templates[m] });
}
let imported;
function custom(p, config) {
  usePlan(p, config);
  imported = p;
  if (!$('preset').querySelector('[value=custom]')) $('preset').append(new Option('', 'custom'));
  $('preset').querySelector('[value=custom]').textContent = p.market + ' · Saved plan';
  $('preset').value = 'custom';
  dirty();
}
$('preset').onchange = example;
$('plan').oninput = dirty;
$('import').onclick = () => {
  $('pick').click();
};
$('pick').onchange = async () => {
  const f = $('pick').files[0];
  if (!f) return;
  try {
    if (f.size > 50000) throw Error('Plan exceeds 50 KB.');
    custom(JSON.parse(await f.text()));
  } catch (e) {
    error(e instanceof SyntaxError ? 'Invalid plan JSON.' : e.message);
  } finally {
    $('pick').value = '';
  }
};
function chart() {
  const series = replay.curve;
  const prices = series.map((b) => b.open),
    lo = Math.min(...prices),
    hi = Math.max(...prices);
  const pad = Math.max(0.00001, hi * 0.00008, (hi - lo) * 0.15),
    lower = lo - pad,
    upper = hi + pad;
  const x = (i) => 14 + i * 9.4,
    y = (v) => 196 - (173 * (v - lower)) / (upper - lower);
  const line = prices.map((v, i) => x(i) + ',' + y(v)).join(' ');
  const last = series.length - 1,
    px = x(last),
    py = y(prices[last]);
  let html = `<defs><linearGradient id="shade" x2="0" y2="1"><stop stop-color="#009979" stop-opacity=".19"/><stop offset="1" stop-color="#009979" stop-opacity=".01"/></linearGradient></defs>`;
  for (let i = 0; i <= 4; i++) {
    const v = lower + ((upper - lower) * i) / 4;
    html += `<path d="M14 ${y(v)} H695" stroke="#e1e8ee"/><text x="776" y="${y(v) + 4}" text-anchor="end">${fmt(v, upper < 100 ? 5 : 2)}</text>`;
  }
  for (let i = 0; i <= 72; i += 12) {
    html += `<text x="${x(i)}" y="225" text-anchor="${i ? 'middle' : 'start'}">${String(9 + i / 12).padStart(2, '0')}:15</text>`;
  }
  html += `<polygon points="14,196 ${line} ${px},196" fill="url(#shade)"/><polyline points="${line}" stroke="#008568" stroke-width="2.4" fill="none" stroke-linejoin="round"/><path d="M${px} 18 V196" stroke="#8194a3" stroke-dasharray="4 4"/><circle cx="${px}" cy="${py}" r="5" fill="#008568"/>`;
  for (const e of replay.events.filter((e) => ['Entry', 'Exit'].includes(e.event))) {
    const i = series.findIndex((b) => b.time === e.time);
    if (i >= 0)
      html += `<circle cx="${x(i)}" cy="${y(prices[i])}" r="6" fill="${e.event === 'Exit' ? '#cd5360' : '#5568cb'}" stroke="white" stroke-width="2"/><text x="${x(i)}" y="${y(prices[i]) - 13}" text-anchor="middle">${e.event}</text>`;
  }
  $('chart').innerHTML = html;
}
function render() {
  const r = replay,
    c = r.config,
    pos = r.position,
    last = r.curve.at(-1),
    m = c.plan.market,
    rupees = m === 'NIFTY';
  const digits = last.open < 100 ? 5 : 2;
  $('name').textContent = (rupees ? 'NIFTY 50' : m.slice(0, 3) + '/' + m.slice(3)) + ' · ' + c.day;
  $('source').textContent =
    'Archived 5-minute opens · ' + c.plan.rules.map((k) => catalog[k].name).join(' + ');
  $('state').textContent = r.state;
  $('state').classList.toggle('warn', ['Skipped', 'Incomplete'].includes(r.state));
  $('readings').innerHTML =
    metric('Session time', last.time + ' IST') +
    metric('Underlying', fmt(last.open, digits)) +
    metric(
      'Position',
      pos && r.state === 'Open'
        ? pos.side + ' × ' + pos.size
        : r.state === 'Incomplete'
          ? 'Unknown'
          : 'Flat',
    ) +
    metric(r.state === 'Open' ? 'Marked P&L' : 'Net P&L', money(last.net, rupees), last.net);
  $('progress').value = r.cursor;
  $('stamp').textContent = r.cursor + ' / 72 bars';
  table(
    'activity',
    { time: 'Time IST', event: 'Event', detail: 'Details', price: 'Price', quantity: 'Qty' },
    [...r.events].reverse().map((e) => ({ ...e, price: fmt(e.price, rupees ? 2 : 5) })),
  );
  $('position').textContent = pos
    ? `Entry ${fmt(pos.entry, rupees ? 2 : 5)} · Stop ${fmt(pos.stop, rupees ? 2 : 5)} · Target ${fmt(pos.target, rupees ? 2 : 5)} · Fees ${money(pos.fees, rupees)}`
    : 'Signals use completed candles. Future bars remain hidden.';
  chart();
  buttons();
}
async function change(path, payload) {
  if (busy) return;
  busy = true;
  $('plan').inert = true;
  buttons();
  error();
  try {
    replay = await api(path, payload);
    configChanged = false;
    if (replay.done) pause();
    render();
  } catch (e) {
    pause();
    error(e.message);
  } finally {
    busy = false;
    $('plan').inert = false;
    buttons();
  }
}
function load() {
  pause();
  return change('rehearsal', {
    plan: { ...plan, size: $('lots').valueAsNumber },
    day: $('day').value,
    spread_pct: $('spread').valueAsNumber,
    loss_limit: $('limit').valueAsNumber,
    contract_size: $('units').disabled ? null : $('units').valueAsNumber,
  });
}
$('plan').onsubmit = (e) => {
  e.preventDefault();
  load();
};
function advance(action) {
  return change('rehearsal/advance', { token: replay.token, cursor: replay.cursor, action });
}
async function loop() {
  if (!playing) return;
  await advance('step');
  if (playing) timer = setTimeout(loop, +$('speed').value);
}
$('play').onclick = () => {
  if (playing) pause();
  else {
    playing = true;
    loop();
  }
};
for (const action of ['step', 'event', 'finish', 'flatten'])
  $(action).onclick = () => {
    pause();
    advance(action);
  };
$('exportPaper').onclick = () =>
  download(
    'paper-' + replay.config.plan.market + '-' + replay.config.day,
    replay.events.map((e) => ({ date: replay.config.day, market: replay.config.plan.market, ...e })),
  );

function records() {
  const daily = tab === 'daily',
    rows = ledger[tab];
  $('dailyTab').classList.toggle('active', daily);
  $('ordersTab').classList.toggle('active', !daily);
  table(
    'records',
    daily
      ? { trade_date: 'Session', closed: 'Closed', wins: 'Wins', net: 'Realized P&L' }
      : {
          trade_date: 'Session',
          symbol: 'Symbol',
          side: 'Side',
          status: 'Status',
          filled_qty: 'Filled',
          quantity: 'Requested',
          fill_price: 'Price',
          fees: 'Fees',
          reason: 'Exit rule',
        },
    rows,
    'No records in this broker and mode.',
  );
  $('exportLedger').disabled = !rows.length;
}
function display(db) {
  ledger = db;
  $('connect').hidden = db.connected;
  $('report').hidden = !db.connected;
  $('health').textContent = !db.connected
    ? 'Disconnected'
    : db.halted
      ? 'Entry halt · ' + db.health
      : db.health;
  $('health').classList.toggle('warn', db.health !== 'Healthy' || db.halted);
  $('context').textContent = db.connected
    ? `${db.mode === 'dry_run' ? 'Paper' : 'Live'} · ${db.day} IST · ${db.age == null ? 'No active heartbeat' : `Last heartbeat ${db.age} s ago`} · ${db.issue_count ?? 0} reported issues`
    : 'No ledger configured. Paper replay is available offline.';
  if (!db.connected) return;
  if (selectedView === 'viewLedger' && $('poll').value === '0')
    $('context').textContent += ' · Manual snapshot, refresh to update';
  const inr = db.currency === 'INR';
  $('balance').innerHTML =
    metric('Realized today', money(db.realized, inr), db.realized) +
    metric('Floating P&L', money(db.floating, inr), db.floating) +
    metric('Open positions', db.positions.length) +
    metric('Pending orders', db.pending.length);
  $('limits').textContent =
    (db.plan
      ? db.plan.market + ' · ' + db.plan.required + ' of ' + db.plan.rules.join(', ') + ' · '
      : '') +
    'Daily loss limit ' +
    money(db.max_loss, inr) +
    ' · Max quantity ' +
    (db.max_qty ?? '—') +
    ' · Latest 100 orders';
  table(
    'positions',
    {
      symbol: 'Symbol',
      side: 'Side',
      quantity: 'Qty',
      entry_price: 'Entry',
      sl_price: 'Stop',
      tp_price: 'Target',
      exit_time_ist: 'Exit IST',
      strategy_id: 'Rule',
    },
    db.positions,
    'No open positions.',
  );
  $('pending').hidden = !db.pending.length;
  table(
    'pending',
    {
      symbol: 'Pending',
      side: 'Side',
      quantity: 'Qty',
      filled_qty: 'Filled',
      status: 'Status',
      cancel_requested: 'Cancel sent',
    },
    db.pending,
    '',
  );
  if (
    db.mode === 'live' &&
    db.health === 'Healthy' &&
    !db.halted &&
    db.safety.checks.find((c) => c.code === 'watch')?.level === 'Blocked'
  ) {
    $('health').classList.add('warn');
    $('health').textContent = 'Entry check expired';
  }
  renderChecks();
  records();
}
async function refresh(automatic = false) {
  clearTimeout(refreshTimer);
  const id = ++seq;
  if (automatic !== true) {
    $('report').hidden = true;
    $('health').classList.add('warn');
    $('health').textContent = 'Checking';
    $('connect').hidden = true;
    $('context').textContent = '';
  }
  error();
  try {
    const value = await api('monitor?broker=' + $('broker').value + '&mode=' + $('mode').value);
    if (id === seq) display(value);
  } catch (e) {
    if (id === seq) {
      $('report').hidden = true;
      $('health').classList.add('warn');
      $('health').textContent = 'Unavailable';
      $('context').textContent = '';
      error(e.message);
    }
  } finally {
    if (id === seq && +$('poll').value)
      refreshTimer = setTimeout(() => refresh(true), +$('poll').value * 1000);
  }
}
$('ordersTab').onclick = () => {
  tab = 'orders';
  records();
};
$('dailyTab').onclick = () => {
  tab = 'daily';
  records();
};
$('exportLedger').onclick = () =>
  download(
    [selectedView === 'viewDrill' ? 'drill-' + (stepNumber + 1) : ledger.broker, ledger.mode, tab].join(
      '-',
    ),
    ledger[tab],
  );
$('refresh').onclick = refresh;
for (const key of ['mode', 'broker', 'poll']) $(key).onchange = refresh;
let selectedView = 'viewPaper',
  stages,
  stepNumber = 0,
  alertsOnly = false;
const labelFor = (db) =>
  selectedView === 'viewDrill'
    ? 'Drill · step ' + (stepNumber + 1)
    : (db.broker === 'zerodha' ? 'Zerodha' : 'Vantage MT5') +
      ' · ' +
      (db.mode === 'live' ? 'Live' : 'Paper');
const levelClass = (l) => (l === 'Blocked' ? 'danger' : l === 'Review' ? 'caution' : 'good');
function renderChecks() {
  const db = ledger,
    risk = db.safety,
    inr = db.currency === 'INR';
  const issues = risk.checks.filter((c) => c.level !== 'Pass');
  $('verdict').textContent = risk.status;
  $('verdict').className = levelClass(risk.status);
  $('onlyAlerts').setAttribute('aria-pressed', String(alertsOnly));
  $('onlyAlerts').textContent = alertsOnly ? 'All checks' : 'Alerts only (' + issues.length + ')';
  $('scope').textContent = labelFor(db) + ' · ' + db.day + ' IST · Local checks only';
  const visible = alertsOnly ? issues : risk.checks;
  const html =
    visible
      .map(
        (item) => `<div class="checkRow">
     <span class="signalDot ${levelClass(item.level)}" aria-hidden="true">${icon(item.level === 'Pass' ? 'check' : 'circle-alert')}</span>
     <div><h3>${esc(item.label)}</h3><p>${esc(item.reason)}</p>
     ${item.action ? '<p class="resolution">' + esc(item.action) + '</p>' : ''}</div>
     <span class="flag ${levelClass(item.level)}">${esc(item.level)}</span></div>`,
      )
      .join('') || '<p class="muted">No active alerts.</p>';
  if ($('alerts').innerHTML !== html) $('alerts').innerHTML = html;
  const pct = risk.remaining == null ? null : Math.max(0, (-100 * risk.marked) / db.max_loss);
  $('used').textContent = pct == null ? 'Unknown' : fmt(pct, 1) + '% used';
  $('budget').hidden = pct == null;
  $('budget').value = Math.min(100, pct ?? 0);
  $('budget').setAttribute('aria-valuetext', $('used').textContent);
  $('budget').className = pct >= 100 ? 'danger' : pct >= 80 ? 'caution' : 'good';
  $('available').textContent =
    pct == null
      ? 'Waiting for a reliable mark and loss limit.'
      : money(risk.remaining, inr) +
        ' remaining of ' +
        money(db.max_loss, inr) +
        ' · Net ' +
        money(risk.marked, inr);
  $('exportHistory').disabled = !db.incidents.length;
  const trail = db.incidents
    .map((i) => {
      const date = new Date(i.time);
      const at = Number.isNaN(date.valueOf())
        ? '—'
        : date.toLocaleString('en-GB', {
            timeZone: 'Asia/Kolkata',
            day: '2-digit',
            month: 'short',
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
            hour12: false,
          });
      return `<li><time>${esc(at)} IST</time>${esc(i.detail)}</li>`;
    })
    .join('');
  $('timeline').innerHTML = trail
    ? '<ol>' + trail + '</ol>'
    : '<p class="muted">No monitor transitions recorded for this broker and mode.</p>';
}
$('onlyAlerts').onclick = () => {
  alertsOnly = !alertsOnly;
  renderChecks();
};
function exportSafety(type, rows) {
  const db = ledger;
  const source = selectedView === 'viewDrill' ? 'drill-' + (stepNumber + 1) : db.broker + '-' + db.mode;
  download(
    source + '-' + type,
    rows.map((row) => ({ source, day: db.day, heartbeat: db.heartbeat, ...row })),
  );
}
$('exportChecks').onclick = () => exportSafety('checks', ledger.safety.checks);
$('exportHistory').onclick = () => exportSafety('history', ledger.incidents);
$('recoveryHelp').onclick = () => {
  $('recoveryContext').textContent = labelFor(ledger) + ' · ' + ledger.safety.status + ' at last check';
  $('checklist').showModal();
};
$('closeRecovery').onclick = () => $('checklist').close();
function showStage(index) {
  stepNumber = index;
  const stage = stages[index];
  $('stageTitle').textContent = stage.title + ' · ' + stage.at + ' IST';
  $('stageDetail').textContent = stage.explanation;
  $('previousStep').disabled = index === 0;
  $('nextStep').innerHTML =
    index === stages.length - 1
      ? icon('refresh-cw') + 'Start over'
      : 'Next step' + icon('chevron-right');
  Array.from($('steps').children).forEach((b, k) => b.setAttribute('aria-pressed', String(k === index)));
  display(stage.snapshot);
}
$('previousStep').onclick = () => showStage(Math.max(0, stepNumber - 1));
$('nextStep').onclick = () => showStage((stepNumber + 1) % stages.length);
async function startDrill() {
  const id = seq;
  try {
    if (!stages) {
      const drill = await api('monitor/drill', {});
      if (id !== seq) return;
      if (!drill.paper_only || !drill.steps.length) throw Error('Paper drill unavailable.');
      stages = drill.steps;
      $('steps').replaceChildren(
        ...stages.map((stage, j) => {
          const b = document.createElement('button');
          b.innerHTML = `<span>${j + 1}</span>${esc(stage.title)}`;
          b.onclick = () => showStage(j);
          return b;
        }),
      );
    }
    $('drill').hidden = false;
    showStage(stepNumber);
  } catch (e) {
    if (id === seq) error(e.message);
  }
}
function view(id) {
  pause();
  error();
  seq++;
  clearTimeout(refreshTimer);
  selectedView = id;
  alertsOnly = false;
  $('paper').hidden = id !== 'viewPaper';
  $('ledger').hidden = id === 'viewPaper';
  $('ledgerTop').hidden = id !== 'viewLedger';
  $('report').hidden = $('connect').hidden = $('drill').hidden = true;
  for (const b of $('views').querySelectorAll('button')) {
    b.classList.toggle('active', b.id === id);
    b.setAttribute('aria-pressed', String(b.id === id));
  }
  if (id === 'viewLedger') refresh();
  if (id === 'viewDrill') startDrill();
}
for (const b of $('views').querySelectorAll('button')) b.onclick = () => view(b.id);

$('help').onclick = $('how').onclick = () => {
  pause();
  $('guide').showModal();
};
$('close').onclick = () => $('guide').close();
async function init() {
  $('plan').inert = true;
  const data = await api('rehearsal');
  dates = data.dates;
  const next = sessionStorage.getItem('strata.nextPlan');
  $('plan').inert = false;
  if (next) {
    sessionStorage.removeItem('strata.nextPlan');
    custom(JSON.parse(next));
    if (data.state) {
      replay = data.state;
      render();
      return;
    }
  } else if (data.state) {
    replay = data.state;
    custom(replay.config.plan, replay.config);
    configChanged = false;
    render();
    return;
  } else example();
  await load();
}
init().catch((e) => error(e.message));

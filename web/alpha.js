import { chartTools } from './chart-tools.js';
// Reports are local. No execution or broker APIs are used on this page.
const $ = (id) => document.getElementById(id);
const esc = (value) =>
  String(value)
    .replaceAll('&', '&amp;')
    .replaceAll('<', '&lt;')
    .replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;');
const fmt = (n, digits = 2) =>
  n == null ? '—' : n.toLocaleString('en-US', { maximumFractionDigits: digits });
const pct = (n) => (n == null ? '—' : fmt(n) + '%');
const day = (iso) =>
  iso
    ? new Date(iso + 'T00:00:00Z').toLocaleDateString('en-GB', {
        day: 'numeric',
        month: 'short',
        year: '2-digit',
        timeZone: 'UTC',
      })
    : '—';
const color = (n) => (n < 0 ? 'bad' : n > 0 ? 'good' : '');
const currency = (n) =>
  Math.abs(n).toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const money = (n) =>
  n == null
    ? '—'
    : (n < 0 ? '−' : '') + (active.request.market === 'NIFTY' ? '₹' : '$') + currency(n);
const options = (rows) => rows.map((v) => `<option>${esc(v)}</option>`).join('');
const table = (
  headers,
  rows,
) => `<div class="tablebox"><table><thead><tr>${headers.map((h) => `<th>${h}</th>`).join('')}</tr></thead>
  <tbody>${rows.map((row) => `<tr>${row.map((c) => `<td>${c}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
const panel = (name, body) => `<section class="panel"><h2>${name}</h2>${body}</section>`;
const metric = (label, value, cls = '') =>
  `<div><span>${label}</span><b class="${cls}">${value}</b></div>`;
const say = (text) => {
  $('warning').textContent = text;
  $('warning').hidden = !text;
};
const names = { ema: 'EMA', rsi: 'RSI', channel: 'Channel', bollinger: 'Bollinger' };
const inputs = {
  slip: ['Slippage · bps', 0, 100],
  stop_pct: ['Stop %', 0.01, 99.99],
  target_pct: ['Target %', 0.01, 99.99],
  min_pf: ['Profit factor', 1, 20],
  min_sharpe: ['Sharpe', 0, 10],
  max_dd: ['Max drawdown %', 0.01, 100],
  min_coverage: ['Price coverage %', 50, 100],
  min_trades: ['Test trades', 10, 300],
  min_windows: ['Winning windows %', 50, 100],
  stress: ['Cost multiple', 1.01, 5],
};
let defaults,
  dates = [],
  active = null,
  seq = 0,
  busy = false;
const prefix = 'strata.alpha.v1.';
const read = (key, fallback) => {
  try {
    return JSON.parse(localStorage.getItem(prefix + key)) ?? fallback;
  } catch {
    return fallback;
  }
};
const write = (key, value) => {
  try {
    localStorage.setItem(prefix + key, JSON.stringify(value));
    return true;
  } catch {
    say('Browser storage is unavailable or full. Download this report to keep it.');
    return false;
  }
};
const historyRows = () => read('history', []);
function historyMenu() {
  $('history').innerHTML =
    '<option value="">New experiment</option>' +
    historyRows()
      .map((r) => `<option value="${esc(r.id)}">${esc(r.label)}</option>`)
      .join('');
  $('history').value = active?.id || '';
}
async function api(path = '', body) {
  const sid = /^[0-9a-f]{32}$/.test(localStorage.strataId)
    ? localStorage.strataId
    : crypto.randomUUID().replaceAll('-', '');
  localStorage.strataId = sid;
  const response = await fetch(
    '/api/alpha' + path,
    body
      ? {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'X-Workspace': sid,
          },
          body: JSON.stringify(body),
        }
      : {},
  );
  const data = await response.json();
  if (!response.ok) throw Error(data.error || 'Research unavailable. Check your settings.');
  return data;
}
function settings() {
  const result = {};
  for (const key of Object.keys(defaults)) {
    if (key === 'families')
      result.families = [...$('families').querySelectorAll(':checked')].map((c) => c.value);
    else if (key === 'explore_exits') result[key] = $(key).checked;
    else if (['market', 'start', 'end', 'first_entry'].includes(key)) result[key] = $(key).value;
    else result[key] = $(key).value === '' ? null : Number($(key).value);
  }
  return result;
}
function split(cfg) {
  const days = dates.filter((d) => d >= cfg.start && d <= cfg.end);
  const cut = Math.floor((days.length * (100 - cfg.holdout)) / 100),
    seed = Math.floor(cut / 2);
  return [days.slice(0, seed), days.slice(seed, cut), days.slice(cut)];
}
function thresholds(c) {
  return [
    ['Profit factor', '≥ ' + c.min_pf],
    ['Annualized Sharpe', '≥ ' + c.min_sharpe],
    ['Maximum drawdown', '≤ ' + c.max_dd + '%'],
    ['Minimum price coverage', '≥ ' + c.min_coverage + '%'],
    ['Holdout trades', '≥ ' + c.min_trades],
    ['Profitable windows', '≥ ' + c.min_windows + '%'],
    ['Net at ' + c.stress + '× costs', 'Positive'],
  ]
    .map(
      ([label, limit]) => `<div class="rule"><span>${label}</span><strong>${limit}</strong></div>`,
    )
    .join('');
}
function preview() {
  const c = settings(),
    f = c.families;
  const count =
    f.length * 3 +
    Number(f.includes('ema') && f.includes('channel')) +
    Number(f.includes('rsi') && f.includes('bollinger'));
  const [seed, walk, test] = split(c),
    n = seed.length + walk.length + test.length;
  $('seedCount').textContent = count + ' starting sets';
  $('holdoutValue').textContent = c.holdout + '%';
  $('slip').placeholder = c.market === 'NIFTY' ? '5 default' : '1 default';
  $('info').textContent = n + ' archived sessions · 5 min · IST';
  $('run').disabled = busy || !count || n < 48;
  if (active) return;
  const stages = [seed, walk, test];
  const labels = ['01  Discovery', '02  Walk-forward', '03  Holdout'];
  const warnings = [];
  if (!count) warnings.push('Select at least one signal family.');
  if (n < 48) warnings.push('Choose a date range with at least 48 archived sessions.');
  else if (test.length < c.min_trades)
    warnings.push(
      `The holdout has ${test.length} sessions. At one trade per day it cannot meet the ${c.min_trades}-trade minimum.`,
    );
  const seen = new Set(read('seen.' + c.market, []));
  if (test.some((d) => seen.has(d)))
    warnings.push(
      'These holdout dates overlap a previous run. Treat this as exploratory research.',
    );
  say(warnings.join(' '));
  $('plan').innerHTML =
    `<div class="hero"><div class="kicker">Experiment plan &nbsp; / &nbsp; ${esc(c.market)}</div>
    <h2>${n} sessions across three stages</h2><p>Only the strategy selected before ${day(test[0])} enters the final test.</p>
    <div class="track">${stages.map((s, i) => `<span class="${['', 'blue', 'gold'][i]}" style="flex:${s.length}"></span>`).join('')}</div>
    <div class="stages">${stages.map((s, i) => `<div><b>${labels[i]}</b><strong>${s.length} sessions</strong><span>${day(s[0])} – ${day(s.at(-1))}</span></div>`).join('')}</div></div>
    <div class="split"><section class="panel"><h2>Research loop</h2><div class="scenario">
    ${[
      [
        'Generate',
        `Compare ${count} starting sets in ${f.length} signal families, including compatible two-rule combinations.`,
      ],
      [
        'Refine',
        `Run up to ${c.rounds} rounds. Rank by net return minus drawdown. Vary lookbacks around the leaders.`,
      ],
      ['Walk forward', `Re-rank on expanding history before each of ${c.folds} later windows.`],
      [
        'Lock and test',
        'Inspect one finalist, simulated fills and signal decay from 5 to 60 minutes.',
      ],
    ]
      .map(
        ([name, desc], i) =>
          `<div class="step"><b>0${i + 1}</b><div><h3>${name}</h3><p>${desc}</p></div></div>`,
      )
      .join('')}
    </div></section>${panel('Validation thresholds', thresholds(c))}</div>`;
}
async function configure(c) {
  const generation = ++seq;
  for (const key of Object.keys(defaults)) {
    if (key === 'explore_exits') $(key).checked = !!c[key];
    else if (key !== 'families') $(key).value = c[key] ?? '';
  }
  for (const el of $('families').querySelectorAll('input'))
    el.checked = c.families.includes(el.value);
  $('controls').disabled = true;
  $('info').textContent = 'Reading local archive…';
  try {
    const days = await api('/calendar/' + encodeURIComponent(c.market));
    if (generation !== seq) return;
    dates = days;
    preview();
  } catch (e) {
    if (generation === seq) {
      dates = [];
      preview();
      say(e.message);
    }
  } finally {
    if (generation === seq) $('controls').disabled = false;
  }
}
function newPlan() {
  active = null;
  $('report').hidden = true;
  $('plan').hidden = false;
  $('history').value = '';
}
function show(report) {
  active = report;
  $('report').hidden = false;
  $('plan').hidden = true;
  const t = report.test,
    r = report.trials[0];
  const decision =
    (report.overlap ? 'Exploratory · ' : '') + (report.passed ? 'Passed checks' : 'Rejected');
  const feedback = [];
  if (report.overlap)
    feedback.push(
      `${report.overlap} holdout sessions overlapped earlier research. Use fresh dates for independent validation.`,
    );
  if (t.attempts > t.trades)
    feedback.push(
      `${t.attempts - t.trades} of ${t.attempts} signals had missing prices. Reported P&L excludes them.`,
    );
  if (t.net < 0 && report.windows.every((w) => w.net > 0))
    feedback.push('Every walk window gained, but the locked finalist lost money on later data.');
  if (t.net > 0 && t.net_without_best <= 0)
    feedback.push('Removing the best day eliminates the entire holdout profit.');
  if (!t.cost) feedback.push('No costs were modeled. The stress check cannot pass.');
  if (!report.saved) feedback.push('Report was not saved. Export the JSON to keep it.');
  say(feedback.join(' '));
  $('headline').innerHTML =
    `<div class="row spread"><div><div class="kicker">${esc(report.request.market)} · Locked finalist</div>
    <h2>${esc(r.name)}</h2></div><span class="tag ${report.overlap ? 'amber' : report.passed ? '' : 'bad'}">${decision} · ${report.checks_passed}/${report.gates.length} checks</span></div>
    <p>${report.trials.length} candidates · Trained through ${day(report.training.end)} · Holdout ${day(t.days[0])} – ${day(t.days.at(-1))}</p>
    <div class="metrics">${metric('Holdout net', money(t.net), color(t.net))}${metric('Net return', pct(t.pct), color(t.net))}${metric('Max drawdown', pct(t.dd))}${metric('Priced signals', t.trades + ' / ' + t.attempts)}</div>
    <div class="row actions" style="margin-top:16px"><button id="lab">Inspect in Quant Lab</button><button id="export">Export JSON</button><button id="csv">Trial CSV</button></div>`;
  $('lab').onclick = () => {
    try {
      sessionStorage.setItem(
        'strata.winner',
        JSON.stringify({ config: active.winner, trained_through: active.training.end }),
      );
      location.href = '/quant?winner=1';
    } catch {
      say('Enable browser storage for Quant Lab.');
    }
  };
  $('export').onclick = () =>
    download('report.json', JSON.stringify({ ...active, paper: journal() }, null, 2));
  $('csv').onclick = () => csv('trials', active.trials);
  renderTab('review');
}
function download(name, content) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(
    new Blob([content], { type: name.endsWith('csv') ? 'text/csv' : 'application/json' }),
  );
  link.download = 'strata-alpha-' + active.request.market + '-' + name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 2000);
}
function csv(name, rows) {
  const keys = [...new Set(rows.flatMap((row) => Object.keys(row)))];
  const cell = (v) =>
    '"' +
    String(v == null ? '' : typeof v === 'object' ? JSON.stringify(v) : v).replaceAll('"', '""') +
    '"';
  download(
    name + '.csv',
    [keys.join(','), ...rows.map((r) => keys.map((k) => cell(r[k])).join(','))].join('\r\n'),
  );
}

let equityPlots = [];
const equityResize = new ResizeObserver((entries) => {
  for (const { target } of entries) equityRedraw.get(target)?.();
});
const equityRedraw = new WeakMap();
function equity(values, days, initial) {
  const index = equityPlots.push({ values, days, initial }) - 1;
  return `<div class="equity-figure"><div class="legend"></div>
    <div><svg class="chart" data-equity="${index}" role="img" aria-label="Equity curve with gaps for unpriced trades"></svg></div>
    <div class="legend" aria-live="polite"></div></div>`;
}
function bindEquity(svg, { values, days, initial }) {
  const all = [initial, ...values];
  const label = (index) => index ? day(days[index - 1]) : 'Initial';
  const figure = svg.closest('.equity-figure');
  const [legend, readout] = figure.querySelectorAll('.legend');
  const view = chartTools(svg, draw);
  function draw() {
    const width = svg.clientWidth;
    const height = svg.clientHeight;
    if (width < 100 || height < 100) return;
    const [start, end] = view.range(all.length, all);
    const known = all.slice(start, end).filter(Number.isFinite);
    const min = known.length ? Math.min(...known) : initial;
    const max = known.length ? Math.max(...known) : initial;
    const padding = (max - min) * 0.1 || Math.max(1, Math.abs(initial) * 0.01);
    const low = min - padding;
    const high = max + padding;
    const left = 10, right = width - 10, top = 16, bottom = height - 25;
    const x = (i) => left + (right - left) * (i - start) / (end - start - 1 || 1);
    const y = (v) => bottom - (v - low) / (high - low) * (bottom - top);
    view.coordinates({
      width, height, left, right, top, bottom, x, y,
      value: (py) => low + (bottom - py) / (bottom - top) * (high - low),
    });
    let path = '';
    let marks = '';
    let previous = null;
    for (let i = start; i < end; i++) {
      const value = all[i];
      if (value == null) {
        marks += `<line x1="${x(i)}" x2="${x(i)}" y1="${bottom + 3}" y2="${bottom + 11}" stroke="#ca8830" stroke-width="3"/>`;
      } else {
        path += `${previous == null ? 'M' : 'L'}${x(i)} ${y(value)} `;
        marks += `<circle cx="${x(i)}" cy="${y(value)}" r="2.3"/>`;
      }
      previous = value;
    }
    const ink = all.filter(Number.isFinite).at(-1) < initial ? '#bd4051' : '#00866c';
    svg.innerHTML = `${[0, .25, .5, .75, 1].map((f) => {
      const at = top + f * (bottom - top);
      return `<path d="M${left} ${at}H${right}" stroke="#e3ecef"/>`;
    }).join('')}<path d="${path}" stroke="${ink}" stroke-width="2" fill="none"/><g fill="${ink}">${marks}</g>`;
    legend.textContent = `High ${money(max)} · Low ${money(min)} · Starting equity ${money(initial)}`;
    const reset = () => { readout.textContent = `${label(start)} – ${label(end - 1)}`; };
    reset();
    svg.onpointermove = (event) => {
      const px = event.clientX - svg.getBoundingClientRect().left;
      const i = Math.min(end - 1, Math.max(start, Math.round(start + (px - left) / (right - left) * (end - start - 1))));
      readout.textContent = label(i) + ' · ' + (all[i] == null ? 'Unpriced' : money(all[i]));
    };
    svg.onpointerleave = reset;
  }
  equityRedraw.set(svg, draw);
  equityResize.observe(svg);
  draw();
}
function review() {
  const r = active,
    t = r.test;
  const format = (v, unit) => (unit === 'money' ? money(v) : v == null ? '—' : fmt(v) + unit);
  const rows = r.gates.map((g, i) => [
    esc(g.label),
    i === 0 && t.no_losses ? 'No losses' : format(g.value, g.unit),
    (g.comparison || '≥') + ' ' + format(g.limit, g.unit),
    `<strong class="${g.ok ? 'good' : 'bad'}">${g.ok ? 'Pass' : 'Fail'}</strong>`,
  ]);
  return (
    panel(
      'Holdout equity',
      `<p>${t.days.length} sessions · ${money(t.cost)} in modeled costs · ${pct(t.win)} winning trades · ${money(t.net_without_best)} without the best gain</p><br>
      ${equity(t.curve, t.days, r.capital)}${t.attempts > t.trades ? '<p>Orange marks show unpriced signals. The line breaks at these dates.</p>' : ''}`,
    ) +
    panel(
      'Validation checks',
      table(['Measure', 'Observed', 'Required', 'Result'], rows).replace(
        '<table>',
        '<table class="checks">',
      ) +
        '<p>Price coverage is the lowest share of priced signals across the walk windows and holdout. Each check counts once. A pass does not establish a trading edge.</p>',
    ) +
    panel(
      'Walk-forward results',
      table(
        ['Test dates', 'Trained through', 'Strategy', 'Priced', 'Net'],
        r.windows.map((w) => [
          day(w.start) + ' – ' + day(w.end),
          day(w.through),
          esc(w.name),
          w.trades + ' / ' + w.attempts,
          `<strong class="${color(w.net)}">${money(w.net)}</strong>`,
        ]),
      ),
    )
  );
}
function trials() {
  const r = active;
  return (
    panel(
      'Discovery rounds',
      `<p>Initial ${r.training.initial} sessions through ${day(r.training.seed_end)}. The top three guide each refinement.</p>` +
        table(
          ['Round', 'Generated', 'Leader', 'Return', 'Drawdown', 'Score'],
          r.rounds.map((x) => {
            const top = x.ranking[0];
            return [x.number, x.added, esc(top.name), pct(top.pct), pct(top.dd), fmt(top.score)];
          }),
        ),
    ) +
    panel(
      'Development ranking',
      `<p>${r.trials.length} candidates on ${r.trials[0].sessions} shared sessions out of ${r.training.sessions}. Score = return % − drawdown %. A minimum of eight trades is required.</p>` +
        table(
          [
            'Strategy',
            'ID',
            'Parent',
            'Round',
            'Trades',
            'Return',
            'Drawdown',
            'Score',
            'Diagnosis',
          ],
          r.trials.map((t) => [
            esc(t.name),
            t.id,
            t.parent || '—',
            t.generation,
            t.trades,
            pct(t.pct),
            pct(t.dd),
            t.eligible ? fmt(t.score) : 'Ineligible',
            esc(t.diagnosis),
          ]),
        ) +
        '<p>The export includes all rounds and walk-window rankings. Testing more candidates increases the risk of chance winners.</p>',
    )
  );
}
function decay() {
  const d = active.decay;
  return (
    panel(
      'Signal decay',
      `<p>${d[0].n} matched holdout signals with at least 60 minutes remaining. Returns use the underlying price at the next open, before costs.</p>` +
        table(
          ['Horizon', 'Signed move', 'Direction correct', 'IC', 'ICIR', 'Blocks'],
          d.map((r) => [
            r.minutes + ' min',
            `<b class="${color(r.bps)}">${fmt(r.bps, 3)} bps</b>`,
            pct(r.hit),
            fmt(r.ic, 3),
            fmt(r.icir, 3),
            r.blocks,
          ]),
        ) +
        `<p>A positive move follows the prediction. One basis point equals 0.01%. These are underlying moves, not option profits. The same signals enter every row, including ones without option quotes.</p>`,
    ) +
    panel(
      'How to read consistency',
      `<p>IC measures the correlation between signal direction and the subsequent underlying return over time. It needs at least ten observations and variation in both inputs.</p>
      <p>ICIR divides mean IC by its sample standard deviation across consecutive blocks of 20 signals. A dash means fewer than three usable blocks or no variation. This diagnostic does not select the finalist.</p>`,
    )
  );
}
function trades() {
  const rows = active.ledger,
    gaps = Object.entries(active.missing);
  return (
    panel(
      'Holdout fills',
      `<p>Times in IST · P&amp;L includes modeled costs.</p>` +
        (rows.length
          ? table(
              [
                'Date',
                'Side',
                'Strike',
                'Entry',
                'Exit',
                'Size',
                'In',
                'Out',
                'Cost',
                'Net',
                'Exit rule',
              ],
              rows.map((r) => [
                day(r.day),
                esc(r.side),
                r.strike || '—',
                r.entry,
                r.exit,
                r.qty,
                fmt(r.buy, 6),
                fmt(r.sell, 6),
                money(r.cost),
                `<b class="${color(r.pnl)}">${money(r.pnl)}</b>`,
                esc(r.reason),
              ]),
            ) + '<br><button id="fillCsv">Download fills</button>'
          : '<p>No priced fills.</p>'),
    ) +
    panel(
      'Excluded signals',
      gaps.length
        ? table(
            ['Session', 'Reason'],
            gaps.map(([d, reason]) => [day(d), esc(reason)]),
          ) + '<br><button id="gapCsv">Download exclusions</button>'
        : '<p>No signals were excluded for missing prices.</p>',
    )
  );
}
const journal = () => read('journal.' + active.id, []);
const today = () =>
  new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Kolkata' }).format(new Date());
function paper() {
  const data = journal(),
    after = active.test.days.at(-1),
    c = active.request;
  let balance = active.capital,
    peak = balance,
    worst = 0;
  const curve = data.map((r) => {
    balance = Math.round((balance + r.net) * 100) / 100;
    peak = Math.max(peak, balance);
    worst = Math.max(worst, (100 * (peak - balance)) / peak);
    return balance;
  });
  const rolling = data.slice(-20).reduce((n, r) => n + r.net, 0);
  const monitor =
    worst >= c.max_dd
      ? 'Drawdown limit reached'
      : data.length < 20
        ? 'Collecting sessions'
        : rolling <= 0
          ? 'Review recent losses'
          : 'Positive last 20 sessions';
  const first = new Date(after + 'T00:00Z');
  first.setUTCDate(first.getUTCDate() + 1);
  return (
    forwardPanel() +
    panel(
      'Paper monitor',
      `<p>Record daily simulated P&amp;L after ${day(after)}, net of all costs. Enter zero for a day without a trade. This manual journal stays in this browser. It cannot submit orders or change the original decision.</p>
    <div class="metrics">${metric('Logged sessions', data.length)}${metric('Net', money(balance - active.capital), color(balance - active.capital))}
    ${metric('Max drawdown', pct(worst))}${metric('Last 20 sessions', data.length >= 20 ? money(rolling) : '—')}</div>
    <p><b class="${worst >= c.max_dd || (data.length >= 20 && rolling <= 0) ? 'bad' : ''}">${monitor}</b> · Drawdown limit ${pct(c.max_dd)}</p>
    <form id="paperForm"><label>Session date<input id="paperDate" type="date" required min="${first.toISOString().slice(0, 10)}" max="${today()}" value="${today()}"></label>
    <label>Net P&amp;L (${c.market === 'NIFTY' ? 'INR' : 'USD'})<input id="paperNet" type="number" min="-10000000" max="10000000" step=".01" required></label>
    <button class="primary">Log session</button></form><p id="paperMessage" role="alert"></p>` +
        (data.length
          ? equity(
              curve,
              data.map((r) => r.day),
              active.capital,
            ) +
            table(
              ['Session', 'Net', 'Equity', ''],
              data
                .map((r, i) => [
                  day(r.day),
                  money(r.net),
                  money(curve[i]),
                  `<button class="link" data-edit="${i}">Edit</button>`,
                ])
                .reverse(),
            ) +
            '<br><button id="paperCsv">Export journal</button>'
          : ''),
    )
  );
}
const tabs = { review, trials, decay, trades, paper };
function renderTab(key) {
  document
    .querySelectorAll('[data-tab]')
    .forEach((el) => el.setAttribute('aria-pressed', el.dataset.tab === key));
  equityResize.disconnect();
  equityPlots = [];
  $('view').innerHTML = tabs[key]();
  for (const svg of $('view').querySelectorAll('[data-equity]')) {
    bindEquity(svg, equityPlots[Number(svg.dataset.equity)]);
  }
  if ($('fillCsv')) $('fillCsv').onclick = () => csv('fills', active.ledger);
  if ($('gapCsv'))
    $('gapCsv').onclick = () =>
      csv(
        'exclusions',
        Object.entries(active.missing).map(([date, reason]) => ({ date, reason })),
      );
  if ($('forward')) $('forward').onclick = replayForward;
  if ($('paperCsv')) $('paperCsv').onclick = () => csv('paper', journal());
  let editing;
  document.querySelectorAll('[data-edit]').forEach((button) => {
    button.onclick = () => {
      editing = journal()[Number(button.dataset.edit)]?.day;
      const row = journal().find((r) => r.day === editing);
      if (!row) return;
      $('paperDate').value = row.day;
      $('paperNet').value = row.net;
      $('paperForm').querySelector('button').textContent = 'Save correction';
      $('paperMessage').textContent = 'Editing ' + day(row.day);
      $('paperNet').focus();
    };
  });
  if ($('paperForm'))
    $('paperForm').onsubmit = (e) => {
      e.preventDefault();
      const data = journal().filter((r) => r.day !== editing),
        date = $('paperDate').value;
      if (data.some((r) => r.day === date)) {
        $('paperMessage').textContent = 'A result already exists for this date.';
        return;
      }
      data.push({ day: date, net: Number($('paperNet').value) });
      data.sort((a, b) => a.day.localeCompare(b.day));
      if (write('journal.' + active.id, data)) renderTab('paper');
    };
}

function save(report, c) {
  const seenKey = 'seen.' + c.market;
  const seen = new Set(read(seenKey, []));
  report.overlap = Math.max(report.reused, report.test.days.filter((d) => seen.has(d)).length);
  split(c)
    .flat()
    .forEach((d) => seen.add(d));
  report.id = crypto.randomUUID();
  report.saved = true;
  const label = c.market + ' · ' + report.trials[0].name + ' · ' + new Date().toLocaleString();
  const list = [{ id: report.id, label }, ...historyRows()];
  report.saved =
    write(seenKey, [...seen]) && write('run.' + report.id, report) && write('history', list);
}
function lock(value) {
  busy = value;
  for (const id of ['controls', 'reset', 'history', 'run']) $(id).disabled = value;
  $('run').textContent = value ? 'Testing candidates…' : 'Run experiment';
}
$('setup').onsubmit = async (e) => {
  e.preventDefault();
  if (busy) return;
  const c = settings();
  lock(true);
  newPlan();
  preview();
  $('info').textContent = 'Scoring candidates and checking later dates…';
  try {
    const report = await api('', c);
    save(report, c);
    show(report);
    historyMenu();
    if (matchMedia('(max-width:820px)').matches) $('workspace').scrollIntoView();
  } catch (e) {
    say(e.message);
    $('plan').hidden = false;
  } finally {
    lock(false);
    $('info').textContent = 'Research only · No broker connection';
  }
};
$('controls').oninput = (e) => {
  if (busy) return;
  newPlan();
  if (e.target.id === 'market') {
    $('slip').value = $('stop_pct').value = $('target_pct').value = '';
    configure(settings());
  } else preview();
};
$('history').onchange = async (e) => {
  const r = read('run.' + e.target.value, null);
  newPlan();
  if (!r) {
    await configure(defaults);
    return;
  }
  show(r);
  historyMenu();
  await configure(r.request);
};
$('reset').onclick = () => {
  newPlan();
  configure(defaults);
};
$('guide').onclick = () => $('method').showModal();
$('tabs').onclick = (e) => {
  if (e.target.dataset.tab) renderTab(e.target.dataset.tab);
};
async function start() {
  const meta = await api();
  defaults = meta.defaults;
  $('market').innerHTML = options(meta.markets);
  $('first_entry').innerHTML = options(meta.times);
  $('rounds').innerHTML = options([1, 2, 3, 4]);
  $('folds').innerHTML = options([2, 3, 4, 5, 6]);
  $('families').innerHTML = Object.entries(names)
    .map(([k, label]) => `<label><input type="checkbox" value="${k}">${label}</label>`)
    .join('');
  for (const [key, [name, min, max]] of Object.entries(inputs)) {
    const optional = defaults[key] === null;
    $(optional ? 'execution' : 'limits').insertAdjacentHTML(
      'beforeend',
      `<label>${name}<input id="${key}" type="number" min="${min}" max="${max}" step="${key === 'min_trades' ? 1 : 'any'}" ${optional ? 'placeholder="Off"' : 'required'}></label>`,
    );
  }
  for (const id of ['start', 'end']) {
    $(id).min = defaults.start;
    $(id).max = defaults.end;
  }
  historyMenu();
  await configure(defaults);
}
start().catch((e) => {
  say(e.message);
  $('info').textContent = 'Reload to retry.';
});

function forwardPanel() {
  if (!active.forward) {
    if (active.request.end >= defaults.end)
      return panel(
        'Forward replay',
        '<p>This run ends at the archive boundary. Add subsequent paper results below or reserve later sessions in another experiment.</p>',
      );
    return panel(
      'Forward replay',
      `<p>Apply the locked rules to the remaining archive after ${day(active.winner.end)}. This will mark these sessions as seen. Replay and paper results are separate.</p>
      <br><button id="forward">Replay later sessions</button><p role="alert" id="forwardError"></p>`,
    );
  }
  const t = active.forward.summary;
  const caution =
    t.dd >= active.request.max_dd || t.coverage < active.request.min_coverage || t.net <= 0;
  return panel(
    'Forward replay',
    `<p>${day(t.days[0])} – ${day(t.days.at(-1))} · ${t.days.length} sessions · ${active.forward.overlap} previously seen</p>
    <div class="metrics">${metric('Net', money(t.net), color(t.net))}${metric('Max drawdown', pct(t.dd))}
    ${metric('Priced signals', t.trades + ' / ' + t.attempts)}${metric('Price coverage', pct(t.coverage))}</div>
    <p>${caution ? 'Review required. Check losses, drawdown and missing fills.' : 'Positive net within the selected drawdown and coverage limits.'} The original decision is unchanged.</p><br>
    ${equity(t.curve, t.days, active.capital)}`,
  );
}
async function replayForward() {
  const report = active;
  $('forward').disabled = true;
  try {
    const data = await api('/forward', report.winner);
    const key = 'seen.' + report.request.market;
    const seen = new Set(read(key, []));
    data.overlap = Math.max(data.reused, data.summary.days.filter((d) => seen.has(d)).length);
    data.summary.days.forEach((d) => seen.add(d));
    report.forward = data;
    write(key, [...seen]);
    if (report.saved) write('run.' + report.id, report);
    if (report === active && $('forward')) renderTab('paper');
  } catch (error) {
    if (report === active && $('forward')) {
      $('forwardError').textContent = error.message;
      $('forward').disabled = false;
    }
  }
}

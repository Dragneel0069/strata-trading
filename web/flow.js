import { chartTools } from './chart-tools.js';
import { chainStats, validate as validateSession } from './structure.js';
import { analyse, validate, demo } from './tape.js';
const $ = (id) => document.getElementById(id);
for (const i of document.querySelectorAll('[data-icon]'))
  i.outerHTML =
    '<svg class="icon" aria-hidden="true"><use href="/static/icons.svg#' + i.dataset.icon + '"/></svg>';
const sid = crypto.randomUUID().replaceAll('-', '');
const n = (v, d = 5) =>
  Number.isFinite(v) ? v.toLocaleString('en-US', { maximumFractionDigits: d }) : '—';
const qty = (v) => n(v, 8);
const signed = (v) =>
  '<span class="' +
  (v > 0 ? 'pos' : v < 0 ? 'neg' : '') +
  '">' +
  (v > 0 ? '+' : '') +
  qty(v) +
  '</span>';
const ist = (t) => new Date(t + 19800000).toISOString().slice(11, 19);
const stamp = (t) => new Date(t + 19800000).toISOString().slice(0, 19).replace('T', ' ');
const empty = (t) => '<div class="quiet14">' + t + '</div>';
const row = (cells) => '<tr>' + cells.map((c) => '<td>' + c + '</td>').join('') + '</tr>';
const table = (labels, rows) =>
  '<table><thead><tr>' +
  labels.map((k) => '<th>' + k + '</th>').join('') +
  '</tr></thead><tbody>' +
  rows.join('') +
  '</tbody></table>';
const grid = (id, labels, rows, message) =>
  ($(id).innerHTML = rows.length
    ? '<div class="scroll14">' + table(labels, rows) + '</div>'
    : empty(message));
const fill = (side, frac) =>
  'linear-gradient(90deg, ' +
  (side > 0 ? '#cdf1e6' : '#fce1e6') +
  ' ' +
  100 * frac +
  '%, transparent 0)';
const names = { kraken: 'Kraken spot', kite: 'Zerodha futures', mt5: 'Vantage MT5' };
let markets = {},
  events = [],
  cursor = 0,
  view = 'footprint',
  timer = null,
  active = null,
  follow = false,
  stored = null,
  imported = null,
  busy = false;
const selected = () => $('library').value;
const windowSize = 2500;
const step = () => {
  if ($('step').value !== 'auto') return +$('step').value;
  const px = events[0]?.price ?? events[0]?.bid ?? events[0]?.bids?.[0]?.[0] ?? 0;
  return px > 10000 ? 5 : px > 500 ? 1 : px > 10 ? 0.1 : 0.0001;
};
function plot(a) {
  const panel = $('matrix'),
    size = step();
  if (view === 'delta') {
    $('legend').textContent = 'Cumulative buyer minus seller volume · from replay window start';
    if (a.delta == null) {
      panel.innerHTML = empty('Classified trades are required for volume delta.');
      return;
    }
    if (!panel.querySelector('.delta-chart')) {
      panel.innerHTML = '<div><svg class="delta-chart" role="img" aria-label="Cumulative volume delta"></svg></div>';
    }
    const svg = panel.querySelector('.delta-chart');
    const chart = chartTools(svg, () => plot(a));
    const barScope = [selected(), events[0]?.t, stored?.offset, $('bucket').value].join(':');
    const vs = [0, ...a.bars.map((b) => b.cvd)];
    const [start, end] = chart.range(vs.length, barScope);
    const width = svg.clientWidth;
    if (width < 200) return;
    const left = 83, right = width - 20, top = 30, bottom = 215;
    const visible = vs.slice(start, end);
    const hi = Math.max(...visible), lo = Math.min(...visible);
    const range = hi - lo || 1;
    const y = (v) => bottom - ((bottom - top) * (v - lo)) / range;
    const x = (i) => left + ((i - start) / (visible.length - 1 || 1)) * (right - left);
    const time = (i) => ist(a.bars[Math.max(0, i - 1)].at);
    const points = visible.map((v, i) => x(i + start) + ',' + y(v)).join(' ');
    chart.coordinates({
      width, height: 255, left, right, top, bottom, x, y,
      value: (py) => lo + (bottom - py) / (bottom - top) * range,
    });
    svg.setAttribute('viewBox', `0 0 ${width} 255`);
    svg.innerHTML = `
    ${lo <= 0 && hi >= 0 ? `<line x1="${left}" x2="${right}" y1="${y(0)}" y2="${y(0)}" stroke="#a5b1bc" stroke-dasharray="4 4"/>` : ''}
    <polyline points="${points}" fill="none" stroke="${a.delta < 0 ? '#d94657' : '#008568'}" stroke-width="2.5"/>
    <g fill="#566578" font-size="13"><text x="2" y="30">${n(hi, 4)}</text><text x="2" y="219">${n(lo, 4)}</text>
    <text x="${left}" y="244">${time(start)}</text><text x="${right}" y="244" text-anchor="end">${time(end - 1)}</text>
    <text class="delta-readout" x="${left}" y="15"></text></g>`;
    svg.onpointermove = (event) => {
      const px = event.clientX - svg.getBoundingClientRect().left;
      const i = Math.min(end - 1, Math.max(start,
        Math.round(start + (px - left) / (right - left) * (visible.length - 1))));
      svg.querySelector('.delta-readout').textContent = time(i) + ' IST · ' + n(vs[i], 4);
    };
    svg.onpointerleave = () => { svg.querySelector('.delta-readout').textContent = ''; };
    return;
  }
  const book = view === 'heatmap';
  const maps = a.bars.slice(-24).map((b) => (book ? b.depth : b.cells));
  let prices = [...new Set(maps.flatMap((m) => [...m.keys()]))].sort((a, b) => b - a);
  const all = prices.length;
  if (all > 60) {
    const last = [...maps].reverse().find((m) => m.size);
    const center = prices.indexOf([...last.keys()][0]),
      start = Math.max(0, Math.min(center - 30, all - 60));
    prices = prices.slice(start, start + 60);
  }
  const value = (r) => (book ? r.bid + r.ask : r.buy + r.sell);
  const peak = Math.max(1e-12, ...maps.flatMap((m) => [...m.values()].map(value)));
  $('legend').textContent =
    (book ? 'Bid / Ask · last displayed depth' : 'Sell / Buy · classified trades') +
    ' · Price step ' +
    n(size) +
    ' · Latest ' +
    maps.length +
    ' occupied buckets · ' +
    prices.length +
    ' of ' +
    all +
    ' levels · darker means larger';
  if (!prices.length) {
    panel.innerHTML = empty(
      book
        ? 'No book depth in this window. A bid and ask alone cannot show size.'
        : 'No reported trades. Quotes are excluded from the footprint.',
    );
    return;
  }
  const cells = prices.map(
    (price) =>
      '<tr><td>' +
      n(price) +
      '</td>' +
      maps
        .map((m) => {
          const r = m.get(price);
          if (!r) return '<td></td>';
          const [l, h] = book ? [r.bid, r.ask] : [r.sell, r.buy];
          const alpha = 0.05 + 0.32 * Math.sqrt(value(r) / peak);
          const rgb = l === h ? '112,131,152' : (book ? l > h : h > l) ? '0,166,127' : '225,60,86';
          return `<td title="Unclassified ${qty(r.unknown)}" style="background-color:rgba(${rgb},${alpha})">${qty(l)} / ${qty(h)}</td>`;
        })
        .join('') +
      '</tr>',
  );
  panel.innerHTML = table(['Price', ...a.bars.slice(-24).map((b) => ist(b.at))], cells);
  panel.scrollLeft = panel.scrollWidth;
}
function render() {
  $('view').hidden = !events.length;
  $('older').disabled = !stored || !stored.offset;
  $('newer').disabled = !stored || stored.offset + events.length >= stored.total;
  $('greeks').hidden = $('chain').hidden = !stored?.chains;
  $('saveTape').disabled = $('csvTape').disabled = !events.length;
  const label = stored
    ? names[stored.run.source] + ' · ' + stored.run.symbol + ' · #' + stored.run.id
    : selected() === 'file'
      ? 'Imported replay'
      : 'Generated demo · synthetic trades and depth';
  const followsRecording = Boolean(follow && stored && active === stored.run.id);
  const status = followsRecording ? '' : selected() === 'demo' ? 'SIMULATED' : 'REPLAY';
  $('title').textContent = status ? status + ' · ' + label : label;
  if (!events.length) {
    $('quality').textContent = 'No observations yet. Waiting for feed data.';
    return;
  }
  const prefix = events.slice(0, cursor),
    a = analyse(prefix, +$('bucket').value, step(), +$('factor').value);
  const at = prefix.at(-1).t,
    age = Math.max(0, Math.floor((Date.now() - at) / 1000));
  const timeState =
    followsRecording
      ? (stored.message?.startsWith('Feed unavailable') ? ' · DISCONNECTED' :
          age > 45 ? ' · STALE' : ' · LIVE') + ' · last event ' + age + 's ago'
      : ' · ' + status;
  $('quality').textContent =
    stamp(prefix[0].t) +
    ' – ' +
    stamp(at) +
    ' IST · events ' +
    ((stored?.offset || 0) + 1) +
    '–' +
    ((stored?.offset || 0) + cursor) +
    ' of ' +
    (stored?.total || events.length) +
    ' · ' +
    a.gaps +
    ' gaps >60s · ' +
    (stored?.run.retries || 0) +
    ' retries' +
    timeState +
    (follow && a.trades
      ? ' · last trade ' +
        Math.max(0, Math.floor((Date.now() - prefix.findLast((r) => r.kind === 'trade').t) / 1000)) +
        's ago'
      : '');
  $('overview').innerHTML = [
    ['Buyer volume', a.buy + a.sell ? qty(a.buy) : '—'],
    ['Seller volume', a.buy + a.sell ? qty(a.sell) : '—'],
    ['Volume delta', signed(a.delta)],
    ['Depth imbalance', Number.isFinite(a.imbalance) ? n(100 * a.imbalance, 1) + '%' : '—'],
    ['Point of control', n(a.poc)],
    ['Large prints', a.trades ? a.large.length : '—'],
  ]
    .map(([k, v]) => '<div>' + k + '<b>' + v + '</b></div>')
    .join('');
  plot(a);
  $('profileNote').textContent =
    '70% area ' + n(a.low) + ' – ' + n(a.high) + ' · Unclassified ' + qty(a.unknown);
  const top = Math.max(1e-12, ...a.levels.map((r) => r.total));
  grid(
    'profile',
    ['Price', 'Volume', 'Delta'],
    a.levels.map((r) =>
      row([
        n(r.price),
        '<div style="background:' + fill(r.buy - r.sell, r.total / top) + '">' + qty(r.total) + '</div>',
        r.buy + r.sell ? signed(r.buy - r.sell) : '—',
      ]),
    ),
    'No trade volume.',
  );
  const q = a.quote;
  $('bookNote').textContent = q
    ? ist(q.t) + ' · Spread ' + n(a.ask - a.bid) + ' · ' + a.books + ' books'
    : 'No book observations.';
  const ladder = [...(q?.asks || [])]
    .reverse()
    .map(([p, v]) => row(['', n(p), '<span class="neg">' + qty(v) + '</span>']))
    .concat((q?.bids || []).map(([p, v]) => row(['<span class="pos">' + qty(v) + '</span>', n(p), ''])));
  grid('ladder', ['Bid', 'Price', 'Ask'], ladder, 'No depth with reported sizes.');
  const alerts = a.alerts
    .concat(
      a.large.map((r) => ({
        at: r.t,
        label: r.side + ' ' + n(r.ratio, 1) + '× · ' + qty(r.size),
        price: r.price,
      })),
    )
    .sort((a, b) => b.at - a.at);
  grid(
    'alerts',
    ['IST', 'Event', 'Price'],
    alerts.slice(0, 60).map((r) => row([ist(r.at), r.label, n(r.price)])),
    'No qualifying activity yet.',
  );
  const selectedRows = prefix.filter((r) => $('filter').value === 'all' || r.kind === $('filter').value);
  grid(
    'log',
    ['Time IST', 'Event', 'Side', 'Price', 'Size', 'Bid', 'Ask', 'OI'],
    selectedRows
      .slice(-100)
      .reverse()
      .map((r) =>
        row([
          ist(r.t) + '.' + String(r.t % 1000).padStart(3, '0'),
          r.kind,
          r.side || '—',
          n(r.price),
          qty(r.size),
          n(r.bid ?? r.bids?.[0]?.[0]),
          n(r.ask ?? r.asks?.[0]?.[0]),
          n(r.oi, 0),
        ]),
      ),
    'No matching events.',
  );
  $('clock').textContent = ist(at);
  $('cursor').max = events.length;
  $('cursor').value = cursor;
  $('back').disabled = cursor === 1;
  $('forward').disabled = cursor === events.length;
  $('play').disabled = events.length < 2;
}

function pause() {
  clearInterval(timer);
  timer = null;
  $('play').textContent = 'Play';
  follow = false;
}
function seek(i) {
  pause();
  cursor = Math.max(1, Math.min(events.length, i));
  render();
}
function error(e) {
  $('error').hidden = !e;
  $('error').textContent = e?.message || '';
}
function use(list, record = null) {
  validateOrEmpty(list);
  stored = record;
  events = list;
  cursor = list.length;
  render();
}
function validateOrEmpty(list) {
  if (list.length) validate(list);
}
async function api(path, payload) {
  const r = await fetch('/api/flow' + path, {
    method: payload ? 'POST' : 'GET',
    headers: { 'X-Workspace': sid, 'Content-Type': 'application/json' },
    body: payload ? JSON.stringify(payload) : undefined,
    signal: AbortSignal.timeout(18000),
  });
  if (!r.headers.get('content-type')?.includes('application/json'))
    throw Error('Recorder unavailable. Refresh and retry.');
  const data = await r.json();
  if (!r.ok) throw Error(data.error || 'Recorder unavailable.');
  return data;
}
async function work(job) {
  if (busy) return;
  busy = true;
  error(null);
  for (const el of [
    $('start'),
    $('refresh'),
    $('stop'),
    $('library'),
    $('older'),
    $('newer'),
    $('chain'),
    $('greeks'),
    $('latest'),
    $('openFile'),
  ])
    el.disabled = true;
  try {
    await job();
  } catch (e) {
    pause();
    error(e);
  } finally {
    busy = false;
    for (const el of [$('refresh'), $('library'), $('chain'), $('greeks'), $('latest'), $('openFile')])
      el.disabled = false;
    $('older').disabled = !stored || !stored.offset;
    $('newer').disabled = !stored || stored.offset + events.length >= stored.total;
    $('start').disabled = !!active;
    $('stop').disabled = !active;
  }
}
function listSessions(data, choice) {
  active = data.active;
  $('status').textContent =
    (active ? 'Recording #' + active + ' · ' : '') +
    data.message +
    ' ' +
    data.chainStatus +
    (active
      ? ' · Recording continues after closing the tab.'
      : ' · Recordings are stored on this computer.');
  const options = [new Option('Generated demo', 'demo')];
  if (imported) options.push(new Option('Imported replay', 'file'));
  for (const s of data.sessions)
    options.push(new Option('#' + s.id + ' · ' + s.symbol + ' · ' + stamp(s.started), String(s.id)));
  $('library').replaceChildren(...options);
  $('library').value = choice;
}
async function read(key = selected(), offset = null, polling = false) {
  const local = ['demo', 'file'].includes(key);
  const params = new URLSearchParams();
  if (!local) params.set('key', key);
  if (offset != null) params.set('offset', offset);
  const v = await api('/read?' + params);
  if (polling && !follow) return;
  listSessions(v, key);
  if (local) {
    use(key === 'file' ? imported : demo());
    return;
  }
  follow = offset === null && active === v.run.id;
  use(v.events, v);
}
function symbols() {
  const src = $('venue').value;
  $('symbol').replaceChildren(...markets[src].map((k) => new Option(k, k)));
  $('suffixBox').hidden = src !== 'mt5';
}
$('venue').onchange = symbols;
$('start').onclick = () =>
  work(async () => {
    pause();
    const source = $('venue').value;
    const data = await api('/start', {
      source,
      symbol: $('symbol').value,
      suffix: source === 'mt5' ? $('suffix').value : '',
    });
    active = data.key;
    await read(String(active));
  });
$('stop').onclick = () =>
  work(async () => {
    pause();
    await api('/stop/' + active, {});
    await read();
  });
$('library').onchange = $('refresh').onclick = () =>
  work(() => {
    pause();
    return read();
  });
$('older').onclick = () =>
  work(() => {
    pause();
    return read(selected(), Math.max(0, stored.offset - windowSize));
  });
$('newer').onclick = () =>
  work(() => {
    pause();
    return read(selected(), stored.offset + windowSize);
  });
$('back').onclick = () => seek(cursor - 1);
$('forward').onclick = () => seek(cursor + 1);
$('latest').onclick = () =>
  stored
    ? work(() => {
        pause();
        return read();
      })
    : seek(events.length);
$('cursor').oninput = (e) => seek(+e.target.value);
$('play').onclick = () => {
  if (timer) {
    pause();
    return;
  }
  pause();
  if (cursor === events.length) cursor = 1;
  $('play').textContent = 'Pause';
  render();
  timer = setInterval(() => {
    cursor++;
    if (cursor >= events.length) pause();
    render();
  }, 350);
};
for (const key of ['bucket', 'factor', 'step', 'filter']) $(key).onchange = render;
for (const key of ['footprint', 'heatmap', 'delta'])
  $(key).onclick = () => {
    view = key;
    for (const el of $('modes').children) el.setAttribute('aria-pressed', el.id === key);
    render();
  };
function download(name, content, format = 'application/json') {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([content], { type: format }));
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1500);
}
$('chain').onclick = () =>
  work(async () => {
    const payload = await api('/chain/' + stored.run.id);
    download('nifty-recorded-' + payload.day + '.json', JSON.stringify(payload));
  });
$('greeks').onclick = () =>
  work(async () => {
    const session = validateSession(await api('/chain/' + stored.run.id));
    const rows = [
      'day,expiry,bar_close_ist,observed,spot_close,strike,side,oi,iv_fraction,delta,gamma,theta_per_day,vega_per_point',
    ];
    for (const [i, b] of session.frames.entries()) {
      const stats = chainStats(session, i);
      for (const r of stats?.rows || [])
        for (const side of ['call', 'put']) {
          const leg = r[side];
          rows.push(
            [
              session.day,
              session.expiry,
              b.time,
              b.observed,
              b.close,
              r.strike,
              side,
              leg.oi,
              leg.iv,
              leg.delta,
              leg.gamma,
              leg.theta,
              leg.vega,
            ].join(','),
          );
        }
    }
    if (rows.length === 1) throw Error('No completed bar has a chain from the preceding minute yet.');
    download('nifty-greeks-' + session.day + '.csv', rows.join('\r\n'), 'text/csv');
  });
$('saveTape').onclick = () =>
  download(
    'strata-tape.json',
    JSON.stringify({
      format: 'strata-tape-v1',
      source: stored?.run.source || selected(),
      symbol: stored?.run.symbol || null,
      events: events.slice(0, cursor),
    }),
  );
$('csvTape').onclick = () => {
  const rows = ['utc,source,symbol,kind,side,price,size,bid,ask,oi'];
  for (const r of events.slice(0, cursor))
    rows.push(
      [
        new Date(r.t).toISOString(),
        stored?.run.source || selected(),
        stored?.run.symbol,
        r.kind,
        r.kind === 'trade' ? r.side : '',
        r.price,
        r.size,
        r.bid ?? r.bids?.[0]?.[0],
        r.ask ?? r.asks?.[0]?.[0],
        r.oi,
      ].join(','),
    );
  download('strata-tape.csv', rows.join('\r\n'), 'text/csv');
};
$('openFile').onclick = () => {
  $('file').value = '';
  $('file').click();
};
$('file').onchange = () =>
  work(async () => {
    pause();
    const file = $('file').files[0];
    if (!file || file.size > 20000000) throw Error('Select a replay under 20 MB.');
    let value;
    try {
      value = JSON.parse(await file.text());
    } catch {
      throw Error('Invalid tape JSON. Choose a saved replay.');
    }
    if (value?.format !== 'strata-tape-v1') throw Error('Choose a Strata tape JSON.');
    imported = validate(value.events);
    if (![...$('library').options].some((o) => o.value === 'file'))
      $('library').add(new Option('Imported replay', 'file'));
    $('library').value = 'file';
    use(imported);
  });
setInterval(() => {
  if (busy || !active) return;
  if (follow && stored?.run.id === active) work(() => read(selected(), null, true));
  else if ($('status').textContent.includes('Stopping'))
    work(async () => listSessions(await api('/read'), selected()));
}, 3000);
use(demo());
work(async () => {
  markets = await api('');
  $('venue').replaceChildren(...Object.keys(markets).map((k) => new Option(names[k], k)));
  symbols();
  const data = await api('/read');
  if (data.active) await read(String(data.active));
  else listSessions(data, 'demo');
});

window.addEventListener('resize', () => {
  if (view === 'delta' && events.length) render();
});

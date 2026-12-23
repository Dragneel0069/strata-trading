import { quantInputs, ruleOptions, strategyParams, ruleGuide, rules, usesRanges } from './rules.js';
import { showComparison } from './compare.js';
import { niftyGuide, csvGuide, selectSource, renderOptions } from './nifty.js';
import { $, icon, num, pct, cls, price, when, currency, strategies, intervals } from './chart.js';
import { download, report } from './report.js';

for (const i of document.querySelectorAll('[data-icon]')) i.outerHTML = icon(i.dataset.icon);
const sid = localStorage.strataId || crypto.randomUUID().replaceAll('-', '');
localStorage.strataId = sid;
let init,
  config,
  run,
  notice,
  loading = false;
const names = {
  public: 'Public history',
  nse_chart: 'NSE intraday replay',
  csv: 'Import CSV',
  sample: 'Generated sample',
  mt5: 'Vantage MT5',
  kite: 'Zerodha Kite',
};
const allNumbers = {
  ...quantInputs,
  fast: ['Fast EMA', 2, 499, 1],
  slow: ['Slow EMA', 3, 500, 1],
  period: ['RSI period', 2, 500, 1],
  lower: ['Buy below', 1, 99, 0.1],
  upper: ['Sell above', 1, 99, 0.1],
  threshold: ['Threshold', 0.001, 100, 'any', '%'],
  window: ['Lookback', 1, 500, 1],
  capital: ['Initial capital', 1, 1e10, 'any'],
  fee: ['Fee per fill', 0, 500, 'any', 'bps'],
  slip: ['Slippage', 0, 500, 'any', 'bps'],
  allocation: ['Position size', 0.001, 100, 'any', '%'],
  stop: ['Stop loss', 0, 100, 'any', '%'],
  target: ['Premium target', 0, 10000, 'any', '%'],
  loss_limit: ['Max drawdown', 0.001, 100, 'any', '%'],
};
const broker = () => (['NSE', 'NIFTY'].includes(config.market) ? 'kite' : 'mt5');
const symDefault = (market, source) =>
  market === 'Crypto' && source !== 'public' ? 'BTCUSD' : init.symbols[market][0];
const sourceReady = () => init.ready[broker()];
const opt = (v, label) => `<option value="${v}">${label}</option>`;
function toast(msg) {
  $('toast').textContent = msg;
  $('toast').hidden = false;
  clearTimeout(notice);
  notice = setTimeout(() => ($('toast').hidden = true), 4200);
}
function error(msg = '') {
  $('formError').textContent = msg;
  $('formError').hidden = !msg;
  if (msg) {
    collapse(false);
    toast(msg);
  }
}
async function api(url, payload) {
  const opts = { headers: { 'X-Workspace': sid } };
  if (payload) {
    opts.method = 'POST';
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(payload);
  }
  const response = await fetch('/api/' + url, opts);
  const data = await response.json().catch(() => null);
  if (!response.ok)
    throw Error(data?.error || 'Could not reach the local service. Check the server and retry.');
  return data;
}
function showDialog(title, html) {
  $('dialog').classList.remove('comparison');
  $('dialogTitle').textContent = title;
  $('dialogBody').innerHTML = html;
  if (!$('dialog').open) $('dialog').showModal();
  $('dialogBody').parentElement.scrollTop = 0;
}
const close = () => $('dialog').close();
$('closeDialog').onclick = close;
$('dialog').onclick = (e) => {
  if (e.target === $('dialog')) close();
};
const guides = {
  nifty: ['NIFTY options guide', niftyGuide],
  help: [
    'Data & broker setup',
    `<p>Strata simulates long-only positions. No orders go to a broker.</p>
    <h3>Zerodha Kite · NSE &amp; NFO</h3><p>£READYK Run the downloaded backtester locally with KITE_API_KEY and KITE_ACCESS_TOKEN in the server environment. A market data subscription may be required. For NIFTY options, select an active NFO expiry and strike. <button class="link" data-open="nifty">NIFTY options guide</button></p>
    <h3>Vantage MT5 · Crypto and forex</h3><p>£READYM On Windows, log into your Vantage terminal, add the symbol to Market Watch and run the local server with MetaTrader5 installed and ENABLE_MT5=1. Use the exact symbol, including suffixes. Only USD quotes are supported.</p>
    <h3>Public history</h3><p>Yahoo Finance provides NSE and indicative forex prices. Binance spot provides crypto bars in USDT, including taker buy volume. Broker prices and spreads can differ. Public coverage depends on the provider. Check the actual dates in Summary.</p>
    <h3>Simulation assumptions</h3><p>Signals use completed observations and execute at the next open or quote with costs. Replay closes any remaining position on the final close. Buy &amp; hold invests all starting cash without costs. Drawdown limits and stops are evaluated per observation. Gaps can exceed them.</p>
    <p>Forex and crypto use underlying units with no leverage, contract multiplier, swaps or margin. Cash equity taxes, dividends and liquidity constraints are excluded. NIFTY options use estimated charges. These are research simulations.</p>
    <h3>Workspace storage</h3><p>The server keeps the last eight runs in memory. Sessions expire after two hours idle or a server restart. Export your results before leaving.</p>
    <div class="actions"><button data-open="csvHelp" class="secondary">CSV guide</button><a class="primary" href="/source.zip" download>${icon('download')} Download source</a></div>`,
  ],
  strategies: [
    'Strategy guide',
    `<p>NIFTY strategies buy calls on bullish signals and puts on bearish signals. A neutral exit closes the position. Other markets go long or flat. Orders fill on the next observation. Periods count bars in a replay and snapshots in a quote CSV.</p>
    <button class="link" data-open="nifty">NIFTY options rules</button>` + ruleGuide,
  ],
  csvHelp: [
    'Import market data',
    csvGuide +
      `<h3>Other markets</h3><p>Choose one instrument per file. Use up to 50,000 rows and 8 MB in ascending order. Supply ISO dates or timestamps. Zoned timestamps are converted to UTC. Unzoned times are used as provided.</p>
    <h3>Price bars</h3><p>Use timestamp, open, high, low, close and volume. For volume delta add buy_volume, the amount of buyer-initiated trading in the same units as volume.</p>
    <h3>Book snapshots</h3><p>Use timestamp, bid, ask, bid_size, ask_size. Each row is a single observation.</p>
    <h3>MT5 files</h3><p>Tab-separated bars with DATE and TIME columns and angle-bracket headers are supported. Tick volume is not classified trade volume. Select the timeframe of your original file. Imports are not resampled.</p>
    <div class="actions"><button data-example="bars" class="secondary">Example bars</button><button data-example="book" class="secondary">Example book</button></div>`,
  ],
};
function open(name) {
  if (name === 'history') {
    showDialog(
      'Run history',
      init.runs
        .map(
          (r) =>
            `<button class="historyitem" data-run="${r.id}"><span>${r.config.symbol} · ${strategies[r.config.strategy]}<small>${r.config.start} – ${r.config.end} · ${intervals[r.config.interval]}</small><small>${r.name} · ${new Date(r.at).toLocaleTimeString()}</small></span><b class="${cls(r.pct)}">${pct(r.pct)}</b></button>`,
        )
        .join('') +
        '<p class="note">Up to eight runs are kept in this session. Choose a run to restore its data and settings.</p>',
    );
    return;
  }
  const [title, body] = guides[name];
  showDialog(
    title,
    body
      .replace('£READYK', init.ready.kite ? 'Credentials configured.' : 'Offline.')
      .replace('£READYM', init.ready.mt5 ? 'Terminal integration enabled.' : 'Offline.'),
  );
}
function csvExample(book) {
  const out = [
    book ? 'timestamp,bid,ask,bid_size,ask_size' : 'timestamp,open,high,low,close,volume,buy_volume',
  ];
  let p = 100;
  for (let i = 0; i < 120; i++) {
    const t = new Date(Date.UTC(2025, 0, 1, 0, i)).toISOString(),
      a = p;
    p = 100 + Math.sin(i / 6) * 2;
    out.push(
      book
        ? [t, p - 0.02, p + 0.02, Math.round(60 + 30 * Math.sin(i / 5)), 60].join(',')
        : [
            t,
            a,
            Math.max(p, a) + 0.2,
            Math.min(p, a) - 0.2,
            p,
            100,
            Math.round(50 + 20 * Math.sin(i / 4)),
          ].join(','),
    );
  }
  download(book ? 'sample-book.csv' : 'sample-bars.csv', out.join('\n'));
}
document.addEventListener('click', async (e) => {
  const btn = e.target.closest('button');
  if (!btn) return;
  const d = btn.dataset;
  if (d.open) open(d.open);
  if (d.example) csvExample(d.example === 'book');
  if (d.run) {
    close();
    await restore(d.run);
  }
});
function inputField(key) {
  const [name, min, max, step, suffix] = allNumbers[key];
  return `<div><label for="${key}">${name}</label><div class="input">${key === 'capital' ? `<span class="prefix">${currency(config)}</span>` : ''}<input id="${key}" required type="number" min="${min}" max="${max}" step="${step}" value="${config[key]}">${suffix ? `<span class="suffix">${suffix}</span>` : ''}</div></div>`;
}
function note(id, text) {
  $(id).hidden = !text;
  $(id).textContent = text;
}
function refreshNotes() {
  let detail = '';
  if (config.source === broker())
    detail = sourceReady()
      ? 'Local connector configured.'
      : 'Offline here. Connect locally or import a broker CSV.';
  if (config.source === 'csv' && init.csv)
    detail =
      num(init.csv.count, 0) +
      ' rows · ' +
      (init.csv.depth ? 'Book snapshots' : init.csv.flow ? 'Price & trade volume' : 'Price bars');
  if (config.source === 'public' && config.market === 'Crypto')
    detail =
      'Binance spot · USDT. For Vantage prices choose MT5 or CSV.' +
      (init.cached ? ' Hourly preview covers 2025.' : '');
  if (config.source === 'public' && config.market === 'Forex')
    detail = 'Indicative Yahoo Finance rates. Use MT5 for Vantage prices.';
  if (config.source === 'sample')
    detail = 'Synthetic data for testing only. Limited to 5,000 observations.';
  note('sourceNote', detail);
  const flow = config.strategy === 'delta',
    book = config.strategy === 'book';
  let msg = '';
  if (book) msg = 'Use a book snapshot CSV or the generated sample.';
  if (flow)
    msg = 'Needs taker buy volume. Use public crypto history, a classified CSV or the generated sample.';
  note('strategyNote', msg);
}
function updateForm() {
  const c = config,
    m = c.market;
  error();
  const nifty = m === 'NIFTY';
  const sources = nifty
    ? [...(init.options.nse_chart.length ? ['nse_chart'] : []), 'kite', 'csv', 'sample']
    : ['public', broker(), 'csv', 'sample'];
  if (!sources.includes(c.source)) c.source = sources[0];
  for (const btn of $('market').children) {
    btn.classList.toggle('active', btn.dataset.market === m);
    btn.setAttribute('aria-pressed', btn.dataset.market === m);
  }
  $('source').innerHTML = sources.map((key) => opt(key, names[key])).join('');
  $('source').value = c.source;
  $('fileArea').hidden = c.source !== 'csv';
  const pub = c.source === 'public';
  $('publicSym').hidden = !pub;
  $('custom').hidden = pub;
  $('custom').disabled = pub;
  $('custom').required = !pub;
  $('symLabel').htmlFor = pub ? 'symbol' : 'custom';
  $('symbol').innerHTML = (init.symbols[m] || []).map((sym) => opt(sym, sym)).join('');
  if (pub && !init.symbols[m].includes(c.symbol)) c.symbol = symDefault(m, c.source);
  $('symbol').value = c.symbol;
  $('custom').value = c.symbol;
  $('dates').hidden = false;
  const allowed = nifty
    ? ['1m', '5m', '15m']
    : pub && (m !== 'Crypto' || init.cached)
      ? ['1d', '1h']
      : ['1d', '1h', '15m', '5m', '1m'];
  if (c.source === 'csv' || (!nifty && c.source === 'sample')) allowed.push('tick');
  if (!allowed.includes(c.interval)) c.interval = allowed[0];
  $('interval').innerHTML = allowed.map((key) => opt(key, intervals[key])).join('');
  $('strategy').innerHTML = ruleOptions(nifty);
  quantLink(c);
  for (const k of ['start', 'end', 'strategy', 'interval']) $(k).value = c[k];
  $('start').disabled = false;
  $('end').disabled = false;
  $('params').innerHTML = strategyParams[c.strategy].map(inputField).join('');
  $('funds').innerHTML = inputField('capital');
  const fields = nifty
    ? [...(c.cost_model === 'bps' ? ['fee'] : []), 'slip', 'allocation', 'stop', 'target', 'loss_limit']
    : ['fee', 'slip', 'allocation', 'stop', 'loss_limit'];
  $('riskfields').innerHTML = fields.map(inputField).join('');
  refreshNotes();
  renderOptions(c, init, () => {
    remember();
    updateForm();
    changed();
  });
  if (quantInputs[strategyParams[c.strategy][0]]) {
    let text = rules[c.strategy].description;
    if (nifty && usesRanges(c.strategy) && c.source === 'csv' && !init.csv?.ranges)
      text += ' Ranges use sampled prices.';
    note('strategyNote', text);
  }
  if (nifty) {
    document.querySelector('label[for=stop]').textContent = 'Premium stop';
    document.querySelector('label[for=allocation]').textContent = 'Cash limit';
  }
  $('pageTitle').textContent = nifty ? 'NIFTY options backtest' : 'Strategy backtest';
  if (!$('collapse').textContent) collapse(false);
}
function remember() {
  for (const k of Object.keys(allNumbers))
    if ($(k) && $(k).validity.valid && $(k).value !== '') config[k] = Number($(k).value);
  if (config.market === 'NIFTY') {
    config.lots = Number($('lots').value);
    config.direction = $('direction').value;
    config.square_off = $('square_off').value;
    config.symbol = 'NIFTY';
  } else config.symbol = config.source === 'public' ? $('symbol').value : $('custom').value.trim();
  for (const k of ['start', 'end', 'strategy', 'interval']) config[k] = $(k).value;
}
function readConfig() {
  remember();
  return { ...config };
}
function marketChange(m) {
  remember();
  if (m === 'NIFTY') {
    if (config.market !== 'NIFTY') config = { ...init.defaults };
    if (config.interval === 'tick' && config.source === 'kite') config.interval = '5m';
    updateForm();
    return;
  }
  if (config.market === 'NIFTY') config = { ...init.cash };
  config.market = m;
  config.source = init.ready[broker()] ? broker() : 'public';
  config.symbol = symDefault(m, config.source);
  config.capital = m === 'NSE' ? 100000 : 10000;
  config.fee = { NSE: 5, Crypto: 10, Forex: 0 }[m];
  config.slip = m === 'Forex' ? 1 : 2;
  config.interval = '1d';
  updateForm();
}
$('market').onclick = (e) => {
  if (e.target.dataset.market) marketChange(e.target.dataset.market);
};
$('source').onchange = () => {
  remember();
  if (config.market === 'NIFTY') {
    config.source = $('source').value;
    selectSource(config, init);
    updateForm();
    return;
  }
  const prev = config.source;
  config.source = $('source').value;
  if (config.market === 'Crypto' && (config.source === 'public' || prev === 'public'))
    config.symbol = symDefault(config.market, config.source);
  if (config.source === 'csv' && init.csv && !init.csv.nifty) applyCsv();
  if (config.source === 'sample' && config.strategy === 'book') config.interval = 'tick';
  updateForm();
};
$('strategy').onchange = () => {
  remember();
  if (config.strategy === 'book' && ['sample', 'csv'].includes(config.source)) config.interval = 'tick';
  updateForm();
};
$('defaults').onclick = () => {
  config = { ...init.defaults };
  $('risk').open = false;
  updateForm();
  toast('Configuration reset');
};
$('upload').onclick = () => $('csv').click();
function applyCsv() {
  if (config.market === 'NIFTY') {
    selectSource(config, init);
    return;
  }
  config.start = init.csv.start;
  config.end = init.csv.end;
  if (init.csv.depth) {
    config.interval = 'tick';
    config.strategy = 'book';
  } else if (config.strategy === 'book') {
    config.strategy = init.csv.flow ? 'delta' : 'ema';
    config.interval = '1d';
  }
}
$('csv').onchange = async () => {
  const f = $('csv').files[0];
  if (!f) return;
  try {
    if (f.size > 8e6) throw Error('CSV exceeds 8 MB.');
    const bytes = await f.arrayBuffer(),
      u = new Uint8Array(bytes);
    const text = new TextDecoder(u[0] === 255 && u[1] === 254 ? 'utf-16le' : 'utf-8').decode(bytes);
    init.csv = await api('import', { text, nifty: config.market === 'NIFTY' });
    remember();
    applyCsv();
    updateForm();
    changed();
    toast(num(init.csv.count, 0) + ' observations imported');
  } catch (e) {
    error(e.message);
  }
  $('csv').value = '';
};
function busy(active) {
  loading = active;
  $('submit').disabled = active;
  $('submit').innerHTML = active ? 'Loading…' : icon('play') + 'Run backtest';
  $('compare').disabled = active || !run;
  $('setup').inert = active;
  if (!active && run) changed();
}
function setRun(value) {
  run = value;
  const wickline = $('wicklineRun');
  wickline.hidden = value.config.interval === 'tick' ||
    value.curve.some((r) => r[4] == null || r[5] == null || r[6] == null);
  wickline.href = '/wickline/#' + new URLSearchParams({
    s: 'STRATA:' + value.config.symbol + '@' + value.id, tf: value.config.interval,
  });
  init.runs = value.runs;
  init.csv = value.csv ?? init.csv;
  config = { ...value.config };
  updateForm();
  report(value, showDialog);
  collapse(true);
  $('runStrip').hidden = true;
}
function collapse(value) {
  document.querySelector('aside').classList.toggle('collapsed', value);
  $('collapse').innerHTML = (value ? 'Edit' : 'Hide') + icon('chevron-down');
  $('collapse').setAttribute('aria-expanded', String(!value));
  $('mobileSummary').textContent =
    (config.market === 'NIFTY' ? 'NIFTY 50' : config.symbol) +
    ' · ' +
    strategies[config.strategy] +
    ' · ' +
    intervals[config.interval];
}
$('collapse').onclick = () => collapse(!document.querySelector('aside').classList.contains('collapsed'));
$('changeTimeframe').onclick = () => {
  collapse(false);
  $('interval').focus();
};
function quantLink(c) {
  const fxPairs = ['EURUSD', 'GBPUSD', 'AUDUSD', 'NZDUSD', 'USDJPY', 'USDCHF', 'USDCAD', 'USDINR'];
  const link = $('openQuant');
  link.hidden = !(
    c.market === 'NIFTY' ||
    (c.market === 'Forex' && fxPairs.includes(c.symbol) && rules[c.strategy]?.group !== 'Order flow')
  );
  if (link.hidden) return;
  const query = new URLSearchParams({
    rule: c.strategy,
    market: c.market === 'NIFTY' ? 'NIFTY' : c.symbol,
  });
  for (const k of strategyParams[c.strategy]) query.set(k, c[k]);
  link.href = '/quant?' + query.toString();
}
function changed() {
  const base = run;
  const c = readConfig();
  quantLink(c);
  if (!base) return;
  const changed =
    $('params').querySelector(':invalid') !== null || Object.keys(c).some((k) => c[k] !== base.config[k]);
  $('runStrip').hidden = !changed;
  $('compare').disabled = changed || loading;
  $('compare').title = changed
    ? 'Run your changed settings before comparing strategies.'
    : 'Compare rules on the saved price history.';
}
$('setup').addEventListener('change', changed);
$('setup').addEventListener('input', (e) => {
  if (e.target.tagName === 'INPUT' && e.target.type !== 'file') changed();
});
$('market').addEventListener('click', changed);
$('defaults').addEventListener('click', changed);
$('undoSettings').onclick = () => {
  const base = run;
  config = { ...base.config };
  updateForm();
  changed();
};
$('compare').onclick = async () => {
  if (!run || loading) return;
  const active = run;
  busy(true);
  $('compare').classList.add('computing');
  try {
    const { results } = await api('run/' + active.id + '/compare');
    showComparison(active, results, showDialog, async (strategy) => {
      close();
      busy(true);
      try {
        setRun(await api('run/' + active.id + '/strategy/' + strategy, {}));
        revealResults();
        toast(strategies[strategy] + ' loaded');
      } catch (e) {
        toast(e.message);
      } finally {
        busy(false);
      }
    });
  } catch (e) {
    toast(e.message);
  } finally {
    $('compare').classList.remove('computing');
    busy(false);
  }
};
function revealResults() {
  if (innerWidth <= 830)
    document.querySelector('.results').scrollIntoView({ behavior: 'smooth', block: 'start' });
}
async function restore(key) {
  if (loading) return;
  busy(true);
  try {
    setRun(await api('run/' + key));
    revealResults();
  } catch (e) {
    error(e.message);
    if (!run) $('empty').textContent = 'Run unavailable. Start a new backtest to view results.';
  } finally {
    busy(false);
  }
}
async function submit(first = false) {
  if (loading) return;
  error();
  busy(true);
  try {
    const cfg = readConfig();
    if (cfg.market === 'NIFTY' && cfg.source === 'kite' && !init.options.kite?.length)
      throw Error('Connect Kite on your local machine to load NFO contracts. See Broker setup in Help.');
    setRun(await api('backtest', cfg));
    if (!first) revealResults();
  } catch (e) {
    error(e.message);
    if (!run) {
      $('empty').hidden = false;
      $('empty').innerHTML =
        icon('circle-alert') +
        '<h2>Unable to load data</h2>Check the data source and settings, then try again.';
    }
  } finally {
    busy(false);
  }
}
$('setup').onsubmit = (e) => {
  e.preventDefault();
  submit();
};
$('setup').addEventListener(
  'invalid',
  (e) => {
    if (e.target.closest('#risk')) $('risk').open = true;
  },
  true,
);
async function boot() {
  init = await api('init');
  if (init.ready.kite) {
    try {
      init.options.kite = await api('nifty/contracts');
    } catch (e) {
      toast(e.message);
    }
  }
  $('navtest').classList.add('active');
  $('workspace').hidden = false;
  $('load').hidden = true;
  config = { ...init.defaults };
  updateForm();
  document.title = 'Strata · ' + $('pageTitle').textContent;
  busy(false);
  $('empty').hidden = false;
  $('empty').innerHTML = icon('chart-spline') + '<h2>Loading market history…</h2>';
  const requested = new URLSearchParams(location.search).get('run');
  if (requested && /^[a-f0-9]{32}$/.test(requested)) await restore(requested);
  else if (init.runs.length) await restore(init.runs[0].id);
  else await submit(true);
}
boot().catch((e) => {
  $('load').hidden = false;
  $('load').textContent = e.message;
  console.error(e);
});

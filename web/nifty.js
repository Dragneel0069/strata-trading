import { $, when, num, icon } from './chart.js';

export const niftyGuide = `<h3>Intraday NIFTY options</h3>
<p>All quantitative strategies use NIFTY 50 observations. The simulator buys a call (CE) on a bullish signal or a put (PE) on a bearish signal. A reversal closes the current leg before buying the opposite side. Only one leg is held at a time. The index has no trade volume or order book.</p>
<h3>Contract and fills</h3><p>ATM uses the nearest 50-point strike at the signal close and holds that strike until exit. Fixed mode buys the chosen strike. The next observation supplies the premium, using the ask for buys and bid for sells when available. Trade returns use the premium paid plus fees. The comparison line tracks the index return on initial capital.</p>
<h3>Session and risk</h3><p>Bar times are starts in IST. Indicators restart at 09:15. A stop or target watches the option premium, then exits on the next observation. Re-entry in the same direction waits for an opposite signal. The scheduled exit uses the first observation at or after your cutoff. Align it with your timeframe. A truncated replay closes at the last available price.</p>
<h3>Charges</h3><p>The Zerodha estimate uses ₹20 per fill plus estimated exchange, SEBI, GST, stamp and sell-side STT charges on premiums. This single schedule may differ from historical charges. Change it under Costs &amp; risk limits. The simulator assumes the full quantity can fill.</p>
<h3>Data sources</h3><p>The Cloud example combines sampled NSE option charts with Yahoo Finance NIFTY 50 minute candles for one session. These are indicative observations and may miss trades between samples. The downloadable example is synthetic. For Kite, choose a listed expiry and a fixed strike. Older expired options require paired data from your own files.</p>`;

export const csvGuide = `<h3>NIFTY paired premiums</h3><p>Use one expiry per file. Include timestamp, index_close, expiry, strike, lot_size, ce_open, ce_close, pe_open and pe_close. For snapshots replace the four premium columns with ce_bid, ce_ask, pe_bid and pe_ask. For opening range, channel and Supertrend calculations, include index_high and index_low together. Without them, the app uses the observed index closes. Include index_open along with index_high and index_low to display candlesticks. Use ISO dates and bar start times in IST. Zoned timestamps are converted to IST.</p><p>Repeat each timestamp for every strike in a chain, with identical index closes. Import one strike for fixed mode. Select the original interval, as files are not resampled.</p><p><a class="link" href="/api/nifty/example" download>Download synthetic 5-minute example</a></p>`;

export function selectSource(c, init) {
  const opts = init.options;
  if (c.source === 'nse_chart' || c.source === 'sample') {
    const a = opts[c.source];
    c.expiry = a[0].expiry;
    c.start = c.end = c.source === 'nse_chart' ? opts.session : opts.demo;
    c.selection = 'atm';
    c.interval = '5m';
  } else if (c.source === 'kite') {
    c.selection = 'fixed';
    c.start = c.end = opts.today;
    c.interval = '5m';
    c.expiry = opts.kite?.[0]?.expiry || opts.today;
    const rows = opts.kite?.filter((v) => v.expiry === c.expiry);
    if (rows?.length) c.strike = rows[Math.floor(rows.length / 2)].strike;
  } else if (c.source === 'csv' && init.csv?.nifty) {
    const csv = init.csv;
    c.start = csv.start;
    c.end = csv.end;
    c.expiry = csv.pairs[0].expiry;
    c.strike = csv.pairs[0].strike;
    c.selection = csv.pairs.length > 1 ? 'atm' : 'fixed';
    c.interval = csv.quotes ? 'tick' : c.interval === 'tick' ? '5m' : c.interval;
  }
}
export function renderOptions(c, init, refresh) {
  const on = c.market === 'NIFTY';
  $('setup').classList.toggle('nifty', on);
  for (const id of ['niftyFields', 'sideField', 'costs']) $(id).hidden = !on;
  for (const el of document.querySelectorAll(
    '#niftyFields input,#niftyFields select,#sideField select,#costs select',
  ))
    el.disabled = !on;
  $('assetField').hidden = on;
  $('strategy').parentElement.previousElementSibling.firstChild.textContent = on
    ? 'NIFTY 50 signal '
    : 'Strategy ';
  if (!on) return;
  const file = init.csv?.nifty ? init.csv : null;
  const list = c.source === 'csv' ? file?.pairs || [] : init.options[c.source] || [];
  const expiries = [...new Set(list.map((x) => x.expiry))];
  if (list.length && !expiries.includes(c.expiry)) c.expiry = expiries[0];
  const choices = list.filter((x) => x.expiry === c.expiry);
  const atm = c.source !== 'kite' && choices.length > 1;
  if (!atm) c.selection = 'fixed';
  const pair = choices.find((x) => x.strike === c.strike) || choices[0];
  if (pair) {
    c.lot_size = pair.lot_size;
    c.tick_size = pair.tick_size;
    if (c.selection === 'fixed') c.strike = pair.strike;
  }
  const option = (key, txt) => `<option value="${key}">${txt}</option>`;
  $('expiry').innerHTML = expiries.length
    ? expiries.map((d) => option(d, when(d))).join('')
    : option('', 'Unavailable');
  $('expiry').value = c.expiry;
  $('strike').innerHTML =
    (atm ? option('atm', 'ATM at entry') : '') +
    (choices.length
      ? choices.map((x) => option(x.strike, num(x.strike, 0))).join('')
      : option('', 'Unavailable'));
  $('strike').value = c.selection === 'atm' ? 'atm' : String(c.strike);
  $('expiry').disabled = $('strike').disabled = !choices.length;
  $('lots').value = c.lots;
  $('lotLabel').textContent = 'Lots × ' + (pair ? c.lot_size : '—');
  $('square_off').value = c.square_off;
  $('direction').value = c.direction;
  $('costModel').value = c.cost_model;
  $('expiry').onchange = () => {
    c.expiry = $('expiry').value;
    refresh();
  };
  $('strike').onchange = () => {
    const v = $('strike').value;
    c.selection = v === 'atm' ? 'atm' : 'fixed';
    if (v !== 'atm') c.strike = Number(v);
    refresh();
  };
  $('costModel').onchange = () => {
    c.cost_model = $('costModel').value;
    refresh();
  };
  $('contractNote').hidden = false;
  const description =
    c.source === 'kite' && !choices.length
      ? 'Load the current NFO contracts with local Kite credentials.'
      : !choices.length
        ? 'Import paired call and put prices.'
        : c.source === 'sample'
          ? 'Synthetic premiums · practice only'
          : c.source === 'nse_chart'
            ? 'Sampled prices · ' + when(c.start) + ' IST'
            : c.source === 'csv'
              ? num(file.count, 0) + ' observations · IST'
              : 'NFO · ' + pair.ce + ' / ' + pair.pe;
  $('contractNote').textContent = description + ' ';
  $('contractNote').insertAdjacentHTML(
    'beforeend',
    '<button class="link" type="button" data-open="nifty">Details</button>',
  );
  $('dates').hidden = ['nse_chart', 'sample'].includes(c.source);
  $('start').disabled = $('end').disabled = $('dates').hidden;
  $('custom').disabled = true;
  $('sourceNote').hidden = true;
  $('strategyNote').hidden = true;
}
export function describe(data) {
  const box = $('instrumentSummary'),
    c = data.config;
  const on = c.market === 'NIFTY';
  box.hidden = !on;
  document.querySelector('[data-chart=price]').textContent = on ? 'Index' : 'Price';
  if (!on) return;
  const qty = c.lot_size * c.lots;
  const choice = c.direction === 'both' ? 'Long CE / PE' : c.direction === 'CE' ? 'Long CE' : 'Long PE';
  box.innerHTML = `<div>${icon('chart-candlestick')}<strong>NIFTY 50</strong><span>${choice}</span><span>·</span>${c.selection === 'atm' ? 'ATM at entry' : num(c.strike, 0)}<span>·</span>${when(c.expiry)} expiry</div><div>${c.lots} lot${c.lots === 1 ? '' : 's'} · ${qty} units <span>·</span> Exit ${c.square_off} IST <button aria-label="NIFTY assumptions" data-open="nifty">${icon('info')}</button></div>`;
}

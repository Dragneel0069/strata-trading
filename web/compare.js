import { $, cls, money, num, pct, when, intervals, icon } from './chart.js';
import { parameters, strategies } from './rules.js';
import { download } from './report.js';

function sparkline(r, min, max) {
  const coords = r.points
    .map(
      (p, i) =>
        `${((i * 91) / (r.points.length - 1)).toFixed(1)},${(26 - (24 * (p - min)) / (max - min || 1)).toFixed(1)}`,
    )
    .join(' ');
  return `<svg class="spark ${cls(r.stats.pnl)}" viewBox="0 0 92 28" aria-hidden="true"><polyline points="${coords}" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-width="1.6"/></svg>`;
}
function saveComparison(results, c) {
  const fields = [
    'Strategy',
    'Parameters',
    'Net P&L',
    'Return (%)',
    'Drawdown (%)',
    'Closed trades',
    'Win rate (%)',
    'Fees',
    'Skipped orders',
    'Drawdown halt',
    'Issue',
  ];
  const lines = results.map((r) => [
    strategies[r.strategy],
    parameters(c, r.strategy),
    r.stats?.pnl,
    r.stats?.pct,
    r.stats?.drawdown,
    r.trades,
    r.stats?.win_rate,
    r.stats?.fees,
    r.skipped,
    r.halted,
    r.error,
  ]);
  const csv = [fields, ...lines]
    .map((row) => row.map((v) => '"' + String(v ?? '').replaceAll('"', '""') + '"').join(','))
    .join('\r\n');
  download('Strata-' + c.symbol + '-comparison.csv', csv);
}
export function showComparison(run, results, showDialog, loadStrategy) {
  const { config: c, curve } = run;
  const start = when(curve[0][0].slice(0, 10)),
    end = when(curve.at(-1)[0].slice(0, 10));
  const points = results.flatMap((r) => r.points || []);
  const lo = Math.min(c.capital, ...points),
    hi = Math.max(c.capital, ...points);
  const content = `<div class="row cmp-head"><div><h3>${c.symbol === 'NIFTY' ? 'NIFTY 50' : c.symbol} · ${intervals[c.interval]} · ${start}${start === end ? '' : ' – ' + end}</h3><p>${run.name} · ${num(curve.length, 0)} observations · ${money(c, c.capital, false, 0)} initial capital</p></div><button id="cmpSave" class="secondary small">${icon('download')} Export CSV</button></div>
  <div class="scroll"><table class="cmp-table">
    <thead><tr><th>Strategy</th><th class="cmpChart">Equity</th><th class="cmpPnL">Net P&amp;L</th><th>Return</th><th>Max drawdown</th><th class="cmpCount">Trades</th><th class="cmpWin">Win rate</th><th></th></tr></thead>
    <tbody>${results
      .map((r) => {
        const active = c.strategy === r.strategy;
        const title = `<td><b>${strategies[r.strategy]}</b><small>${parameters(c, r.strategy)}</small>${r.trades === 0 ? '<small class="cmpNoTrades">No trades</small>' : ''}</td>`;
        if (r.error)
          return `<tr>${title}<td class="left muted" colspan="7">${r.error.replaceAll('<', '&lt;')}</td></tr>`;
        const stats = r.stats;
        return `<tr class="${active ? 'cmp-selected' : ''}">${title}
        <td class="cmpChart">${sparkline(r, lo, hi)}</td>
        <td class="cmpPnL ${cls(stats.pnl)}">${money(c, stats.pnl, true)}</td><td class="${cls(stats.pct)}">${pct(stats.pct)}</td>
        <td>${pct(stats.drawdown, false)}</td><td class="cmpCount">${r.trades}${r.skipped ? '<small>' + r.skipped + ' skipped</small>' : ''}${r.halted ? '<small>Risk halt</small>' : ''}</td><td class="cmpWin">${pct(stats.win_rate, false)}</td>
        <td>${active ? '<span class="chip">Current</span>' : `<button class="link" data-apply="${r.strategy}" aria-label="View ${strategies[r.strategy]}">View ${icon('chevron-right')}</button>`}</td></tr>`;
      })
      .join('')}</tbody>
  </table></div>
  <p class="cmp-note">All rules use this run’s saved observations, trading costs and risk settings. Each starts trading after its own warm-up. ${run.sampled_range || c.interval === 'tick' ? 'Range calculations use sampled prices. ' : ''}${start === end ? 'This covers a single session. ' : ''}Test other dates before drawing conclusions.</p>`;
  showDialog('Compare strategies', content);
  $('dialog').classList.add('comparison');
  $('cmpSave').onclick = () => saveComparison(results, c);
  for (const button of document.querySelectorAll('[data-apply]'))
    button.onclick = () => loadStrategy(button.dataset.apply);
}

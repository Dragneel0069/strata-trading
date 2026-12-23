import { chartTools } from './chart-tools.js';
// Pointwise percentile fan. Every path starts at the same normalized capital.
const $ = (id) => document.getElementById(id);
const keys = ['paths', 'horizon', 'block', 'threshold', 'seed'];
export function riskDialog({ sid, csv, metric, num, pct }) {
  let sample,
    result,
    version = 0;
  const dialog = $('riskDialog'),
    form = $('riskForm'),
    tip = $('fanTip'),
    svg = $('fan');
  function status(text = '') {
    $('riskStatus').hidden = !text;
    $('riskStatus').textContent = text;
  }
  function plot() {
    const width = svg.clientWidth,
      height = svg.clientHeight;
    if (!result || !dialog.open || width < 130 || !height) return;
    const bands = [{ session: 0, p05: 100, p50: 100, p95: 100 }, ...result.bands];
    const view = chartTools(svg, plot);
    const [start, end] = view.range(bands.length, result);
    const visible = bands.slice(start, end);
    const min = Math.min(...visible.map((b) => b.p05)),
      max = Math.max(...visible.map((b) => b.p95));
    const step = Math.max((max - min) / 4, 0.01);
    const left = width > 520 ? 58 : 43,
      right = width - 12,
      top = 16,
      base = height - 32;
    const x = (i) => left + ((right - left) * (i - start)) / (visible.length - 1);
    const y = (v) => base - ((base - top) * (v - min)) / (4 * step);
    view.coordinates({
      width, height, left, right, top, bottom: base, x, y,
      value: (py) => min + (base - py) / (base - top) * 4 * step,
    });
    const line = (field, rows = visible) =>
      rows.map((b) => x(b.session).toFixed(2) + ',' + y(b[field]).toFixed(2)).join(' ');
    let html = '';
    for (let i = 0; i <= 4; i++) {
      const val = min + step * i;
      html += `<path d="M${left} ${y(val)}H${right}" stroke="#e5ebed"/><text x="${left - 7}" y="${y(val) + 4}" text-anchor="end">${num(val, step >= 2 ? 0 : 2)}</text>`;
    }
    const ticks = Math.min(width < 480 ? 3 : 6, visible.length - 1);
    for (let i = 0; i <= ticks; i++) {
      const d = start + Math.round(((visible.length - 1) * i) / ticks);
      html += `<text x="${x(d)}" y="${height - 6}" text-anchor="${i === ticks ? 'end' : i ? 'middle' : 'start'}">${d === 0 ? 'Start' : d}</text>`;
    }
    html += `<polygon points="${line('p95')} ${line('p05', [...visible].reverse())}" fill="#d6f2e8"/>
  ${y(100) >= top && y(100) <= base ? `<path d="M${left} ${y(100)}H${right}" stroke="#768492" stroke-dasharray="4 4"/>` : ''}
  <polyline points="${line('p50')}" fill="none" stroke="#008568" stroke-width="2.5"/>
  <g id="riskCursor"></g>`;
    svg.innerHTML = html;
    tip.hidden = true;
    svg.onpointermove = (e) => {
      const i = start + Math.max(
        0,
        Math.min(
          visible.length - 1,
          Math.round(
            ((e.clientX - svg.getBoundingClientRect().left - left) / (right - left)) *
              (visible.length - 1),
          ),
        ),
      );
      const b = bands[i];
      $('riskCursor').innerHTML =
        `<path stroke="#688279" d="M${x(i)} ${top}V${base}"/>` +
        ['p05', 'p50', 'p95']
          .map((k) => `<circle fill="#008568" stroke="white" cx="${x(i)}" cy="${y(b[k])}" r="3.5"/>`)
          .join('');
      tip.innerHTML = `<b>Session ${i}</b><br>95th · ${num(b.p95)}<br>Median · ${num(b.p50)}<br>5th · ${num(b.p05)}`;
      tip.hidden = false;
      tip.style.left =
        Math.max(
          0,
          Math.min(width - tip.offsetWidth, x(i) > width / 2 ? x(i) - tip.offsetWidth - 10 : x(i) + 10),
        ) + 'px';
    };
    svg.onpointerleave = () => {
      $('riskCursor').replaceChildren();
      tip.hidden = true;
    };
  }
  new ResizeObserver(plot).observe(svg);
  function display() {
    const r = result;
    $('riskMetrics').innerHTML =
      metric('Loss frequency', pct(r.loss_pct), 'Finished below 100') +
      metric('Drawdown ≥ ' + num(r.settings.threshold, 2) + '%', pct(r.breach_pct), 'At any close') +
      metric('Median return', pct(r.returns.p50), r.settings.horizon + ' sessions', r.returns.p50) +
      metric('95th pct. drawdown', pct(r.drawdowns.p95), pct(r.depleted_pct) + ' depleted');
    $('rangeNote').textContent =
      'Final return · 5th ' + pct(r.returns.p05) + ' / 95th ' + pct(r.returns.p95);
    $('simulation').hidden = false;
    plot();
  }
  function invalidate() {
    version++;
    result = null;
    $('simulation').hidden = true;
    status('Settings changed. Select Simulate to recalculate.');
  }
  async function simulate() {
    if (!form.reportValidity()) return;
    invalidate();
    const id = version;
    status('Resampling daily outcomes…');
    form.inert = true;
    $('runRisk').disabled = true;
    try {
      const settings = Object.fromEntries(keys.map((k) => [k, +$(k).value]));
      const reply = await fetch('/api/research/simulate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Workspace': sid },
        body: JSON.stringify({ ...settings, changes: sample.changes }),
      });
      const data = await reply.json();
      if (id !== version) return;
      if (!reply.ok) throw Error(data.error || 'Unable to simulate this sample.');
      result = data;
      status();
      display();
    } catch (e) {
      if (version === id) status(e.message);
    } finally {
      if (version === id) {
        form.inert = false;
        $('runRisk').disabled = false;
      }
    }
  }
  function download(key) {
    if (!result) return;
    csv(
      'risk-' + key,
      result[key].map((row) => ({
        source: sample.name,
        observations: result.sample,
        ...result.settings,
        ...row,
      })),
    );
  }
  $('exportPaths').onclick = () => download('paths');
  $('exportBands').onclick = () => download('bands');
  $('riskReset').onclick = () => {
    form.reset();
    simulate();
  };
  form.onsubmit = (e) => {
    e.preventDefault();
    simulate();
  };
  form.oninput = invalidate;
  $('riskDone').onclick = () => dialog.close();
  dialog.onclose = () => {
    version++;
    form.inert = false;
    $('runRisk').disabled = false;
  };
  return (source) => {
    sample = source;
    dialog.showModal();
    dialog.scrollTop = 0;
    $('riskSource').textContent =
      source.name +
      ' · ' +
      source.changes.length +
      ' daily outcomes · ' +
      source.excluded +
      ' missing-price dates excluded' +
      (source.halt ? ' · Sample ends at the halt on ' + source.halt : '');
    const weak = source.changes.length < 30 || source.excluded > 0;
    $('riskSource').classList.toggle('thin', weak);
    $('riskNote').textContent =
      (weak ? 'Small or incomplete sample. Results may be biased. ' : '') +
      'Each path samples consecutive blocks with replacement, wrapping at the end. Fixed daily gains and losses start from 100. The threshold measures drawdown frequency. Only depletion stops a path. These frequencies describe the resampled data. Future results can differ.';
    if (sample.changes.length < 10) {
      invalidate();
      form.inert = true;
      status('At least 10 included sessions are required. Widen the backtest dates.');
    } else simulate();
  };
}

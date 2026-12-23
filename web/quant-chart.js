import { chartTools } from './chart-tools.js';
export const palette = ['#008568', '#5369d9', '#ca7e20', '#ab4ca8'];

export function drawChart(svg, tooltip, run, selected, mode, fmt) {
  const width = svg.clientWidth,
    height = svg.clientHeight;
  if (width < 100 || height < 100) return;
  const { capital, days, results } = run;
  if (!days.length) return;
  const view = chartTools(svg, () => drawChart(svg, tooltip, run, selected, mode, fmt));
  const [start, end] = view.range(days.length + 1, run, mode);
  const span = end - start - 1;
  const { day, cash, label, color } = fmt;
  const equity = mode === 'equity';
  const values = results.map((r) => {
    let peak = capital;
    return [capital, ...r.curve].map((v) => {
      peak = Math.max(peak, v);
      return equity ? v : (v / peak - 1) * 100;
    });
  });
  const all = values.flatMap((series) => series.slice(start, end));
  let low = Math.min(...all),
    high = Math.max(...all);
  if (low === high) {
    low -= equity ? capital * 0.01 : 1;
    if (equity) high += capital * 0.01;
  }
  const raw = (high - low) / 4.5;
  const scale = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = scale * [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((v) => v * scale >= raw);
  const bottom = Math.floor(low / step) * step,
    top = Math.ceil(high / step) * step;
  const left = width > 510 ? 73 : 59,
    right = width - 12;
  const x = (i) => left + ((i - start) * (right - left)) / (span || 1);
  const y = (v) => 10 + ((top - v) / (top - bottom)) * (height - 44);
  view.coordinates({
    width, height, left, right, top: 10, bottom: height - 34,
    x, y, value: (py) => top - (py - 10) / (height - 44) * (top - bottom),
  });
  function tick(v) {
    if (!equity) return parseFloat(v.toFixed(Math.max(0, 1 - Math.floor(Math.log10(step))))) + '%';
    if (Math.abs(v) >= 1000 && step >= 100) return cash(v / 1000, step >= 1000 ? 0 : 2) + 'k';
    return cash(v, step >= 2 ? 0 : 2);
  }
  let html = `<defs><linearGradient id="wash" x1="0" y1="0" x2="0" y2="1"><stop stop-color="${color(selected)}" stop-opacity=".17"/><stop offset="1" stop-color="${color(selected)}" stop-opacity=".01"/></linearGradient></defs>`;
  for (let i = 0; i <= Math.round((top - bottom) / step); i++) {
    const v = bottom + i * step,
      h = y(v);
    html += `<path stroke="#e7ebee" d="M${left} ${h}H${right}"/><text text-anchor="end" x="${left - 10}" y="${h + 4}">${tick(v)}</text>`;
  }
  const ticks = Math.min(span + 1, width < 480 ? 3 : width < 660 ? 5 : 7);
  for (let i = 0; i < ticks; i++) {
    const j = start + Math.round(span * i / Math.max(1, ticks - 1));
    html += `<text x="${x(j)}" text-anchor="${i === ticks - 1 ? 'end' : i ? 'middle' : 'start'}" y="${height - 7}">${j ? day(days[j - 1], false) : 'Start'}</text>`;
  }
  const base = y(equity ? capital : 0);
  if (base >= 10 && base <= height - 34) html += `<path stroke="#92a1af" stroke-dasharray="4 4" d="M${left} ${base}H${right}"/>`;
  const order = results
    .map((_, i) => i)
    .filter((i) => i !== selected)
    .concat(selected);
  for (const i of order) {
    const d = values[i].slice(start, end)
      .map((v, j) => (j ? 'L' : 'M') + x(j + start).toFixed(2) + ' ' + y(v).toFixed(2))
      .join(' ');
    const active = i === selected;
    if (active)
      html += `<path d="${d} L${right} ${equity ? height - 34 : 10} H${left} Z" fill="url(#wash)"/>`;
    html += `<path d="${d}" fill="none" stroke="${color(i)}" stroke-width="${active ? 2.25 : 1.55}" stroke-opacity="${active ? 1 : 0.56}" stroke-linejoin="round"/>`;
    if (active)
      html += `<circle cx="${right}" cy="${y(values[i][end - 1])}" r="4" fill="${color(i)}" stroke="#fff" stroke-width="1.6"/>`;
  }
  svg.setAttribute(
    'aria-label',
    equity ? 'End-of-session account balance' : 'Percentage below peak end-of-session balance',
  );
  svg.innerHTML = html + '<g id="cursor"></g>';
  const cursor = svg.querySelector('g#cursor');
  tooltip.hidden = true;
  svg.onpointermove = (e) => {
    const { left: offset } = svg.getBoundingClientRect();
    const j = start + Math.max(
      0,
      Math.min(span, Math.round(((e.clientX - offset - left) / (right - left)) * span)),
    );
    cursor.innerHTML =
      `<path d="M${x(j)} 6 V${height - 34}" stroke="#8192a2" stroke-dasharray="3 3"/>` +
      values
        .map((s, i) => `<circle cx="${x(j)}" cy="${y(s[j])}" r="3.5" fill="${color(i)}" stroke="#fff"/>`)
        .join('');
    tooltip.innerHTML =
      `<b>${j ? day(days[j - 1]) : 'Starting balance'}</b>` +
      results
        .map(
          (r, i) =>
            `<div><i class="swatch" style="--shade:${color(i)}"></i>${label(r.key)}<b>${equity ? cash(values[i][j]) : values[i][j].toFixed(2) + '%'}</b></div>`,
        )
        .join('');
    tooltip.hidden = false;
    tooltip.style.left =
      Math.max(
        0,
        Math.min(
          width - tooltip.offsetWidth,
          x(j) > width / 2 ? x(j) - tooltip.offsetWidth - 12 : x(j) + 12,
        ),
      ) + 'px';
  };
  svg.onpointerleave = () => {
    cursor.replaceChildren();
    tooltip.hidden = true;
  };
}

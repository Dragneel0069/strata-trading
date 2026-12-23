import { chartTools } from './chart-tools.js';
// Keep the full time axis in place, deriving both price and volume scales only from revealed bars.
export function plot(svg, tip, day, times, limit, channel, fmt, interval = 5) {
  const w = svg.clientWidth,
    h = svg.clientHeight;
  if (w < 100) return;
  const { trade: t } = day,
    bars = day.bars.slice(0, limit + 1);
  const groupSize = interval / 5;
  const groups = [];
  for (let i = 0; i < bars.length; i += groupSize) {
    const included = bars.slice(i, i + groupSize);
    // Replay includes the observed prefix of the current chart candle.
    const end = i + included.length - 1;
    groups.push({
      o: included[0].o, h: Math.max(...included.map((b) => b.h)),
      l: Math.min(...included.map((b) => b.l)), c: included.at(-1).c,
      buy: included.reduce((sum, b) => sum + b.buy, 0),
      sell: included.reduce((sum, b) => sum + b.sell, 0),
      count: included.reduce((sum, b) => sum + b.count, 0),
      end, forming: included.length < groupSize && limit < day.bars.length - 1,
    });
  }
  const view = chartTools(svg, () => plot(svg, tip, day, times, limit, channel, fmt, interval));
  const [start, end] = view.range(groups.length, day, interval, { retainDrawings: true });
  const inView = (i) => Math.floor(i / groupSize) >= start && Math.floor(i / groupSize) < end;
  svg.setAttribute('aria-label', `${interval}-minute gold mark candles with entry, exit and taker volume`);
  const left = 6,
    right = w - (w < 500 ? 59 : 72),
    dx = (right - left) / (end - start);
  const groupX = (i) => left + dx * (i - start + 0.5);
  const x = (i) => left + dx * ((i + 0.5) / groupSize - start);
  const base = h - 26,
    volHeight = Math.round(h * 0.17),
    bottom = base - volHeight - 18;
  const range = groups.slice(start, end).flatMap((b) => [b.h, b.l]);
  const entered = t.entry != null && limit >= t.entry && t.price_in != null;
  if (entered && inView(t.entry)) range.push(t.price_in);
  if (limit === 72 && inView(72) && t.price_out != null) range.push(t.price_out);
  const lo = Math.min(...range),
    hi = Math.max(...range);
  const raw = Math.max(0.05, (hi - lo) / 4);
  const unit = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = unit * [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((v) => v * unit >= raw);
  const min = Math.floor(lo / step) * step,
    max = Math.ceil(hi / step) * step + (lo === hi ? step : 0);
  const y = (v) => 29 + ((max - v) * (bottom - 55)) / (max - min);
  view.coordinates({
    width: w, height: h, left, right, top: 29, bottom: bottom - 26,
    x: groupX, y, value: (py) => max - (py - 29) / (bottom - 55) * (max - min),
    keys: groups.map((_, i) => i * groupSize),
  });
  const up = '#00866b',
    down = '#d94a59',
    grid = '#e9edf1',
    blue = '#647ec9';
  const line = (a, b, c, d, color, attr = '') =>
    `<path d="M${a} ${b}L${c} ${d}" stroke="${color}" ${attr}/>`;
  const rect = (a, b, c, d, color, r = 0) =>
    `<rect x="${a}" y="${b}" width="${c}" height="${d}" rx="${r}" fill="${color}"/>`;
  const text = (a, b, s, attr = '') => `<text x="${a}" y="${b}" ${attr}>${s}</text>`;
  const label = (a, b, s, color, width = 52) => {
    const start = Math.max(0, Math.min(right - width, a - width / 2));
    return (
      rect(start, b, width, 18, color, 4) +
      text(
        start + width / 2,
        b + 12,
        s,
        'text-anchor="middle" fill="white" font-size="11" font-weight="600"',
      )
    );
  };
  let html = '';
  for (let j = 0; j <= Math.round((max - min) / step); j++) {
    const p = min + step * j;
    html += line(left, y(p), right, y(p), grid) + text(right + 6, y(p) + 4, p.toFixed(2));
  }
  const tickStep = Math.max(1, Math.ceil((end - start) / (w < 500 ? 3 : 7)));
  for (let i = start; i < end; i += tickStep) {
    const raw = i * groupSize;
    html +=
      line(groupX(i), 14, groupX(i), base, grid) +
      text(groupX(i), base + 18, times[raw], 'text-anchor="middle"');
  }
  html += line(left, bottom, right, bottom, grid) + line(left, base, right, base, grid);
  if (channel && limit >= 10) {
    for (const high of [true, false]) {
      let path = '';
      for (let i = Math.max(10, start * groupSize); i <= limit && inView(i); i++) {
        const past = bars.slice(i - 10, i);
        const value = high ? Math.max(...past.map((b) => b.h)) : Math.min(...past.map((b) => b.l));
        path += (path ? 'L' : 'M') + x(i) + ' ' + y(value) + ' ';
      }
      html += `<path d="${path}" stroke="${blue}" stroke-width="1.2" opacity=".8" fill="none"/>`;
    }
  }
  const volume = Math.max(0.001, ...groups.slice(start, end).map((b) => b.buy + b.sell));
  const width = Math.max(1, dx * 0.67);
  for (let i = start; i < end; i++) {
    const b = groups[i],
      color = b.c >= b.o ? up : down;
    html += line(groupX(i), y(b.h), groupX(i), y(b.l), color);
    html += rect(
      groupX(i) - width / 2,
      Math.min(y(b.c), y(b.o)),
      width,
      Math.max(1, Math.abs(y(b.c) - y(b.o))),
      color,
    );
    let top = base;
    for (const [size, shade] of [
      [b.buy, up],
      [b.sell, down],
    ]) {
      const height = (size * volHeight) / volume;
      top -= height;
      html += rect(groupX(i) - width / 2, top, width, height, shade + 'bb');
    }
  }
  html += text(right + 6, bottom + 19, 'Vol · oz') + text(right + 6, base - 1, volume.toFixed(2));
  const last = groups[end - 1],
    mark = y(last.c),
    tone = last.c >= last.o ? up : down;
  html +=
    line(groupX(end - 1), mark, right, mark, tone, 'stroke-dasharray="3 3"') +
    rect(right, mark - 9, w - right, 18, tone, 3) +
    text(right + 4, mark + 4, last.c.toFixed(2), 'fill="white" font-weight="550"');
  if (t.signal != null && limit >= t.signal) {
    const a = t.signal,
      s = t.sign === 1;
    const sy = y(s ? bars[a].h : bars[a].l);
    if (inView(a)) html +=
      line(x(a), sy, x(a), sy + (s ? -11 : 11), blue) + label(x(a), sy + (s ? -28 : 10), 'Signal', blue);
    if (entered && inView(t.entry)) {
      const start = y(t.price_in);
      const longColor = s ? up : down;
      html += line(x(t.entry), start, Math.min(right, x(limit)), start, longColor, 'stroke-dasharray="4 4"');
      const tagY = s ? Math.max(start, y(bars[t.entry].l)) + 8 : Math.min(start, y(bars[t.entry].h)) - 26;
      html +=
        line(x(t.entry), start, x(t.entry), tagY + (s ? 0 : 18), longColor) +
        label(x(t.entry), tagY, s ? 'Long' : 'Short', longColor, 48);
      html += `<circle cx="${x(t.entry)}" cy="${start}" r="3.5" fill="${longColor}" stroke="white"/>`;
    }
    if (limit === 72 && inView(72) && t.price_out != null) {
      const py = y(t.price_out);
      const above = t.entry > 62 ? s : py > bottom / 2;
      html +=
        line(x(72), py, x(72), py + (above ? -9 : 9), '#27384b') +
        label(x(72), py + (above ? -27 : 9), 'Exit', '#27384b', 38) +
        `<circle cx="${x(72)}" cy="${py}" r="3.5" fill="#27384b" stroke="white"/>`;
    }
  }
  if (limit < 72 && inView(limit))
    html += line(x(limit) + dx / 2, 10, x(limit) + dx / 2, base, '#8c9cae', 'stroke-dasharray="4 3"');
  svg.innerHTML = html + '<g id="crosshair"></g>';
  const cursor = svg.querySelector('g');
  tip.hidden = true;
  svg.onpointermove = (e) => {
    const box = svg.getBoundingClientRect();
    const i = start + Math.floor((e.clientX - box.left - left) / dx),
      b = i >= start && i < end ? groups[i] : null;
    if (!b) {
      tip.hidden = true;
      cursor.replaceChildren();
      return;
    }
    cursor.innerHTML =
      line(groupX(i), 6, groupX(i), base, '#74869a', 'stroke-dasharray="3 3"') +
      line(left, y(b.c), right, y(b.c), '#74869a', 'stroke-dasharray="3 3"');
    const label = (v) => (v === 1 ? 'Bullish' : v === -1 ? 'Bearish' : 'Neutral');
    const ounces = (value) => value.toLocaleString('en-US', { maximumFractionDigits: 6 }) + ' oz';
    tip.innerHTML =
      `<b>${times[i * groupSize]} IST · ${b.count} trades${b.forming ? ' · Forming' : ''}</b>` +
      [
        ['Open', fmt(b.o)],
        ['High', fmt(b.h)],
        ['Low', fmt(b.l)],
        ['Close', fmt(b.c)],
        ['Taker buys', ounces(b.buy)],
        ['Taker sells', ounces(b.sell)],
        [interval === 5 ? 'Votes' : 'Last 5-min votes', day.votes[b.end].map(label).join(' / ')],
      ]
        .map(([k, v]) => `<div>${k}<b>${v}</b></div>`)
        .join('');
    tip.hidden = false;
    tip.style.left =
      Math.max(0, Math.min(w - tip.offsetWidth, groupX(i) > w / 2 ? groupX(i) - tip.offsetWidth - 8 : groupX(i) + 8)) +
      'px';
  };
  svg.onpointerleave = () => {
    tip.hidden = true;
    cursor.replaceChildren();
  };
}

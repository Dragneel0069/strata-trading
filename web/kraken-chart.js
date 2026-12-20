// Keep the full time axis in place, deriving both price and volume scales only from revealed bars.
export function plot(svg, tip, day, times, limit, channel, fmt) {
  const w = svg.clientWidth,
    h = svg.clientHeight;
  if (w < 100) return;
  const { trade: t } = day,
    bars = day.bars.slice(0, limit + 1);
  const left = 6,
    right = w - (w < 500 ? 59 : 72),
    dx = (right - left) / 73;
  const x = (i) => left + dx * (i + 0.5);
  const base = h - 26,
    volHeight = Math.round(h * 0.17),
    bottom = base - volHeight - 18;
  const range = bars.flatMap((b) => [b.h, b.l]);
  const entered = t.entry != null && limit >= t.entry && t.price_in != null;
  if (entered) range.push(t.price_in);
  if (limit === 72 && t.price_out != null) range.push(t.price_out);
  const lo = Math.min(...range),
    hi = Math.max(...range);
  const raw = Math.max(0.05, (hi - lo) / 4);
  const unit = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = unit * [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((v) => v * unit >= raw);
  const min = Math.floor(lo / step) * step,
    max = Math.ceil(hi / step) * step + (lo === hi ? step : 0);
  const y = (v) => 29 + ((max - v) * (bottom - 55)) / (max - min);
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
  for (let i = 0; i <= 72; i += w < 500 ? 24 : 12) {
    html +=
      line(x(i), 14, x(i), base, grid) +
      text(x(i), base + 18, times[i], `text-anchor="${i === 0 ? 'start' : i === 72 ? 'end' : 'middle'}"`);
  }
  html += line(left, bottom, right, bottom, grid) + line(left, base, right, base, grid);
  if (channel && limit >= 10) {
    for (const high of [true, false]) {
      let path = '';
      for (let i = 10; i <= limit; i++) {
        const past = bars.slice(i - 10, i);
        const value = high ? Math.max(...past.map((b) => b.h)) : Math.min(...past.map((b) => b.l));
        path += (path ? 'L' : 'M') + x(i) + ' ' + y(value) + ' ';
      }
      html += `<path d="${path}" stroke="${blue}" stroke-width="1.2" opacity=".8" fill="none"/>`;
    }
  }
  const volume = Math.max(0.001, ...bars.map((b) => b.buy + b.sell));
  const width = Math.max(1, dx * 0.67);
  for (let i = 0; i < bars.length; i++) {
    const b = bars[i],
      color = b.c >= b.o ? up : down;
    html += line(x(i), y(b.h), x(i), y(b.l), color);
    html += rect(
      x(i) - width / 2,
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
      html += rect(x(i) - width / 2, top, width, height, shade + 'bb');
    }
  }
  html += text(right + 6, bottom + 19, 'Vol · oz') + text(right + 6, base - 1, volume.toFixed(2));
  const last = bars.at(-1),
    mark = y(last.c),
    tone = last.c >= last.o ? up : down;
  html +=
    line(x(limit), mark, right, mark, tone, 'stroke-dasharray="3 3"') +
    rect(right, mark - 9, w - right, 18, tone, 3) +
    text(right + 4, mark + 4, last.c.toFixed(2), 'fill="white" font-weight="550"');
  if (t.signal != null && limit >= t.signal) {
    const a = t.signal,
      s = t.sign === 1;
    const sy = y(s ? bars[a].h : bars[a].l);
    html +=
      line(x(a), sy, x(a), sy + (s ? -11 : 11), blue) + label(x(a), sy + (s ? -28 : 10), 'Signal', blue);
    if (entered) {
      const start = y(t.price_in);
      const longColor = s ? up : down;
      html += line(x(t.entry), start, x(limit), start, longColor, 'stroke-dasharray="4 4"');
      const tagY = s ? Math.max(start, y(bars[t.entry].l)) + 8 : Math.min(start, y(bars[t.entry].h)) - 26;
      html +=
        line(x(t.entry), start, x(t.entry), tagY + (s ? 0 : 18), longColor) +
        label(x(t.entry), tagY, s ? 'Long' : 'Short', longColor, 48);
      html += `<circle cx="${x(t.entry)}" cy="${start}" r="3.5" fill="${longColor}" stroke="white"/>`;
    }
    if (limit === 72 && t.price_out != null) {
      const py = y(t.price_out);
      const above = t.entry > 62 ? s : py > bottom / 2;
      html +=
        line(x(72), py, x(72), py + (above ? -9 : 9), '#27384b') +
        label(x(72), py + (above ? -27 : 9), 'Exit', '#27384b', 38) +
        `<circle cx="${x(72)}" cy="${py}" r="3.5" fill="#27384b" stroke="white"/>`;
    }
  }
  if (limit < 72)
    html += line(x(limit) + dx / 2, 10, x(limit) + dx / 2, base, '#8c9cae', 'stroke-dasharray="4 3"');
  svg.innerHTML = html + '<g id="crosshair"></g>';
  const cursor = svg.querySelector('g');
  tip.hidden = true;
  svg.onpointermove = (e) => {
    const box = svg.getBoundingClientRect();
    const i = Math.floor((e.clientX - box.left - left) / dx),
      b = bars[i];
    if (!b) {
      tip.hidden = true;
      cursor.replaceChildren();
      return;
    }
    cursor.innerHTML =
      line(x(i), 6, x(i), base, '#74869a', 'stroke-dasharray="3 3"') +
      line(left, y(b.c), right, y(b.c), '#74869a', 'stroke-dasharray="3 3"');
    const label = (v) => (v === 1 ? 'Bullish' : v === -1 ? 'Bearish' : 'Neutral');
    tip.innerHTML =
      `<b>${times[i]} IST · ${b.count} trades</b>` +
      [
        ['Open', fmt(b.o)],
        ['High', fmt(b.h)],
        ['Low', fmt(b.l)],
        ['Close', fmt(b.c)],
        ['Taker buys', b.buy + ' oz'],
        ['Taker sells', b.sell + ' oz'],
        ['Votes', day.votes[i].map(label).join(' / ')],
      ]
        .map(([k, v]) => `<div>${k}<b>${v}</b></div>`)
        .join('');
    tip.hidden = false;
    tip.style.left =
      Math.max(0, Math.min(w - tip.offsetWidth, x(i) > w / 2 ? x(i) - tip.offsetWidth - 8 : x(i) + 8)) +
      'px';
  };
  svg.onpointerleave = () => {
    tip.hidden = true;
    cursor.replaceChildren();
  };
}

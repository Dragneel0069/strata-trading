// Script geometry uses actual time/price coordinates on its host series; it adds no data points,
// axis labels, price-scale margins or autoscale provider. Canvas operates in CSS/media pixels.
import { layoutScriptText, measureTextBounds, textLeaderSegments, intersectsText } from './script-text-layout.js';
import { ScriptTextOverflow } from './script-text-overflow.js';

const isLayoutLabel = (item) => item.avoidOverlap === true && (item.type === 'text' || (item.type === 'vline' && !!item.text));
const samePoint = (a, b) => a.x === b.x && a.y === b.y;

function overflowUiReason(item, panel) {
  const anchor = { left: item.anchorX, right: item.anchorX, top: item.anchorY, bottom: item.anchorY };
  if (intersectsText(anchor, panel, 1)) return 'overflow-ui-obscures-anchor';
  if (!item.leader || samePoint(item.leader.from, item.leader.to)) return null;
  // Reuse the existing pad/epsilon and normalized endpoints, rather than a second slab test.
  // A tangent may split the path without removing any interval: continuity, not part count, matters.
  const whole = textLeaderSegments(item.leader, [])[0];
  let end = whole.from;
  for (const part of textLeaderSegments(item.leader, [panel])) {
    if (!samePoint(end, part.from)) return 'overflow-ui-obscures-leader';
    end = part.to;
  }
  return samePoint(end, whole.to) ? null : 'overflow-ui-obscures-leader';
}

export class ScriptDrawings {
  constructor(getData, getTheme = () => ({})) {
    this.getData = getData;
    this.getTheme = getTheme;
    this.chart = null;
    this.series = null;
    this.hidden = false;
    this._request = null;
    // Inspectable per-top-pass audit records, including overflow and skipped off-screen anchors.
    this.textLayout = [];
    this.textObstacles = [];
    this.textOverflow = new ScriptTextOverflow(() => this.update());
    this._views = ['bottom', 'top'].map((layer) => ({
      zOrder: () => layer,
      renderer: () => ({ draw: (target) => this.draw(target, layer) }),
    }));
  }
  attached({ chart, series, requestUpdate }) { this.chart = chart; this.series = series; this._request = requestUpdate; }
  detached() { this.clearTextLayout(); this.chart = null; this.series = null; this._request = null; }
  updateAllViews() {} // Reproject on every draw, not just when the script finishes (pan/zoom/scale).
  paneViews() { return this._views; }
  update() { this._request?.(); }
  setHidden(on) { this.hidden = on; if (on) this.clearTextLayout(); this.update(); }
  clearTextLayout() { this.textLayout = []; this.textObstacles = []; this._layoutKey = null; this.textOverflow.remove(); }

  draw(target, layer) {
    const items = this.hidden ? null : this.getData();
    if (!items?.length || !this.chart || !this.series) { this.clearTextLayout(); return; }
    const ts = this.chart.timeScale();
    const theme = this.getTheme();
    target.useMediaCoordinateSpace(({ context: ctx, mediaSize: { width, height } }) => {
      ctx.save();
      ctx.beginPath(); ctx.rect(0, 0, width, height); ctx.clip();
      const placed = layer === 'top' ? this.prepareTextLayout(ctx, items, ts, width, height, theme) : [];
      for (const item of items) {
        if ((item.type === 'box') !== (layer === 'bottom')) continue;
        if (item.type === 'text' && item.avoidOverlap === true) continue; // Painted after geometry and thin leaders.
        if (item.type === 'table') { this.drawTable(ctx, item, width, height, theme); continue; }
        const x1 = ts.timeToCoordinate(item.t1);
        const y1 = item.type === 'vline' ? 0 : this.series.priceToCoordinate(item.p1);
        if (!Number.isFinite(x1) || !Number.isFinite(y1)) continue;
        ctx.save();
        ctx.strokeStyle = item.color;
        ctx.fillStyle = item.color;
        if (item.type === 'text') {
          // Never clamp text anchored to an off-screen candle/price onto a pane edge.
          if (x1 >= 0 && x1 < width && y1 >= 0 && y1 < height) {
            ctx.font = `${item.fontSize}px sans-serif`;
            ctx.textAlign = item.align;
            ctx.textBaseline = item.position === 'below' ? 'top' : item.position === 'above' ? 'bottom' : 'middle';
            const x = x1 + (item.align === 'right' ? -6 : item.align === 'center' ? 0 : 6);
            const y = y1 + (item.position === 'below' ? 4 : item.position === 'above' ? -4 : 0);
            ctx.fillText(item.text, x, y);
          }
        } else if (item.type === 'vline') {
          ctx.lineWidth = item.width;
          ctx.setLineDash(this.dash(item.style));
          ctx.beginPath(); ctx.moveTo(x1, 0); ctx.lineTo(x1, height); ctx.stroke();
          if (item.text && item.avoidOverlap !== true && x1 >= 0 && x1 < width) {
            ctx.font = '10px sans-serif'; ctx.textAlign = 'left'; ctx.textBaseline = 'bottom';
            ctx.fillText(item.text, x1 + 4, height - 5);
          }
        } else {
          const x2 = ts.timeToCoordinate(item.t2), y2 = this.series.priceToCoordinate(item.p2);
          if (Number.isFinite(x2) && Number.isFinite(y2)) {
            if (item.type === 'box') {
              const half = Math.max(0.5, ts.options?.().barSpacing ?? 6) / 2;
              const x = Math.min(x1, x2) - half, y = Math.min(y1, y2);
              const w = Math.abs(x2 - x1) + 2 * half, h = Math.max(1, Math.abs(y2 - y1));
              ctx.globalAlpha = item.opacity / 100;
              ctx.fillRect(x, y, w, h);
              if (item.borderWidth > 0) {
                ctx.globalAlpha = Math.min(1, item.opacity / 100 + 0.15);
                ctx.lineWidth = item.borderWidth; ctx.setLineDash([]);
                ctx.strokeRect(x, y, w, h);
              }
            } else {
              ctx.lineWidth = item.width; ctx.setLineDash(this.dash(item.style));
              ctx.beginPath(); ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke();
            }
          }
        }
        ctx.restore();
      }
      this.drawLaidOutText(ctx, placed);
      ctx.restore();
    });
  }

  prepareTextLayout(ctx, items, ts, width, height, theme) {
    if (!items.some(isLayoutLabel)) { this.clearTextLayout(); return []; }
    const labels = [], obstacles = [];
    ctx.save();
    items.forEach((item, id) => {
      if (item.type === 'table') {
        const table = this.tableLayout(ctx, item, width, height);
        if (table) obstacles.push({ left: table.x, right: table.x + table.w, top: table.y, bottom: table.y + table.h, kind: 'table', id });
        return;
      }
      if (item.type !== 'text' && !(item.type === 'vline' && item.text)) return;
      const anchorX = ts.timeToCoordinate(item.t1);
      // A caption has a real time-line footer, NOT a price. Keep its legacy fill origin below.
      const anchorY = item.type === 'vline' ? height - 1 : this.series.priceToCoordinate(item.p1);
      const label = item.type === 'vline' ? { ...item, fontSize: 10, align: 'left', position: 'above' } : item;
      const visible = Number.isFinite(anchorX) && Number.isFinite(anchorY) && anchorX >= 0 && anchorX < width && anchorY >= 0 && anchorY < height;
      if (!visible) {
        if (isLayoutLabel(item)) labels.push({ ...label, id, anchorX, anchorY, bounds: null });
        return;
      }
      const x = anchorX + (item.type === 'vline' ? 4 : item.align === 'right' ? -6 : item.align === 'center' ? 0 : 6);
      const y = item.type === 'vline' ? height - 5 : anchorY + (item.position === 'below' ? 4 : item.position === 'above' ? -4 : 0);
      const size = item.type === 'vline' ? 10 : item.fontSize;
      ctx.font = `${size}px sans-serif`;
      ctx.textAlign = item.type === 'vline' ? 'left' : item.align;
      ctx.textBaseline = item.type === 'vline' ? 'bottom' : this.textBaseline(item.position);
      const bounds = measureTextBounds(ctx, item.text, x, y, size);
      if (isLayoutLabel(item)) labels.push({ ...label, id, anchorX, anchorY, x, y, bounds });
      else obstacles.push({ ...bounds, kind: item.type, id });
    });
    ctx.restore();
    // Most repaints (crosshair moves, live ticks that don't move a label) see the same labels in
    // the same places: reuse the last layout instead of searching again. Anything that can move a
    // name or its overflow list (text, fonts, anchors, pane size, obstacles, theme, list opened)
    // is part of the key. A list placed in the legend's flow depends on the page around it: no reuse.
    const key = this.layoutKey(labels, obstacles, width, height, theme);
    if (key === this._layoutKey) return this.textLayout.filter((item) => item.status === 'placed');
    this._layoutKey = null;
    let result = layoutScriptText(labels, { width, height, obstacles });
    const overflow = result.filter((item) => item.status === 'overflow');
    const panel = this.textOverflow.update(overflow, { chart: this.chart, series: this.series, width, height, theme, obstacles, preview: true });
    if (panel) {
      obstacles.push({ ...panel, kind: 'overflow' });
      result = layoutScriptText(labels, { width, height, obstacles });
      const natural = new Map(labels.map((item) => [item.id, item]));
      result = result.map((item) => {
        if (item.status !== 'placed') return item;
        const reason = overflowUiReason(item, panel);
        if (!reason) return item;
        // A text slot is not a readable association if this UI hides its true endpoint or route.
        // Retain natural measurements/identity only, never stale final paint coordinates or leaders.
        const { x, y, bounds, ...identity } = natural.get(item.id);
        return { ...identity, status: 'overflow', reason, preferred: { x, y, bounds } };
      });
      // Commit the complete final list once. Fixed disclosure geometry is independent of its count.
      this.textOverflow.update(result.filter((item) => item.status === 'overflow'), { chart: this.chart, series: this.series, width, height, theme, obstacles: obstacles.slice(0, -1) });
    }
    this.textLayout = result;
    this.textObstacles = obstacles;
    if (this.textOverflow.mode !== 'legend-flow') this._layoutKey = key;
    return result.filter((item) => item.status === 'placed');
  }

  layoutKey(labels, obstacles, width, height, theme) {
    const box = (b) => b && [b.left, b.right, b.top, b.bottom];
    return JSON.stringify([width, height, theme.bg, theme.text, theme.border, !!this.textOverflow.element?.open,
      labels.map((l) => [l.id, l.type, l.text, l.color, l.fontSize, l.align, l.position, l.t1, l.p1, l.x, l.y, l.anchorX, l.anchorY, box(l.bounds)]),
      obstacles.map((o) => [o.kind, o.id, ...box(o)])]);
  }

  textBaseline(position) { return position === 'below' ? 'top' : position === 'above' ? 'bottom' : 'middle'; }

  drawLaidOutText(ctx, placed) {
    const occupied = [...this.textObstacles, ...placed.map((item) => item.bounds)];
    // All leaders precede opt-in ink; clipped segments also avoid immutable legacy/table ink.
    for (const item of placed) {
      if (!item.leader) continue;
      ctx.save(); ctx.strokeStyle = item.color; ctx.lineWidth = 1; ctx.globalAlpha = 0.65; ctx.setLineDash([2, 3]);
      const segments = textLeaderSegments(item.leader, occupied);
      ctx.beginPath();
      for (const part of segments) { ctx.moveTo(part.from.x, part.from.y); ctx.lineTo(part.to.x, part.to.y); }
      ctx.stroke();
      const tick = { left: item.anchorX - 1, right: item.anchorX + 1, top: item.anchorY - 2, bottom: item.anchorY + 2 };
      if (!occupied.some((r) => intersectsText(tick, r, 1))) {
        ctx.setLineDash([]); ctx.beginPath(); ctx.moveTo(item.anchorX, item.anchorY - 2); ctx.lineTo(item.anchorX, item.anchorY + 2); ctx.stroke();
      }
      ctx.restore();
    }
    for (const item of placed) {
      ctx.save(); ctx.fillStyle = item.color; ctx.font = `${item.fontSize}px sans-serif`;
      ctx.textAlign = item.align; ctx.textBaseline = this.textBaseline(item.position);
      ctx.fillText(item.text, item.x, item.y); ctx.restore();
    }
  }

  dash(style) { return style === 'dotted' ? [1, 3] : style === 'dashed' ? [5, 4] : []; }

  tableLayout(ctx, item, width, height) {
    const rows = item.rows;
    if (!rows.length || width < 50 || height < 50) return null;
    const count = Math.max(0, ...rows.map((r) => r.length));
    if (!count) return null;
    ctx.save(); ctx.font = `${item.fontSize}px sans-serif`; ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
    const gap = 14, pad = 8, rowH = item.fontSize + 8, inkPad = 1; // CSS px of hinting/raster safety per side.
    const extents = Array.from({ length: count }, () => ({ left: 0, right: 0 }));
    rows.forEach((row) => row.forEach((cell, ci) => {
      const bounds = measureTextBounds(ctx, cell, 0, 0, item.fontSize);
      extents[ci].left = Math.min(extents[ci].left, bounds.left);
      extents[ci].right = Math.max(extents[ci].right, bounds.right);
    }));
    // All rows share one paint origin per column. Left and right extrema may belong to DIFFERENT
    // cells, so max(single-cell width) is insufficient once a common left inset is applied.
    const colInsets = extents.map((b) => inkPad - b.left);
    const cols = extents.map((b) => b.right - b.left + 2 * inkPad);
    ctx.restore();
    const natural = cols.reduce((a, b) => a + b, 0) + (count - 1) * gap + 2 * pad;
    const w = Math.min(width - 20, natural), h = Math.min(height - 20, rows.length * rowH + 2 * pad);
    const x = item.position.endsWith('Right') ? width - w - 10 : 10;
    // Top tables leave space for the chart's existing indicator/OHLC legend.
    const y = item.position.startsWith('bottom') ? height - h - 10 : Math.min(54, height - h - 10);
    return { rows, gap, pad, rowH, cols, colInsets, natural, x, y, w, h };
  }

  drawTable(ctx, item, width, height, theme) {
    const layout = this.tableLayout(ctx, item, width, height);
    if (!layout) return;
    const { rows, gap, pad, rowH, cols, colInsets, natural, x, y, w, h } = layout;
    const count = cols.length;
    ctx.save(); ctx.font = `${item.fontSize}px sans-serif`;
    ctx.fillStyle = item.background || theme.bg || '#15171b';
    ctx.globalAlpha = 0.94; ctx.fillRect(x, y, w, h); ctx.globalAlpha = 1;
    ctx.strokeStyle = theme.border || '#444'; ctx.lineWidth = 1; ctx.setLineDash([]); ctx.strokeRect(x, y, w, h);
    ctx.beginPath(); ctx.rect(x + 1, y + 1, w - 2, h - 2); ctx.clip();
    ctx.fillStyle = item.color || theme.text || '#a9a49b';
    ctx.textAlign = 'left'; ctx.textBaseline = 'middle';
    const scale = natural > w ? Math.max(0, (w - 2 * pad - (count - 1) * gap) / Math.max(1, cols.reduce((a, b) => a + b, 0))) : 1;
    rows.forEach((r, ri) => {
      let cx = x + pad;
      r.forEach((cell, ci) => {
        // A clipped cell cannot overwrite its neighbour on small panes. Values are plain canvas text.
        ctx.save(); ctx.beginPath(); ctx.rect(cx, y + pad + ri * rowH, Math.max(1, cols[ci] * scale), rowH); ctx.clip();
        ctx.fillText(cell, cx + colInsets[ci], y + pad + (ri + 0.5) * rowH); ctx.restore();
        cx += cols[ci] * scale + gap;
      });
    });
    ctx.restore();
  }
}

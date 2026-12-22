// Exceptional density fallback, owned by one ScriptDrawings primitive. Canvas overflow records
// are never painted on top of other names. A native <details> retains every complete name, real
// time and original colour (plus real prices for price-anchored text), without HTML interpolation
// or changing script settings. Vertical-line captions have no price.
import { layoutScriptText } from './script-text-layout.js';
import { t } from './i18n.js';

function panelSlot(width, height, w, h, obstacles) {
  if (w > width || h > height) return null;
  const left = Math.max(0, width - w - 4), top = Math.max(0, height - h - 4);
  const [slot] = layoutScriptText([{ id: 'overflow-panel', anchorX: 0, anchorY: 0, x: left, y: top,
    position: 'right', align: 'left', bounds: { left, right: left + w, top, bottom: top + h } }], { width, height, obstacles });
  return slot.status === 'placed' ? slot.bounds : null;
}

export class ScriptTextOverflow {
  constructor(requestUpdate) { this.requestUpdate = requestUpdate; this.element = null; this.bounds = null; this.mode = null; this.signature = ''; }
  remove() {
    this.element?.remove(); this.element = null; this.bounds = null; this.mode = null; this.signature = '';
  }
  update(records, { chart, series, width, height, theme, obstacles, preview = false }) {
    if (!records.length) { this.remove(); return null; }
    const host = chart.chartElement?.();
    const paneApi = series.getPane?.();
    const pane = paneApi?.getHTMLElement?.();
    const doc = host?.ownerDocument;
    if (!host || !pane || !doc?.createElement) { this.remove(); this.mode = 'unavailable'; return null; }
    if (!this.element) {
      const details = doc.createElement('details');
      details.dataset.scriptTextOverflow = '';
      const summary = doc.createElement('summary'); summary.dataset.scriptTextOverflowSummary = '';
      Object.assign(summary.style, { cursor: 'pointer', height: '26px', boxSizing: 'border-box', padding: '3px 5px', lineHeight: '20px', whiteSpace: 'nowrap' });
      const list = doc.createElement('div'); list.dataset.scriptTextOverflowList = ''; list.setAttribute('role', 'list');
      list.setAttribute('tabindex', '0'); list.setAttribute('aria-label', t('scr.overflow.list'));
      Object.assign(list.style, { overflowY: 'auto', overflowX: 'hidden', overscrollBehavior: 'contain', padding: '0 6px 4px', boxSizing: 'border-box' });
      details.append(summary, list);
      details.addEventListener('toggle', () => this.requestUpdate());
      for (const event of ['pointerdown', 'pointerup', 'mousedown', 'mouseup', 'click', 'dblclick', 'touchstart', 'touchend', 'wheel', 'contextmenu', 'keydown', 'keyup']) details.addEventListener(event, (e) => e.stopPropagation());
      Object.assign(details.style, { boxSizing: 'border-box', pointerEvents: 'auto', zIndex: '5', font: '12px sans-serif', border: '1px solid', borderRadius: '3px' });
      this.element = details;
    }
    const details = this.element, summary = details.children[0], list = details.children[1];
    // First reserve geometry, then commit the FINAL overflow identities once. Rebuilding the
    // preliminary list on every frame would discard row/scroll state whenever reserving the UI
    // sends additional names into overflow. Geometry is fixed-size and independent of count.
    if (!preview) {
      const caption = t('scr.overflow.more', { n: records.length });
      summary.textContent = `+${records.length}`;
      summary.setAttribute('aria-label', caption); summary.title = caption;
    }
    const signature = JSON.stringify(records.map(({ id, type, text, p1, t1, color, reason }) => [id, type, text, p1, t1, color, reason]));
    if (!preview && signature !== this.signature) {
      const rows = records.map((item) => {
        const row = doc.createElement('div'); row.dataset.scriptTextIndex = String(item.id); row.setAttribute('role', 'listitem');
        row.dataset.type = item.type; row.dataset.text = item.text;
        if (item.type !== 'vline') row.dataset.price = String(item.p1);
        row.dataset.time = String(item.t1); row.dataset.color = item.color;
        Object.assign(row.style, { padding: '4px 0', overflowWrap: 'anywhere', whiteSpace: 'normal', lineHeight: '16px' });
        const swatch = doc.createElement('span'); swatch.setAttribute('aria-hidden', 'true');
        Object.assign(swatch.style, { display: 'inline-block', width: '8px', height: '8px', marginRight: '4px', background: item.color, border: '1px solid currentColor' });
        const name = doc.createElement('span'); name.dataset.scriptTextName = ''; name.textContent = item.text;
        const value = doc.createElement('div'); value.textContent = item.type === 'vline'
          ? t('scr.overflow.vline', { time: item.t1, color: item.color })
          : t('scr.overflow.price', { price: item.p1, time: item.t1, color: item.color });
        row.append(swatch, name, value); return row;
      });
      list.replaceChildren(...rows); this.signature = signature;
    }
    details.style.background = theme.bg || '#15171b'; details.style.color = theme.text || '#a9a49b'; details.style.borderColor = theme.border || '#444';
    const open = details.open;
    const sizes = open
      ? [[Math.min(280, width - 8), Math.min(200, height - 8)], [Math.min(180, width - 8), 80], [72, 52]]
      : [[72, 28]];
    let bounds = null;
    for (const [w, h] of sizes) {
      if (w < 48 || h < 28) continue;
      bounds = panelSlot(width, height, w, h, obstacles);
      if (bounds) break;
    }
    const paneRect = pane.getBoundingClientRect();
    const leftScale = (paneApi.priceScale?.('left') || chart.priceScale?.('left'))?.width?.() || 0;
    const cell = host.closest?.('.cell');
    if (bounds) {
      // Wickline's chart-host handles drawing clicks in CAPTURE phase. A child cannot stop an
      // ancestor capture listener, so mount as a sibling in the positioned cell, not in chart-host.
      const mount = cell || host;
      if (details.parentElement !== mount) mount.append(details);
      const mountRect = mount.getBoundingClientRect();
      this.mode = 'pane';
      Object.assign(details.style, { position: 'absolute', margin: '0', left: `${paneRect.left - mountRect.left + leftScale + bounds.left}px`,
        top: `${paneRect.top - mountRect.top + bounds.top}px`, width: `${bounds.right - bounds.left}px`, height: `${bounds.bottom - bounds.top}px` });
    } else {
      // A pane can be smaller than even a disclosure control, or immutable legacy/table text may
      // fill it. Do NOT cover that text with a badge. Use the existing legend's normal flow after
      // its other rows (or a normal-flow sibling of the chart for non-Wickline hosts). This rare
      // escape hatch is diagnosed separately, not reported as successful on-canvas placement.
      const legend = cell?.querySelector?.('.legend');
      const parent = legend || host.parentElement;
      if (!parent) { this.remove(); this.mode = 'unavailable'; return null; }
      if (details.parentElement !== parent) parent.append(details);
      this.mode = 'legend-flow';
      Object.assign(details.style, { position: 'relative', margin: '2px 0', left: '0', top: '0', width: `${Math.max(48, Math.min(280, width))}px`, height: open ? '160px' : '28px' });
      const r = details.getBoundingClientRect();
      bounds = { left: r.left - paneRect.left - leftScale, right: r.right - paneRect.left - leftScale,
        top: r.top - paneRect.top, bottom: r.bottom - paneRect.top };
    }
    list.style.height = `${Math.max(0, (bounds.bottom - bounds.top) - 28)}px`;
    this.bounds = bounds;
    return bounds;
  }
}

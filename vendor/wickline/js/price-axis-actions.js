// Price-pane quick actions. DOM input, not synced crosshairs, owns the hovered price.
// The menu captures a price once; moving into it must not change the action's target.
import { t } from './i18n.js';
import { formatNumber, uid } from './util.js';

const PLUS = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 6v12M6 12h12"/></svg>';
const BELL = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M18 8a6 6 0 0 0-12 0c0 7-3 7-3 9h18c0-2-3-2-3-9M10 21h4M19 2v6M16 5h6"/></svg>';
const LINE = '<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M2 12h7m6 0h7"/><circle cx="12" cy="12" r="3"/></svg>';
let openOwner = null;

/** Round to the symbol's displayed decimals, not to a made-up exchange tick size. */
export function axisPrice(series, y, precision = 2) {
  const value = series?.coordinateToPrice(y);
  if (!Number.isFinite(value)) return null;
  const p = Number.isInteger(precision) ? Math.max(0, Math.min(20, precision)) : 2;
  const price = Number(value.toFixed(p));
  return Number.isFinite(price) ? price : null;
}

/** Keep a floating menu on screen, including in a narrow chart or at its bottom edge. */
export function menuPosition(anchor, size, viewport) {
  return {
    left: Math.max(8, Math.min(anchor.right - size.width, viewport.width - size.width - 8)),
    top: Math.max(8, Math.min(anchor.bottom + 4, viewport.height - size.height - 8)),
  };
}

export class PriceAxisActions {
  constructor(view) {
    this.view = view;
    this.listeners = [];
    const doc = view.el.ownerDocument;
    this.win = doc.defaultView;
    this.root = doc.createElement('div');
    this.root.className = 'price-axis-actions';
    this.root.hidden = true;
    const id = `price-axis-menu-${uid()}`;
    this.root.innerHTML = `<button type="button" class="price-axis-add" aria-haspopup="menu" aria-expanded="false" aria-controls="${id}">${PLUS}</button><span class="price-axis-value"></span>`;
    this.button = this.root.querySelector('button');
    this.value = this.root.querySelector('span');
    this.guide = doc.createElement('div');
    this.guide.className = 'price-axis-guide';
    this.guide.hidden = true;
    view.el.append(this.guide, this.root);
    this.menu = doc.createElement('div');
    this.menu.id = id;
    this.menu.className = 'menu price-axis-menu';
    this.menu.setAttribute('role', 'menu');
    this.menu.hidden = true;
    this.menu.innerHTML = `<button type="button" role="menuitem" data-price-action="alert">${BELL}<span></span></button><button type="button" role="menuitem" data-price-action="hline">${LINE}<span></span></button>`;
    doc.body.append(this.menu);

    this.listen(view.chartEl, 'pointermove', (e) => this.move(e));
    this.listen(this.root, 'pointermove', (e) => {
      if (this.menu.hidden && view.alertLineHit?.(e)?.label) this.close();
    });
    for (const host of [view.chartEl, this.root]) this.listen(host, 'pointerleave', (e) => {
      if (this.menu.hidden && !this.root.contains(e.relatedTarget) && !view.chartEl.contains(e.relatedTarget)
        && doc.activeElement !== this.button) this.close();
    });
    // Only the small plus is interactive; the price label leaves native axis dragging intact.
    // Let mousedown reach the app's existing outside-click handlers (other menus/settings).
    for (const type of ['pointerdown', 'dblclick']) this.listen(this.button, type, (e) => e.stopPropagation());
    this.listen(this.button, 'click', (e) => {
      e.stopPropagation();
      if (this.menu.hidden) this.open(); else this.close();
    });
    this.listen(this.button, 'keydown', (e) => {
      if (e.key === 'Escape') { e.stopPropagation(); this.close(); }
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); e.stopPropagation(); this.open(e.key === 'ArrowUp'); }
    });
    this.listen(this.menu, 'click', (e) => {
      const action = e.target.closest('[data-price-action]')?.dataset.priceAction;
      if (action) this.choose(action);
    });
    this.listen(this.menu, 'keydown', (e) => {
      e.stopPropagation();
      if (e.key === 'Escape') { e.preventDefault(); this.close(true); return; }
      if (e.key === 'Tab') { this.close(); return; }
      const items = [...this.menu.querySelectorAll('button')];
      let i = items.indexOf(doc.activeElement);
      if (e.key === 'ArrowDown') i = (i + 1) % items.length;
      else if (e.key === 'ArrowUp') i = (i + items.length - 1) % items.length;
      else if (e.key === 'Home') i = 0;
      else if (e.key === 'End') i = items.length - 1;
      else return;
      e.preventDefault();
      items[i].focus();
    });
    this.listen(doc, 'pointerdown', (e) => {
      if (!this.root.contains(e.target) && !this.menu.contains(e.target)) this.close();
    }, true);
    this.listen(doc, 'focusin', (e) => {
      if (!this.menu.hidden && !this.root.contains(e.target) && !this.menu.contains(e.target)) this.close();
    });
    this.listen(view.chartEl, 'wheel', () => this.close(), { passive: true });
    for (const type of ['blur', 'resize', 'pagehide']) this.listen(this.win, type, () => this.close());
    this.listen(doc, 'visibilitychange', () => { if (doc.hidden) this.close(); });
    this.resizeObserver = new ResizeObserver(() => this.close());
    this.resizeObserver.observe(view.chartEl);
  }

  listen(target, type, fn, options) {
    target.addEventListener(type, fn, options);
    this.listeners.push(() => target.removeEventListener(type, fn, options));
  }

  canUse() {
    const v = this.view, d = v.drawings;
    return !v.destroyed && !v.rebuilding && !v.replayPick && !v.drag && v.main && v.bars.length > 0
      && d.key === v.state.symbol && d.tool === 'cursor' && !d.pending && !d.drag && !d.erasing && !d.measuring
      && v.q('.overlay.loading').hidden && v.q('.overlay.error').hidden;
  }

  valid(p) {
    const v = this.view;
    return p && this.canUse() && p.symbol === v.state.symbol && p.tf === v.state.tf
      && p.series === v.main && p.gen === v.loadGen;
  }

  move(e) {
    if (!this.menu.hidden) { if (!this.valid(this.target)) this.close(); return; }
    if (e.buttons || e.shiftKey || (e.pointerType && e.pointerType !== 'mouse') || !this.canUse()) { this.close(); return; }
    // Existing alert titles and axis labels are clickable: do not cover them with the plus.
    const alertHit = this.view.alertLineHit?.(e);
    if (alertHit?.label) { this.close(); return; }
    const v = this.view, pane = v.chart.panes()[0], paneEl = pane?.getHTMLElement();
    if (!paneEl) { this.close(); return; }
    const r = v.chartEl.getBoundingClientRect(), pr = paneEl.getBoundingClientRect();
    const cell = v.el.getBoundingClientRect();
    const left = v.chart.priceScale('left').width();
    const width = v.chart.timeScale().width(), right = left + width;
    const axis = v.chart.priceScale('right').width(), height = pane.getHeight();
    const x = e.clientX - r.left, y = e.clientY - pr.top;
    if (width < 30 || axis <= 0 || height < 28 || x < left || x > right + axis || y < 0 || y >= height) { this.close(); return; }
    const titleWidth = Math.max(60, (v.chart.options?.()?.layout?.fontSize || 12) * 6);
    if (alertHit && width < titleWidth + axis + 32) { this.close(); return; }
    const price = axisPrice(v.main, y, v.meta.precision);
    if (price == null) { this.close(); return; }
    this.point = { price, symbol: v.state.symbol, tf: v.state.tf, series: v.main, gen: v.loadGen };
    const text = v.formatPrice(price);
    this.value.textContent = text;
    this.button.title = t('chart.priceActions', { price: text });
    this.button.setAttribute('aria-label', this.button.title);
    // Keep quick-add available at an existing level, left of its title (including the chosen price).
    this.root.style.left = `${r.left - cell.left + right - (alertHit ? titleWidth + axis + 32 : 28)}px`;
    // Clip the label, not the price coordinate, at the pane's top and bottom.
    this.root.style.top = `${pr.top - cell.top + Math.max(12, Math.min(y, height - 12)) - 12}px`;
    this.value.style.width = `${axis}px`;
    Object.assign(this.guide.style, { left: `${r.left - cell.left + left}px`, width: `${width}px`, top: `${pr.top - cell.top + y}px` });
    this.root.hidden = this.guide.hidden = false;
  }

  open(last = false) {
    if (!this.valid(this.point)) { this.close(); return; }
    if (openOwner && openOwner !== this) openOwner.close();
    this.target = { ...this.point };
    openOwner = this;
    const v = this.view;
    v.hooks.onActivate?.(v);
    // Use the full number in the menu even on compact (market-cap) axes.
    const price = formatNumber(this.target.price, v.meta.precision ?? 2);
    this.menu.setAttribute('aria-label', t('chart.priceActions', { price }));
    this.menu.querySelector('[data-price-action="alert"] span').textContent = t('chart.quickAlert', { price, ticker: v.ticker });
    this.menu.querySelector('[data-price-action="hline"] span').textContent = t('chart.quickHline', { price });
    this.menu.hidden = false;
    const pos = menuPosition(this.button.getBoundingClientRect(), { width: this.menu.offsetWidth, height: this.menu.offsetHeight },
      { width: this.win.innerWidth, height: this.win.innerHeight });
    this.menu.style.left = `${pos.left}px`;
    this.menu.style.top = `${pos.top}px`;
    this.button.setAttribute('aria-expanded', 'true');
    const items = this.menu.querySelectorAll('button');
    items[last ? items.length - 1 : 0].focus();
  }

  choose(action) {
    const p = this.target, valid = this.valid(p), v = this.view;
    this.close();
    if (!valid) return;
    if (action === 'alert') v.hooks.onCreateAlert?.(v, p.price);
    if (action === 'hline') v.drawings.addHorizontalLine(p.price);
  }

  close(restoreFocus = false) {
    this.menu.hidden = true;
    this.button.setAttribute('aria-expanded', 'false');
    this.target = null;
    if (openOwner === this) openOwner = null;
    if (restoreFocus && this.valid(this.point)) this.button.focus();
    else { this.root.hidden = this.guide.hidden = true; this.point = null; }
  }

  destroy() {
    this.close();
    this.resizeObserver.disconnect();
    this.listeners.forEach((remove) => remove());
    this.menu.remove(); this.root.remove(); this.guide.remove();
  }
}

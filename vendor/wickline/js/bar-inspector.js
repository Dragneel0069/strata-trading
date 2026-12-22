// Hold the left mouse button still on a chart to read one candle's open, high, low, close and change.
// Keep holding and move to read other candles; the chart does not pan while the readout is shown.
// This file owns only the gesture and the pure helpers; the chart view owns coordinates and rendering.

export const HOLD_MS = 500;  // how long the button must be held still
export const HOLD_SLOP = 4;  // px the pointer may drift during the hold (more is an ordinary pan)

/** Change of one candle against its own open: { change, pct }, or null without usable prices. */
export function barChange(bar) {
  if (!bar || !Number.isFinite(bar.open) || !Number.isFinite(bar.close)) return null;
  const change = bar.close - bar.open;
  return { change, pct: bar.open ? (change / bar.open) * 100 : null };
}

/** The bar index under a logical time-scale position, clamped to the loaded bars; -1 when there are none. */
export function barIndexAt(logical, length) {
  if (!Number.isFinite(logical) || !(length > 0)) return -1;
  return Math.max(0, Math.min(length - 1, Math.round(logical)));
}

/**
 * Where to put a w×h box near the cursor (x, y) inside a W×H area: below-right by default,
 * flipped left/up when it would not fit, and kept inside the area.
 */
export function placeBox(x, y, w, h, W, H, gap = 16, margin = 4) {
  let left = x + gap;
  if (left + w > W - margin) left = x - gap - w;
  let top = y + gap;
  if (top + h > H - margin) top = y - gap - h;
  left = Math.max(margin, Math.min(left, W - margin - w));
  top = Math.max(margin, Math.min(top, H - margin - h));
  return { left, top };
}

/** The press-and-hold gesture. `show(e)` displays the bar under the pointer (false to give up), `end()` hides it. */
export class BarInspector {
  constructor(host, { canStart, inside, show, end, holdMs = HOLD_MS, slop = HOLD_SLOP }) {
    this.host = host;
    this.canStart = canStart;
    this.inside = inside;
    this.show = show;
    this.end = end;
    this.holdMs = holdMs;
    this.slop = slop;
    this.pending = null;   // { pointerId, x, y, timer, last } while waiting for the hold
    this.active = null;    // { pointerId } while the readout is shown
    this.suppressClick = false;
    this.listeners = [];
    const doc = host.ownerDocument, win = doc.defaultView;
    this.win = win;
    const stop = (e) => { e.preventDefault(); e.stopImmediatePropagation(); };
    const listen = (target, type, fn) => {
      const options = { capture: true, passive: false };
      target.addEventListener(type, fn, options);
      this.listeners.push(() => target.removeEventListener(type, fn, options));
    };

    listen(win, 'pointerdown', (e) => {
      if (this.active || this.pending) { this.cancel(); return; } // a second button ends the gesture
      this.suppressClick = false;
      if (e.button !== 0 || e.shiftKey || e.ctrlKey || e.metaKey || e.altKey || !host.contains(e.target)
        || (e.pointerType && e.pointerType !== 'mouse') || (e.buttons != null && e.buttons !== 1)
        || !this.canStart() || !this.inside(e)) return;
      const p = { clientX: e.clientX, clientY: e.clientY };
      this.pending = { pointerId: e.pointerId, x: e.clientX, y: e.clientY, last: p,
        timer: win.setTimeout(() => this.activate(), this.holdMs) };
    });
    listen(win, 'pointermove', (e) => {
      if (this.pending && e.pointerId === this.pending.pointerId) {
        if (!(e.buttons & 1) || (e.buttons & ~1)) { this.cancel(); return; }
        if (Math.hypot(e.clientX - this.pending.x, e.clientY - this.pending.y) > this.slop) { this.cancel(); return; }
        this.pending.last = { clientX: e.clientX, clientY: e.clientY };
        return;
      }
      if (!this.active || e.pointerId !== this.active.pointerId) return;
      stop(e);
      if (!(e.buttons & 1) || (e.buttons & ~1)) { this.cancel(); return; }
      if (!this.canStart() || this.show(e) === false) this.cancel();
    });
    // The chart library pans and moves its crosshair on mouse events: it must not see them while inspecting.
    listen(win, 'mousemove', (e) => { if (this.active) stop(e); });
    const release = (e) => {
      if (e.button !== 0) return;
      if (this.pending) this.cancel();
      else if (this.active) this.cancel(); // the library still gets mouseup, so its own press ends normally
    };
    listen(win, 'pointerup', release);
    listen(win, 'mouseup', release);
    listen(win, 'pointercancel', () => this.cancel());
    // A long press is not a click: it must not select or deselect drawings.
    for (const type of ['click', 'dblclick']) {
      listen(win, type, (e) => { if (this.suppressClick && e.button === 0) { this.suppressClick = false; stop(e); } });
    }
    listen(win, 'contextmenu', () => this.cancel());
    for (const type of ['blur', 'pagehide']) listen(win, type, () => this.cancel());
    listen(doc, 'visibilitychange', () => { if (doc.hidden) this.cancel(); });
    listen(win, 'keydown', (e) => {
      if (!this.active && !this.pending) return;
      if (e.key === 'Escape' && this.active) stop(e);
      this.cancel();
    });
  }

  activate() {
    const p = this.pending;
    if (!p) return;
    this.pending = null;
    if (!this.canStart()) return;
    this.active = { pointerId: p.pointerId };
    if (this.show(p.last) === false) { this.active = null; return; }
    this.suppressClick = true;
    this.host.classList.add('bar-inspecting');
  }

  cancel() {
    if (this.pending) { this.win.clearTimeout(this.pending.timer); this.pending = null; }
    if (!this.active) return;
    this.active = null;
    this.host.classList.remove('bar-inspecting');
    this.end();
  }

  destroy() {
    this.cancel();
    this.listeners.forEach((remove) => remove());
  }
}

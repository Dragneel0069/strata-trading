// The renderer keeps its own series and axes. This controller only selects the
// visible observations and places drawings in the renderer's data coordinates.
const charts = new WeakMap();
const svgNS = 'http://www.w3.org/2000/svg';

export function chartTools(surface, redraw, {
  toolbarAnchor = surface.parentElement,
  controlIds = {},
} = {}) {
  if (charts.has(surface)) {
    const chart = charts.get(surface);
    chart.redraw = redraw;
    return chart;
  }

  const toolbar = document.createElement('div');
  toolbar.className = 'chart-tools';
  toolbar.setAttribute('role', 'group');
  toolbar.setAttribute('aria-label', 'Chart controls');
  toolbarAnchor.before(toolbar);
  const overlay = document.createElementNS(svgNS, 'svg');
  overlay.classList.add('chart-drawings');
  overlay.setAttribute('aria-hidden', 'true');
  surface.after(overlay);
  surface.parentElement.classList.add('chart-surface');
  surface.tabIndex = 0;
  surface.classList.add('chart-interactive');

  let start = 0;
  let size = 0; // Zero fits all observations, including newly revealed data.
  let total = 0;
  let scope;
  let viewportKey;
  let coords;
  let tool = 'pan';
  let first;
  let preview;
  let drag;
  let suppressClick = false;
  let drawings = [];
  const buttons = {};
  const status = document.createElement('span');
  status.className = 'chart-tool-status';
  status.setAttribute('aria-live', 'polite');
  const chart = {
    redraw,
    range(count, nextScope, nextViewportKey = nextScope, { retainDrawings = false } = {}) {
      if (scope !== nextScope || (!retainDrawings && viewportKey !== nextViewportKey)) {
        drawings = [];
        first = preview = null;
        scope = nextScope;
        sync();
      }
      if (viewportKey !== nextViewportKey) {
        viewportKey = nextViewportKey;
        size = start = 0;
      }
      total = count;
      return bounds();
    },
    trailing(count) {
      size = count;
      start = Math.max(0, total - count);
    },
    visible() { return bounds(); },
    coordinates(mapping) {
      coords = mapping;
      paint();
    },
  };

  function bounds() {
    const span = Math.min(size || total, total);
    start = Math.max(0, Math.min(start, total - span));
    return [start, start + span];
  }

  function zoom(factor, anchor = 0.5) {
    if (total < 2) return;
    const [left, end] = bounds();
    const width = end - left;
    const min = Math.min(3, total);
    const next = Math.max(min, Math.min(total, Math.round(width * factor)));
    start = Math.round(left + (width - next) * anchor);
    size = next === total ? 0 : next;
    chart.redraw();
  }

  function pan(delta) {
    const [left] = bounds();
    start = left + delta;
    chart.redraw();
  }

  function choose(next) {
    tool = next;
    first = preview = null;
    sync();
    paint();
  }

  function sync() {
    for (const name of ['pan', 'level', 'trend']) {
      buttons[name].setAttribute('aria-pressed', String(tool === name));
    }
    buttons.undo.disabled = !drawings.length && !first;
    const message = tool === 'level' ? 'Select a price or value' :
      tool === 'trend' ? (first ? 'Select the end point' : 'Select the start point') : '';
    status.textContent = message;
    surface.classList.toggle('chart-drawing-mode', tool !== 'pan');
  }

  function button(name, label, action) {
    const node = document.createElement('button');
    node.type = 'button';
    node.textContent = label;
    node.onclick = action;
    if (controlIds[name]) node.id = controlIds[name];
    buttons[name] = node;
    toolbar.append(node);
  }

  function undo() {
    if (first) first = preview = null;
    else drawings.pop();
    sync();
    paint();
  }

  button('pan', 'Pan', () => choose('pan'));
  button('in', 'Zoom in', () => zoom(0.7));
  button('out', 'Zoom out', () => zoom(1.4));
  button('fit', 'Fit', () => {
    size = start = 0;
    chart.redraw();
  });
  button('latest', 'Latest', () => {
    start = Math.max(0, total - (size || total));
    chart.redraw();
  });
  button('level', 'Level', () => choose('level'));
  button('trend', 'Trend line', () => choose('trend'));
  button('undo', 'Undo drawing', undo);
  buttons.pan.title = 'Drag to pan. Use the wheel to zoom, or Shift+wheel to scroll.';
  buttons.trend.title = 'Select two points. Press Escape to cancel.';
  buttons.latest.title = 'Jump to the latest observation at the current zoom';
  toolbar.append(status);
  sync();

  function point(event) {
    if (!coords || !total) return null;
    const rect = surface.getBoundingClientRect();
    const px = (event.clientX - rect.left) * coords.width / rect.width;
    const py = (event.clientY - rect.top) * coords.height / rect.height;
    const { left, right, top, bottom, value } = coords;
    if (px < left || px > right || py < top || py > bottom) return null;
    const [a, b] = bounds();
    // Chart renderers use equally spaced observations. Compare the two
    // nearest bar centres so the drawing snaps correctly on both chart styles.
    const gap = b - a > 1 ? (coords.x(b - 1) - coords.x(a)) / (b - a - 1) : 1;
    const index = Math.max(a, Math.min(b - 1, a + Math.round((px - coords.x(a)) / (gap || 1))));
    return { key: coords.keys?.[index] ?? index, value: value(py) };
  }

  function indexAt(key) {
    const keys = coords.keys;
    if (!keys) return key < total ? key : null;
    if (key < keys[0] || key > keys.at(-1)) return null;
    let low = 0;
    let high = keys.length - 1;
    while (low < high) {
      const mid = Math.floor((low + high) / 2);
      if (keys[mid] < key) low = mid + 1;
      else high = mid;
    }
    if (keys[low] === key || low === 0) return low;
    return low - 1 + (key - keys[low - 1]) / (keys[low] - keys[low - 1]);
  }

  function paint() {
    overlay.replaceChildren();
    if (!coords || !total) return;
    const { width, height, x, y, left, right, top, bottom } = coords;
    overlay.setAttribute('viewBox', `0 0 ${width} ${height}`);
    const frame = surface.getBoundingClientRect();
    const parent = surface.parentElement;
    const container = parent.getBoundingClientRect();
    overlay.style.left = (frame.left - container.left - parent.clientLeft) + 'px';
    overlay.style.top = (frame.top - container.top - parent.clientTop) + 'px';
    overlay.style.width = surface.clientWidth + 'px';
    overlay.style.height = surface.clientHeight + 'px';
    // Clip to the plot, leaving the price and time scales unobstructed.
    const clip = document.createElementNS(svgNS, 'svg');
    for (const [key, value] of Object.entries({
      x: left, y: top, width: right - left, height: bottom - top,
      viewBox: `${left} ${top} ${right - left} ${bottom - top}`,
    })) clip.setAttribute(key, value);
    overlay.append(clip);
    const pending = first && preview ? [{ a: first, b: preview }] : [];
    for (const { a, b } of [...drawings, ...pending]) {
      const from = b ? indexAt(a.key) : null;
      const to = b ? indexAt(b.key) : null;
      if (b && (from == null || to == null)) continue;
      const line = document.createElementNS(svgNS, 'line');
      for (const [key, value] of Object.entries({
        x1: b ? x(from) : left, y1: y(a.value),
        x2: b ? x(to) : right, y2: y(b ? b.value : a.value),
      })) line.setAttribute(key, value);
      clip.append(line);
    }
  }

  surface.addEventListener('wheel', (event) => {
    if (!coords || !total || event.ctrlKey || event.metaKey) return;
    event.preventDefault();
    if (Math.abs(event.deltaX) > Math.abs(event.deltaY) || event.shiftKey) {
      pan(Math.sign(event.deltaX || event.deltaY) * Math.max(1, Math.round((bounds()[1] - start) / 14)));
    } else {
      const offset = event.clientX - surface.getBoundingClientRect().left;
      const anchor = Math.max(0, Math.min(1, (offset - coords.left) / (coords.right - coords.left)));
      zoom(event.deltaY < 0 ? 0.8 : 1.25, anchor);
    }
  }, { passive: false });

  surface.addEventListener('pointerdown', (event) => {
    if (event.button !== 0 || !event.isPrimary) return;
    suppressClick = false;
    if (!point(event) || tool !== 'pan') return;
    const [left, right] = bounds();
    drag = { id: event.pointerId, x: event.clientX, left, count: right - left };
  }, true);
  surface.addEventListener('pointermove', (event) => {
    if (tool === 'trend' && first) {
      preview = point(event);
      paint();
    }
    if (drag?.id !== event.pointerId) return;
    const dx = event.clientX - drag.x;
    if (!suppressClick && Math.abs(dx) < 5) return;
    if (!suppressClick) surface.setPointerCapture(event.pointerId);
    suppressClick = true;
    event.stopImmediatePropagation();
    const next = drag.left - Math.round(dx * drag.count / (coords.right - coords.left));
    if (next !== start) {
      start = next;
      chart.redraw();
    }
  }, true);
  for (const event of ['pointerup', 'pointercancel', 'lostpointercapture']) {
    surface.addEventListener(event, () => { drag = null; });
  }
  surface.addEventListener('pointerleave', () => {
    if (!suppressClick) drag = null;
    if (preview) {
      preview = null;
      paint();
    }
  });
  surface.addEventListener('click', (event) => {
    if (suppressClick || tool !== 'pan') event.stopImmediatePropagation();
    if (suppressClick || tool === 'pan') return;
    const p = point(event);
    if (!p) return;
    if (tool === 'level') drawings.push({ a: p });
    else if (first) {
      drawings.push({ a: first, b: p });
      first = preview = null;
    } else first = p;
    sync();
    paint();
  }, true);
  surface.addEventListener('keydown', (event) => {
    const action = {
      ArrowLeft: () => pan(-Math.max(1, Math.round((bounds()[1] - start) / 10))),
      ArrowRight: () => pan(Math.max(1, Math.round((bounds()[1] - start) / 10))),
      '+': () => zoom(0.7), '-': () => zoom(1.4),
      Home: () => { start = 0; chart.redraw(); },
      End: () => buttons.latest.click(),
      Escape: () => choose('pan'), Delete: undo,
    }[event.key];
    if (action) {
      event.preventDefault();
      action();
    }
  });
  charts.set(surface, chart);
  return chart;
}

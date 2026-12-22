// Bounded, flat, price/time-anchored script geometry. No DOM, extra series or autoscale data.
// Shared by the worker and the page's untrusted-result boundary.
export const DRAW_LIMITS = Object.freeze({ objects: 512, rows: 24, columns: 8, text: 40 });
const styles = ['solid', 'dashed', 'dotted'];
const corners = ['topRight', 'topLeft', 'bottomRight', 'bottomLeft'];
const text = (v) => typeof v === 'string' ? v.slice(0, DRAW_LIMITS.text) : typeof v === 'number' ? String(v).slice(0, DRAW_LIMITS.text) : '';
const bounded = (v, lo, hi, def) => typeof v === 'number' && Number.isFinite(v) ? Math.max(lo, Math.min(hi, v)) : def;
const pick = (v, values, def) => values.includes(v) ? v : def;
const index = (i, n) => Number.isInteger(i) && i >= 0 && i < n;
const price = (v) => typeof v === 'number' && Number.isFinite(v);

export function cleanDrawing(v, n, color) {
  if (!v || typeof v !== 'object') return null;
  const type = v.type;
  if (type === 'table') {
    if (!Array.isArray(v.rows) || !v.rows.length || v.rows.length > DRAW_LIMITS.rows) return null;
    if (v.rows.some((r) => !Array.isArray(r) || r.length > DRAW_LIMITS.columns)) return null;
    if (!v.rows.some((r) => r.length)) return null; // The renderer cannot paint a table with no cells.
    return { type, rows: v.rows.map((r) => r.map(text)), position: pick(v.position, corners, 'topRight'),
      fontSize: bounded(v.fontSize, 8, 24, 10), color: color(v.color, null), background: color(v.background, null) };
  }
  if (!index(v.i1, n)) return null;
  const base = { type, i1: v.i1, color: color(v.color, '#4FA3F7') };
  if (type === 'text') {
    if (!price(v.p1) || !text(v.text)) return null;
    return { ...base, p1: v.p1, text: text(v.text), fontSize: bounded(v.fontSize, 8, 24, 10),
      position: pick(v.position, ['right', 'below', 'above'], 'right'), align: pick(v.align, ['left', 'right', 'center'], 'left'),
      ...(v.avoidOverlap === true ? { avoidOverlap: true } : {}) };
  }
  const stroke = { width: bounded(v.width, 1, 4, 1), style: pick(v.style, styles, 'solid') };
  if (type === 'vline') {
    const caption = text(v.text);
    return { ...base, ...stroke, text: caption, ...(caption && v.avoidOverlap === true ? { avoidOverlap: true } : {}) };
  }
  if (!index(v.i2, n) || !price(v.p1) || !price(v.p2)) return null;
  if (type === 'line') return { ...base, ...stroke, i2: v.i2, p1: v.p1, p2: v.p2 };
  if (type === 'box' && v.i1 <= v.i2) return { ...base, i2: v.i2, p1: Math.max(v.p1, v.p2), p2: Math.min(v.p1, v.p2),
    opacity: bounded(v.opacity, 0, 100, 15), borderWidth: bounded(v.borderWidth, 0, 4, 1) };
  return null;
}

export function createDrawingApi(n, items, color, suppressed = false) {
  const add = (v) => {
    if (suppressed) return;
    const item = cleanDrawing(v, n, color);
    if (!item) return;
    if (items.length >= DRAW_LIMITS.objects) throw new Error(`draw: at most ${DRAW_LIMITS.objects} drawing objects`);
    if (item.type === 'table' && items.some((x) => x.type === 'table')) throw new Error('draw.table(): at most one table');
    items.push(item);
  };
  return Object.freeze({
    line: (i1, p1, i2, p2, o = {}) => add({ ...o, type: 'line', i1, p1, i2, p2 }),
    box: (i1, p1, i2, p2, o = {}) => add({ ...o, type: 'box', i1, p1, i2, p2 }),
    text: (i1, p1, o = {}) => add({ ...o, type: 'text', i1, p1 }),
    vline: (i1, o = {}) => add({ ...o, type: 'vline', i1 }),
    table(rows, o = {}) {
      if (!suppressed && (!Array.isArray(rows) || rows.length > DRAW_LIMITS.rows || rows.some((r) => !Array.isArray(r) || r.length > DRAW_LIMITS.columns))) {
        throw new Error(`draw.table(): at most ${DRAW_LIMITS.rows} rows of ${DRAW_LIMITS.columns} cells`);
      }
      add({ ...o, type: 'table', rows });
    },
  });
}

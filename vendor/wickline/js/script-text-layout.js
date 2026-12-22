// CSS/media-pixel layout only. No chart, DOM, price/clock transforms, persistent pixel cache or
// text elision. The caller supplies bounds measured with the same Canvas font/align/baseline used
// to paint. Stable input order breaks ties; a full-pane search follows the preferred local search.
export const TEXT_LAYOUT_GAP = 2;
export const TEXT_LOCAL_SEARCH = 96;
const EPS = 1e-7;
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
function unplaced(label, status, reason) {
  const { x, y, bounds, ...identity } = label;
  return { ...identity, status, ...(reason ? { reason } : {}), ...(bounds ? { preferred: { x, y, bounds } } : {}) };
}
export const intersectsText = (a, b, gap = 0) => a.left < b.right + gap - EPS && a.right > b.left - gap + EPS && a.top < b.bottom + gap - EPS && a.bottom > b.top - gap + EPS;
export { measureTextBounds } from './script-text-metrics.js';

// Find the nearest free left edge on ONE baseline. Obstacles are sorted once by left edge,
// so their forbidden left-edge intervals can be swept without sorting for every candidate row.
function horizontal(bounds, top, desired, lo, hi, obstacles, preferLeft, gap) {
  if (lo > hi + EPS) return null;
  const w = bounds.right - bounds.left, h = bounds.bottom - bounds.top;
  let cursor = lo, best = null;
  const offer = (a, b) => {
    if (a > b + EPS) return;
    const x = clamp(desired, a, b);
    if (best === null || Math.abs(x - desired) < Math.abs(best - desired) - EPS ||
      (Math.abs(Math.abs(x - desired) - Math.abs(best - desired)) < EPS && (preferLeft ? x < best : x > best))) best = x;
  };
  for (const b of obstacles) {
    if (b.bottom + gap <= top + EPS || b.top - gap >= top + h - EPS) continue;
    const start = b.left - gap - w, end = b.right + gap;
    if (end < cursor - EPS) continue;
    if (start > hi + EPS) break;
    if (start >= cursor - EPS) offer(cursor, Math.min(hi, start));
    cursor = Math.max(cursor, end);
    if (cursor > hi + EPS) break;
  }
  offer(cursor, hi);
  return best;
}

/**
 * labels: [{id, x, y, anchorX, anchorY, position, align, bounds, ...identityMetadata}].
 * Returns one record per label. `overflow` records have NO paint position: never paint colliding
 * text as a fallback. The host must expose their complete identity in an accessible overflow list.
 * Off-screen real anchors are `offscreen`, not overflow, even if a displaced name could fit.
 * Greedy full-pane free-slot search is deterministic, not a claim of optimal rectangle packing.
 */
export function layoutScriptText(labels, { width, height, obstacles = [], gap = TEXT_LAYOUT_GAP } = {}) {
  const occupied = obstacles.map((b) => ({ ...b })).sort((a, b) => a.left - b.left || a.top - b.top);
  const results = [];
  for (const label of labels) {
    const { bounds: b, anchorX, anchorY } = label;
    if (!(Number.isFinite(anchorX) && Number.isFinite(anchorY) && anchorX >= 0 && anchorX < width && anchorY >= 0 && anchorY < height)) {
      results.push(unplaced(label, 'offscreen')); continue;
    }
    const w = b.right - b.left, h = b.bottom - b.top;
    const minY = label.position === 'below' ? Math.max(0, b.top, anchorY + gap) : 0;
    const maxY = label.position === 'above' ? Math.min(b.top, height - h, anchorY - gap - h) : height - h;
    if (w > width || h > height || minY > maxY + EPS) {
      results.push(unplaced(label, 'overflow', w > width || h > height ? 'text-larger-than-pane' : 'no-room-on-required-side')); continue;
    }
    const firstY = clamp(b.top, minY, maxY);
    const rows = [...new Set([firstY, minY, maxY, ...occupied.flatMap((r) => [r.bottom + gap, r.top - gap - h])])]
      .filter((y) => y >= minY - EPS && y <= maxY + EPS)
      .sort((a, c) => Math.abs(a - b.top) - Math.abs(c - b.top) || (label.position === 'above' ? a - c : c - a));
    let slot = null;
    // Local baseline, then local rows; only then expand the same search to the whole pane.
    for (const local of [true, false]) {
      const lo = local ? Math.max(0, b.left - TEXT_LOCAL_SEARCH) : 0;
      const hi = local ? Math.min(width - w, b.left + TEXT_LOCAL_SEARCH) : width - w;
      for (const top of rows) {
        if (local && Math.abs(top - b.top) > TEXT_LOCAL_SEARCH) continue;
        const left = horizontal(b, top, b.left, lo, hi, occupied, label.align === 'right', gap);
        if (left !== null) { slot = { left, right: left + w, top, bottom: top + h }; break; }
      }
      if (slot) break;
    }
    if (!slot) { results.push(unplaced(label, 'overflow', 'no-free-slot')); continue; }
    const dx = slot.left - b.left, dy = slot.top - b.top;
    const moved = Math.hypot(dx, dy) > 3;
    const end = { x: clamp(anchorX, slot.left, slot.right), y: clamp(anchorY, slot.top, slot.bottom) };
    results.push({ ...label, bounds: slot, x: label.x + dx, y: label.y + dy, dx, dy, status: 'placed',
      leader: moved ? { from: { x: anchorX, y: anchorY }, to: end } : null });
    // Keep the sweep order stable, including geometrically identical labels with different names.
    let at = occupied.findIndex((r) => r.left > slot.left || (r.left === slot.left && r.top > slot.top));
    if (at < 0) at = occupied.length;
    occupied.splice(at, 0, slot);
  }
  return results;
}

/** Clip a thin leader against every text/table/UI rectangle so it cannot overprint other names.
 * The discontinuities are intentional; the price line itself is never extended or altered.
 */
export function textLeaderSegments(leader, obstacles, pad = 1) {
  const { from: a, to: b } = leader;
  const dx = b.x - a.x, dy = b.y - a.y;
  const cuts = [];
  for (const r of obstacles) {
    let lo = 0, hi = 1;
    for (const [p, d, min, max] of [[a.x, dx, r.left - pad, r.right + pad], [a.y, dy, r.top - pad, r.bottom + pad]]) {
      if (Math.abs(d) < EPS) { if (p < min || p > max) { hi = -1; break; } }
      else {
        const t1 = (min - p) / d, t2 = (max - p) / d;
        lo = Math.max(lo, Math.min(t1, t2)); hi = Math.min(hi, Math.max(t1, t2));
      }
    }
    if (hi >= lo) cuts.push([lo, hi]);
  }
  cuts.sort((a, b) => a[0] - b[0]);
  const parts = [];
  let cursor = 0;
  const add = (lo, hi) => { if (hi - lo > EPS) parts.push({ from: { x: a.x + dx * lo, y: a.y + dy * lo }, to: { x: a.x + dx * hi, y: a.y + dy * hi } }); };
  for (const [lo, hi] of cuts) { add(cursor, lo); cursor = Math.max(cursor, hi); }
  add(cursor, 1);
  return parts;
}

// Per-alert display preferences. These never participate in the alert's crossing condition.
// Old alerts without a `line` field retain the original visible orange dashed line.
export const ALERT_LINE_DEFAULT = Object.freeze({ visible: true, color: '#FF9800', style: 'dashed' });
export const ALERT_LINE_STYLES = Object.freeze(['solid', 'dashed', 'dotted']);
export const ALERT_LINE_ID_PREFIX = 'wickline-alert:';

export function alertLineStyle(value) {
  return {
    visible: value?.visible !== false,
    color: typeof value?.color === 'string' && /^#[0-9a-f]{6}$/i.test(value.color)
      ? value.color.toUpperCase() : ALERT_LINE_DEFAULT.color,
    style: ALERT_LINE_STYLES.includes(value?.style) ? value.style : ALERT_LINE_DEFAULT.style,
  };
}

/** Read-only hit test in CSS pane coordinates; prefer a native LWC object id when available. */
export function alertAtCoordinate(alerts, symbol, y, coordinateOf, tolerance = 6, preferredId = null) {
  if (!Number.isFinite(y) || !Number.isFinite(tolerance) || tolerance < 0) return null;
  let hit = null, distance = tolerance;
  for (const a of alerts) {
    if (!a?.active || a.symbol !== symbol || !alertLineStyle(a.line).visible) continue;
    const cy = coordinateOf(a.price);
    if (!Number.isFinite(cy)) continue;
    const delta = Math.abs(cy - y);
    if (delta > tolerance) continue;
    if (a.id === preferredId) return a;
    // Equal-distance ties follow the last-rendered (topmost) alert line.
    if (delta <= distance) { hit = a; distance = delta; }
  }
  return hit;
}

// Anchored VWAP settings. Pure functions: defaults and cleaning of saved values, like fib.js.
export const AVWAP_DEFAULTS = { multiples: [], color: '#4FA3F7', fill: true };

const isColor = (c) => typeof c === 'string' && /^#[0-9a-f]{6}$/i.test(c);

/** Complete, safe settings for a saved AVWAP. Missing or junk values fall back to the default. */
export function avwapOf(d) {
  const saved = d?.avwap && typeof d.avwap === 'object' ? d.avwap : {};
  const multiples = Array.isArray(saved.multiples)
    ? [...new Set(saved.multiples.filter((m) => m === 1 || m === 2 || m === 3))].sort((a, b) => a - b)
    : [];
  return {
    multiples,
    color: isColor(saved.color) ? saved.color : AVWAP_DEFAULTS.color,
    fill: typeof saved.fill === 'boolean' ? saved.fill : AVWAP_DEFAULTS.fill,
  };
}

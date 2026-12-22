// Conservatively detect the UTC binding before packing or allocating a per-bar series.
// Comments/strings may opt in too; escaped identifiers and direct eval must not miss it.
export function usesUtcTime(code) {
  const identifiers = code.replace(/\\u(?:\{([\da-f]{1,6})\}|([\da-f]{4}))/gi, (escape, braced, short) => {
    const point = parseInt(braced || short, 16);
    return point <= 0x10ffff ? String.fromCodePoint(point) : escape;
  });
  return /\b(?:time_utc|eval)\b/.test(identifiers);
}

/** Canvas text bounds for script drawings, in CSS/media pixels.
 * Reads actual ink metrics, including signed overhangs and baseline-dependent ascent/descent, and
 * also reserves the advance (spaces must not let adjacent cells or names run together).
 * Width-only Canvas implementations get a conservative font-sized fallback, never a zero box.
 * The caller has already set ctx.font, ctx.textAlign and ctx.textBaseline.
 */
export function measureTextBounds(ctx, text, x, y, fontSize) {
  const m = ctx.measureText(text);
  const advance = Number.isFinite(m.width) ? Math.max(0, m.width) : text.length * fontSize;
  const left = ctx.textAlign === 'right' ? -advance : ctx.textAlign === 'center' ? -advance / 2 : 0;
  const right = left + advance;
  const ink = Number.isFinite(m.actualBoundingBoxLeft) && Number.isFinite(m.actualBoundingBoxRight);
  const vertical = Number.isFinite(m.actualBoundingBoxAscent) && Number.isFinite(m.actualBoundingBoxDescent) && m.actualBoundingBoxAscent + m.actualBoundingBoxDescent > 0;
  const top = ctx.textBaseline === 'top' ? 0 : ctx.textBaseline === 'bottom' ? -fontSize : -fontSize / 2;
  return {
    left: x + Math.min(left, ink ? -m.actualBoundingBoxLeft : left),
    right: x + Math.max(right, ink ? m.actualBoundingBoxRight : right),
    top: y + (vertical ? -m.actualBoundingBoxAscent : top),
    bottom: y + (vertical ? m.actualBoundingBoxDescent : top + fontSize),
  };
}

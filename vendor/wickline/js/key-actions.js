// What a keypress means for the drawings, decided apart from the page so it can be tested (app.js acts on it).
// `modalOpen`: any dialog (search, indicators, alert, appearance, Settings) is open; `typing`: focus is in a text box.

/**
 * @param {{key:string, ctrlKey?:boolean, metaKey?:boolean, shiftKey?:boolean, altKey?:boolean}} e
 * @param {{modalOpen?:boolean, typing?:boolean, settingsOpen?:boolean}} ctx
 * @returns {'closeSettings'|'delete'|'duplicate'|'undo'|'redo'|null} null: not a drawing key here
 */
export function drawingKeyAction(e, { modalOpen = false, typing = false, settingsOpen = false } = {}) {
  if (e.key === 'Escape') return settingsOpen ? 'closeSettings' : null;
  if (typing || modalOpen || typeof e.key !== 'string') return null;
  if (e.key === 'Delete' || e.key === 'Backspace') return 'delete';
  const mod = (e.ctrlKey || e.metaKey) && !e.altKey;
  if (!mod) return null;
  const k = e.key.toLowerCase();
  if (k === 'd' && !e.shiftKey) return 'duplicate';
  if (k === 'z') return e.shiftKey ? 'redo' : 'undo';
  if (k === 'y' && !e.shiftKey) return 'redo';
  return null;
}

// After an import replaced the saved setups (js/setups.js), the page reloads. Until it is gone, its
// old state must not be saved over the imported keys: the workspace saver's 150 ms timer, a
// beforeunload handler or a late event could still fire. Every localStorage writer checks
// writeBlocked(key) first (util.js store, drawings.js, scripts.js, i18n.js, app.js's workspace).
// No imports, so any module can use it without an import cycle.

let blocked = null;

/** From now on, writes to keys for which test(key) is true are dropped. key: the full localStorage key. */
export function blockWrites(test) {
  blocked = test;
}

/** True when writing this full localStorage key ('wickline.workspace') must be skipped. */
export const writeBlocked = (key) => !!blocked && blocked(String(key));

// notify(key, text): a script asks for an in-app toast (never an OS, network or trading alert).
// Shared by the worker, the page's result check, the chart and the app's toasts.
export const NOTICE_LIMITS = Object.freeze({ perRun: 20, key: 80, text: 200 });
// Per script, across every chart it runs on: at most `perWindow` toasts in `windowMs`.
export const NOTICE_RATE = Object.freeze({ perWindow: 3, windowMs: 60_000 });

export function cleanNotices(items) {
  return (Array.isArray(items) ? items.slice(0, NOTICE_LIMITS.perRun) : [])
    .filter((v) => v && typeof v.key === 'string' && v.key.length && typeof v.text === 'string')
    .map((v) => ({ key: v.key.slice(0, NOTICE_LIMITS.key), text: v.text.slice(0, NOTICE_LIMITS.text) }));
}

// No initial/restart/configuration/history/replay notification storm. The caller includes symbol,
// timeframe, script source, settings and data generation in scope. Only subsequent live results emit.
export function collectScriptNotices(previous, scope, time, notices, muted = false) {
  const same = previous?.scope === scope;
  const seen = same ? new Set(previous.seen) : new Set();
  const pending = [];
  for (const notice of cleanNotices(notices)) {
    const key = `${time}|${notice.key}`;
    if (same && !muted && !seen.has(key)) pending.push(notice);
    seen.add(key);
  }
  while (seen.size > 256) seen.delete(seen.values().next().value);
  return { scope, seen, pending };
}

/** The toast: which script sent it, on which symbol, and how many more notices it stands for. */
export const noticeMessage = (t, { script, ticker, text, more }) =>
  t(more ? 'scr.noticeMore' : 'scr.notice', { script, ticker, text, n: more });

/**
 * A per-script toast budget. `allow(script, count)` is asked once per run that has new notices
 * (`count` of them, shown as one toast). Returns { show, more }: `more` counts the notices this
 * toast stands for beyond its own text, including those held back since the script's last toast.
 */
export function createNoticeLimiter({ perWindow, windowMs } = NOTICE_RATE, now = () => Date.now()) {
  const scripts = new Map(); // script → { sent: [times], held }
  return function allow(script, count = 1) {
    const at = now();
    let s = scripts.get(script);
    if (s) scripts.delete(script); // re-insert: least recently used first
    else s = { sent: [], held: 0 };
    s.sent = s.sent.filter((t) => at - t < windowMs);
    let result;
    if (s.sent.length < perWindow) {
      s.sent.push(at);
      result = { show: true, more: s.held + count - 1 };
      s.held = 0;
    } else {
      s.held += count;
      result = { show: false, more: 0 };
    }
    scripts.set(script, s);
    while (scripts.size > 200) scripts.delete(scripts.keys().next().value);
    return result;
  };
}

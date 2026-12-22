// The Wickline version a script needs. A script declares it with
// `indicator('Name', { requires: '0.1.24' })` (or strategy). A build older than that stops before the
// script runs and says which version it needs, instead of failing on an API it doesn't have.
// Shared by the worker, the page's result check and the community check.

/** The first release that has each script API newer than the original set. */
export const API_VERSIONS = Object.freeze({ draw: '0.1.24' });

const VERSION = /^(\d{1,4})\.(\d{1,4})\.(\d{1,4})$/;

/** 'x.y.z' (up to four digits each), or null. */
export const cleanVersion = (v) => (typeof v === 'string' && VERSION.test(v.trim()) ? v.trim() : null);

/** <0, 0 or >0, like a sort comparator. Both must be clean versions. */
export function compareVersions(a, b) {
  const x = VERSION.exec(a).slice(1).map(Number), y = VERSION.exec(b).slice(1).map(Number);
  for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] - y[i];
  return 0;
}

/** True when `current` is known and older than `required`. An unknown version never blocks a script. */
export const tooOld = (current, required) => !!cleanVersion(current) && !!cleanVersion(required)
  && compareVersions(cleanVersion(current), cleanVersion(required)) < 0;

/**
 * The newest API version a script's source uses (null if it only uses the original API), with the
 * API's name. A text check, so a mention in a comment or string counts too: that only asks for a
 * `requires` the script can declare anyway.
 */
export function neededVersion(code) {
  let best = null;
  for (const [api, version] of Object.entries(API_VERSIONS)) {
    if (!new RegExp(`(^|[^\\w.$])${api}\\s*\\.`).test(String(code ?? ''))) continue;
    if (!best || compareVersions(version, best.version) > 0) best = { api, version };
  }
  return best;
}

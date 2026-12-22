// Settings panel for anchored VWAP deviation bands. Mirrors fib-panel.js.
import { t } from './i18n.js';
import { AVWAP_DEFAULTS, avwapOf } from './avwap-settings.js';

const panel = { el: null, id: null, cfg: null, onChange: null, onReset: null };

function render() {
  const c = panel.cfg;
  panel.el.innerHTML = `
    <div class="pop-title">${t('draw.tool.avwap')}</div>
    <div class="pop-section">${t('avwap.bands')}</div>
    ${[1, 2, 3].map((k) => `<label class="pop-field"><span>${t(`avwap.sigma${k}`)}</span>
      <input type="checkbox" data-avwap="${k}"${c.multiples.includes(k) ? ' checked' : ''}></label>`).join('')}
    <div class="pop-section"></div>
    <label class="pop-field"><span>${t('avwap.bandColor')}</span>
      <input type="color" data-avwap="color" value="${c.color}"></label>
    <label class="pop-field"><span>${t('avwap.fill')}</span>
      <input type="checkbox" data-avwap="fill"${c.fill ? ' checked' : ''}></label>
    <div class="pop-actions">
      <button class="btn-ghost" data-avwap="reset">${t('common.reset')}</button>
      <button class="btn-primary" data-avwap="done">${t('common.done')}</button>
    </div>`;
}

function commit(patch) {
  panel.cfg = avwapOf({ avwap: { ...panel.cfg, ...patch } });
  panel.onChange?.(panel.cfg);
}

function ensurePanel() {
  if (panel.el) return;
  const el = document.createElement('div');
  el.className = 'popover avwap-panel';
  el.hidden = true;
  document.body.append(el);
  panel.el = el;
  el.addEventListener('input', (e) => {
    if (e.target.dataset.avwap === 'color') commit({ color: e.target.value });
  });
  el.addEventListener('change', (e) => {
    const key = e.target.dataset.avwap;
    if (key === 'color') return;
    if (key === 'fill') commit({ fill: e.target.checked });
    else if (key) {
      const k = Number(key);
      const next = e.target.checked ? [...panel.cfg.multiples, k] : panel.cfg.multiples.filter((m) => m !== k);
      commit({ multiples: next });
    }
  });
  el.addEventListener('click', (e) => {
    const what = e.target.closest('button[data-avwap]')?.dataset.avwap;
    if (what === 'done') closeAvwapPanel();
    else if (what === 'reset') { panel.cfg = { ...AVWAP_DEFAULTS }; panel.onReset?.(); render(); }
  });
  el.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeAvwapPanel(); e.stopPropagation(); });
  document.addEventListener('mousedown', (e) => {
    if (!el.hidden && !el.contains(e.target) && !e.target.closest('[data-db="avwap"]')) closeAvwapPanel();
  });
}

export function openAvwapPanel(anchor, drawing, { onChange, onReset }) {
  ensurePanel();
  panel.id = drawing.id;
  panel.cfg = avwapOf(drawing);
  panel.onChange = onChange;
  panel.onReset = onReset;
  render();
  const { el } = panel;
  el.hidden = false;
  const r = anchor.getBoundingClientRect();
  el.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - el.offsetWidth - 12))}px`;
  el.style.top = `${Math.max(8, Math.min(r.bottom + 6, window.innerHeight - el.offsetHeight - 12))}px`;
}

export function closeAvwapPanel() {
  if (panel.el) panel.el.hidden = true;
  panel.id = null; panel.onChange = null; panel.onReset = null;
}

export const avwapPanelId = () => (panel.el && !panel.el.hidden ? panel.id : null);

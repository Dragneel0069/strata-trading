// The settings panel of a fixed-range volume profile: placement, width, what to label and the
// histogram's colors. It only shows and edits; the defaults and the cleaning of saved values live
// in volume-profile.js, and chart-view.js stores the result in `d.vp`.

import { t } from './i18n.js';
import { VP_DEFAULTS, vpOf } from './volume-profile.js';

const panel = { el: null, id: null, cfg: null, onChange: null, onReset: null };

const field = (label, input) => `<label class="pop-field"><span>${label}</span>${input}</label>`;
const check = (key, on) => `<input type="checkbox" data-vp="${key}"${on ? ' checked' : ''}>`;
const color = (key, value) => `<input type="color" data-vp="${key}" value="${value}">`;
const toggleColor = (label, key, on, colorKey, c) => `<label class="pop-field"><span>${label}</span><span class="vp-line">${check(key, on)}${color(colorKey, c)}</span></label>`;
const number = (key, min, max) => `<input type="number" data-vp="${key}" min="${min}" max="${max}" step="1">`;
const select = (key, options, current) => `<select data-vp="${key}">${
  options.map(([v, label]) => `<option value="${v}"${v === current ? ' selected' : ''}>${label}</option>`).join('')}</select>`;

function render() {
  const c = panel.cfg;
  panel.el.innerHTML = `
    <div class="pop-title">${t('draw.tool.vprofile')}</div>
    ${field(t('vp.placement'), select('placement', [['left', t('vp.left')], ['right', t('vp.right')]], c.placement))}
    ${field(t('vp.width'), number('width', 1, 100))}
    ${field(t('vp.rowLayout'), select('rowMode', [['rows', t('vp.numberOfRows')], ['ticks', t('vp.ticksPerRow')]], c.rowMode))}
    ${c.rowMode === 'rows' ? field(t('vp.numberOfRows'), number('rows', 1, 500)) : ''}
    ${c.rowMode === 'ticks' ? field(t('vp.ticksPerRow'), number('ticks', 1, 500)) : ''}
    ${field(t('vp.volume'), select('volume', [['updown', t('vp.upDown')], ['total', t('vp.total')]], c.volume))}
    ${field(t('vp.distribution'), select('distribution', [['uniform', t('vp.uniform')], ['normal', t('vp.normal')]], c.distribution))}
    ${field(t('vp.valueAreaVolume'), number('vaPercent', 1, 100))}
    <div class="pop-section"></div>
    ${field(t('vp.upVolume'), color('up', c.up))}
    ${field(t('vp.downVolume'), color('down', c.down))}
    ${field(t('vp.vaUp'), color('vaUp', c.vaUp))}
    ${field(t('vp.vaDown'), color('vaDown', c.vaDown))}
    <div class="pop-section"></div>
    ${toggleColor(t('draw.vp.vah'), 'vah', c.vah, 'vahColor', c.vahColor)}
    ${toggleColor(t('draw.vp.val'), 'val', c.val, 'valColor', c.valColor)}
    ${toggleColor(t('draw.vp.poc'), 'poc', c.poc, 'pocColor', c.pocColor)}
    <div class="pop-section"></div>
    ${field(t('vp.box'), color('box', c.box))}
    <div class="pop-actions">
      <button class="btn-ghost" data-vp="reset">${t('common.reset')}</button>
      <button class="btn-primary" data-vp="done">${t('common.done')}</button>
    </div>`;
  panel.el.querySelector('[data-vp="width"]').value = String(c.width);
  if (c.rowMode === 'rows') panel.el.querySelector('[data-vp="rows"]').value = String(c.rows);
  else panel.el.querySelector('[data-vp="ticks"]').value = String(c.ticks);
  panel.el.querySelector('[data-vp="vaPercent"]').value = String(c.vaPercent);
}

function commit(patch) {
  panel.cfg = vpOf({ vp: { ...panel.cfg, ...patch } });
  panel.onChange?.(panel.cfg);
}

function ensurePanel() {
  if (panel.el) return;
  const el = document.createElement('div');
  el.className = 'popover vp-panel';
  el.hidden = true;
  document.body.append(el);
  panel.el = el;

  el.addEventListener('input', (e) => {
    const key = e.target.dataset.vp;
    if (e.target.type === 'color') commit({ [key]: e.target.value });
  });
  el.addEventListener('change', (e) => {
    const key = e.target.dataset.vp;
    if (!key || e.target.type === 'color') return;
    if (key === 'width' || key === 'rows' || key === 'ticks' || key === 'vaPercent') {
      const input = e.target;
      const min = Number(input.min) || 1, max = Number(input.max) || 500;
      if (input.value !== '' && Number.isFinite(Number(input.value))) commit({ [key]: Number(input.value) });
      else input.value = String(panel.cfg[key]);
      if (Number(input.value) < min || Number(input.value) > max) input.value = String(panel.cfg[key]);
    } else if (key === 'placement' || key === 'volume' || key === 'distribution') commit({ [key]: e.target.value });
    else if (key === 'rowMode') { commit({ rowMode: e.target.value }); render(); }
    else commit({ [key]: e.target.checked });
  });
  el.addEventListener('click', (e) => {
    const what = e.target.closest('button[data-vp]')?.dataset.vp;
    if (what === 'done') closeVpPanel();
    else if (what === 'reset') {
      panel.cfg = { ...VP_DEFAULTS };
      panel.onReset?.();
      render();
    }
  });
  el.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeVpPanel();
    e.stopPropagation();
  });
  document.addEventListener('mousedown', (e) => {
    if (!el.hidden && !el.contains(e.target) && !e.target.closest('[data-db="fib"]')) closeVpPanel();
  });
}

/** Opens the panel under `anchor` for a volume profile. onChange(cfg) gets every edit. */
export function openVpPanel(anchor, drawing, { onChange, onReset }) {
  ensurePanel();
  panel.id = drawing.id;
  panel.cfg = vpOf(drawing);
  panel.onChange = onChange;
  panel.onReset = onReset;
  render();
  const { el } = panel;
  el.hidden = false;
  const r = anchor.getBoundingClientRect();
  el.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - el.offsetWidth - 12))}px`;
  el.style.top = `${Math.max(8, Math.min(r.bottom + 6, window.innerHeight - el.offsetHeight - 12))}px`;
}

export function closeVpPanel() {
  if (panel.el) panel.el.hidden = true;
  panel.id = null;
  panel.onChange = null;
  panel.onReset = null;
}

export const vpPanelId = () => (panel.el && !panel.el.hidden ? panel.id : null);

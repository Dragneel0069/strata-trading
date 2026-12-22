// Generic indicator settings fields. The chart owns reruns and persistence; this module only
// lays out declared inputs and reads an edit. Script metadata must already be sanitized, but
// every string is still escaped here (including labels, tooltips, options and saved values).
import { esc } from './util.js';

const HEX_COLOR = /^#[0-9a-f]{6}$/i;
const CLOCK_TIME = /^(?:[01]\d|2[0-3]):[0-5]\d$/;
const TEXT_LIMIT = 1000;

/** Group/row ids are local to a section; first declaration determines the display order. */
export function settingsLayout(params = []) {
  const buildSections = (list) => {
    const sections = [];
    const groups = new Map();
    for (const p of list) {
      const group = p.group || '';
      let section = groups.get(group);
      if (!section) {
        section = { group, rows: [], inlineRows: new Map() };
        groups.set(group, section);
        sections.push(section);
      }
      let row = p.inline ? section.inlineRows.get(p.inline) : null;
      if (!row) {
        row = { inline: p.inline || '', params: [] };
        section.rows.push(row);
        if (p.inline) section.inlineRows.set(p.inline, row);
      }
      row.params.push(p);
    }
    return sections.map(({ group, rows }) => ({ group, rows }));
  };
  const sections = buildSections(params);
  return { grouped: params.some((p) => p.group || p.inline), sections };
}

// Native swatches only accept opaque #RRGGBB. The host normalizes saved color strings; a final
// hex check keeps the native control usable even with an invalid saved value or default.
function swatchValue(value, fallback, normalize) {
  const base = HEX_COLOR.test(fallback) ? fallback : '#000000';
  const color = normalize ? normalize(value) || normalize(fallback) : value;
  return HEX_COLOR.test(color) ? color : base;
}

/**
 * The params to show for these values: a param may carry `when: { key, value }` (value a scalar
 * or list) to appear only while another setting holds that value — e.g. a length/unit pair shown
 * only for the custom session. The controlling setting's effective value is the saved one, else
 * its declared default.
 */
export function visibleParams(params = [], values = {}) {
  const defOf = new Map(params.map((p) => [p.key, p.def]));
  return params.filter((p) => {
    if (!p.when) return true;
    const cur = values && Object.hasOwn(values, p.when.key) ? values[p.when.key] : defOf.get(p.when.key);
    return Array.isArray(p.when.value) ? p.when.value.includes(cur) : cur === p.when.value;
  });
}

/** Render real param definitions (scripts or built-ins), with the same data-param edit contract. */
export function renderSettingsInputs(params = [], values = {}, { optionLabel = (_p, o) => o, normalizeColorInput } = {}) {
  const visible = visibleParams(params, values);
  const layout = settingsLayout(visible);
  const indexes = new Map(params.map((p, i) => [p, i]));
  const field = (p) => {
    const v = (Object.hasOwn(values, p.key) ? values[p.key] : undefined) ?? p.def;
    const index = indexes.get(p);
    const id = `study-setting-${index}`;
    const label = p.label ?? p.title ?? p.key;
    const attrs = () => `id="${id}" data-param="${esc(p.key)}" aria-label="${esc(label)}" title="${esc(p.tooltip || label)}"${p.tooltip ? ` aria-describedby="${id}-hint"` : ''}`;
    let input;
    if (p.type === 'select') {
      // Custom dropdown: a button showing the choice, a hidden input carrying the value for the
      // existing data-param edit path, and a menu of options (with optional `optionHints`
      // descriptions). bindSettingsSelects() below wires open/choose/close.
      const options = (p.options || []).map((o) => {
        const hint = p.optionHints && Object.hasOwn(p.optionHints, o) ? p.optionHints[o] : undefined;
        return `<button type="button" role="option" tabindex="-1" class="ss-select-option${o === v ? ' on' : ''}" data-value="${esc(o)}" aria-selected="${o === v}"><span class="ss-opt-text"><span>${esc(optionLabel(p, o))}</span>${hint ? `<small>${esc(hint)}</small>` : ''}</span><svg class="ss-check" viewBox="0 0 12 12" aria-hidden="true"><path d="M2 6.5 4.8 9 10 3" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg></button>`;
      }).join('');
      input = `<span class="ss-dropdown" data-select="${esc(p.key)}"><button type="button" class="ss-select-btn" id="${id}" aria-haspopup="listbox" aria-expanded="false" aria-controls="${id}-menu" aria-labelledby="${id}-lbl ${id}-val" title="${esc(p.tooltip || label)}"${p.tooltip ? ` aria-describedby="${id}-hint"` : ''}><span class="ss-select-value" id="${id}-val">${esc(optionLabel(p, v))}</span><svg class="ss-chev" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg></button><input type="hidden" data-param="${esc(p.key)}" value="${esc(v)}"><span class="ss-select-menu" id="${id}-menu" role="listbox" hidden>${options}</span></span>`;
    } else if (p.type === 'bool') {
      input = `<input type="checkbox" ${attrs()}${v ? ' checked' : ''}>`;
    } else if (p.type === 'color') {
      input = `<input type="color" ${attrs()} value="${esc(swatchValue(v, p.def, normalizeColorInput))}">`;
    } else if (p.type === 'time') {
      input = `<input type="time" ${attrs()} value="${esc(CLOCK_TIME.test(v) ? v : p.def)}" step="60" required>`;
    } else if (p.type === 'textarea') {
      input = `<textarea ${attrs()} maxlength="${TEXT_LIMIT}" rows="4" spellcheck="false">${esc(String(v).slice(0, TEXT_LIMIT))}</textarea>`;
    } else if (p.type === 'text') {
      input = `<input type="text" ${attrs()} value="${esc(String(v).slice(0, TEXT_LIMIT))}" maxlength="${TEXT_LIMIT}">`;
    } else {
      input = `<input type="number" ${attrs()} value="${esc(v)}"${Number.isFinite(p.min) ? ` min="${p.min}"` : ''}${Number.isFinite(p.max) ? ` max="${p.max}"` : ''} step="${Number.isFinite(p.step) && p.step > 0 ? p.step : 'any'}">`;
    }
    const type = ['bool', 'color', 'time', 'textarea', 'text', 'select'].includes(p.type) ? p.type : 'number';
    return `<label class="pop-field ss-field ss-${type}${p.hideLabel ? ' ss-unlabelled' : ''}" for="${id}"><span class="ss-label${p.hideLabel ? ' ss-sr-only' : ''}" id="${id}-lbl">${esc(label)}</span>${input}${p.tooltip ? `<span class="ss-sr-only" id="${id}-hint">${esc(p.tooltip)}</span>` : ''}</label>`;
  };
  const renderSections = (secs) => secs.map((section) => {
    const rows = section.rows.map((row) => `<div class="ss-row${row.inline ? ' ss-inline' : ''}">${row.params.map(field).join('')}</div>`).join('');
    return section.group
      ? `<fieldset class="ss-group"><legend>${esc(section.group)}</legend><div class="ss-group-body">${rows}</div></fieldset>`
      : `<div class="ss-group ss-ungrouped">${rows}</div>`;
  }).join('');
  if (!layout.grouped) return visible.map(field).join('');
  return renderSections(layout.sections);
}

/** An invalid/incomplete edit returns undefined, so it never replaces a previously saved value. */
export function readSettingsInput(spec, control, { normalizeColorInput, textLimit = TEXT_LIMIT } = {}) {
  if (spec.type === 'bool') return !!control.checked;
  const raw = control.value;
  if (typeof raw !== 'string') return undefined;
  if (spec.type === 'select') return spec.options?.includes(raw) ? raw : undefined;
  if (spec.type === 'time') return CLOCK_TIME.test(raw) ? raw : undefined; // HH:MM, not a Date/timezone
  if (spec.type === 'color') {
    const color = normalizeColorInput ? normalizeColorInput(raw) : raw;
    return HEX_COLOR.test(color) ? color : undefined;
  }
  if (spec.type === 'text' || spec.type === 'textarea') return raw.slice(0, Math.min(TEXT_LIMIT, textLimit));
  let value = Number(raw);
  if (!raw.trim() || !Number.isFinite(value) || value < spec.min || value > spec.max) return undefined;
  if (spec.step >= 1) value = Math.round(value);
  if (value < spec.min || value > spec.max) return undefined;
  return value;
}

// --- custom select dropdowns (renderSettingsInputs' select branch) ---------------------------
// One delegated listener set for the page: buttons toggle their menu (positioned fixed under the
// button, flipped above near the bottom edge), options choose by setting the hidden input and
// dispatching the same input/change events a native select would, so the existing edit path —
// including conditional-field re-renders — works unchanged.

let selectsBound = false;
let openWrap = null;

function closeSelects(except = null) {
  if (!openWrap || openWrap === except) return;
  if (!openWrap.isConnected) { openWrap = null; return; }
  const wrap = openWrap;
  openWrap = null;
  const hadFocus = typeof document !== 'undefined' && wrap.contains(document.activeElement);
  wrap.classList.remove('open');
  const menu = wrap.querySelector('.ss-select-menu');
  if (menu) menu.hidden = true;
  const btn = wrap.querySelector('.ss-select-btn');
  btn?.setAttribute('aria-expanded', 'false');
  if (hadFocus) btn?.focus({ preventScroll: true });
}

/** Closes any open dropdown (panel close / re-render paths call this so no stale wrap survives). */
export function closeSettingsSelects() { closeSelects(); }

function updateMenuShadows(menu) {
  if (!menu) return;
  menu.classList.toggle('can-up', menu.scrollTop > 0);
  menu.classList.toggle('can-down', menu.scrollTop + menu.clientHeight < menu.scrollHeight - 1);
}

function openSelect(wrap) {
  closeSelects(wrap);
  const btn = wrap.querySelector('.ss-select-btn');
  const menu = wrap.querySelector('.ss-select-menu');
  if (!btn || !menu) return;
  openWrap = wrap;
  menu.hidden = false;
  wrap.classList.add('open');
  btn.setAttribute('aria-expanded', 'true');
  const r = btn.getBoundingClientRect();
  const mw = Math.max(120, Math.min(Math.max(r.width, 220), window.innerWidth - 16));
  menu.style.width = `${mw}px`;
  // Anchor the menu's right edge to the button's right edge: fields sit at the panel's right
  // side, so the menu grows leftwards over the panel instead of spilling right off it.
  menu.style.left = `${Math.max(8, Math.min(r.right - mw, window.innerWidth - mw - 8))}px`;
  menu.style.top = '-1000px';
  const mh = menu.offsetHeight;
  menu.style.top = `${r.bottom + 6 + mh <= window.innerHeight - 8 ? r.bottom + 6 : Math.max(8, r.top - 6 - mh)}px`;
  const on = menu.querySelector('.ss-select-option.on');
  on?.focus({ preventScroll: true });
  // Long lists: bring the selected option into the menu's view without scrolling the page.
  if (on && on.offsetTop + on.offsetHeight > menu.scrollTop + menu.clientHeight) menu.scrollTop = on.offsetTop - (menu.clientHeight - on.offsetHeight) / 2;
  updateMenuShadows(menu);
}

function chooseOption(opt) {
  const wrap = opt.closest('.ss-dropdown');
  if (!wrap) return;
  const btn = wrap.querySelector('.ss-select-btn');
  const input = wrap.querySelector('input[data-param]');
  closeSelects();
  if (!input || input.value === opt.dataset.value) { btn?.focus({ preventScroll: true }); return; }
  input.value = opt.dataset.value;
  const text = opt.querySelector('.ss-opt-text span')?.textContent;
  if (text != null && btn) {
    const valueEl = btn.querySelector('.ss-select-value');
    if (valueEl) valueEl.textContent = text;
  }
  wrap.querySelectorAll('.ss-select-option').forEach((o) => {
    const on = o === opt;
    o.classList.toggle('on', on);
    o.setAttribute('aria-selected', String(on));
  });
  input.dispatchEvent(new Event('input', { bubbles: true }));
  input.dispatchEvent(new Event('change', { bubbles: true }));
  btn?.focus({ preventScroll: true });
}

/** Wires every `.ss-dropdown` on the page. Idempotent; safe to call on each panel open. */
export function bindSettingsSelects() {
  if (selectsBound || typeof document === 'undefined') return;
  selectsBound = true;
  document.addEventListener('click', (e) => {
    const opt = e.target.closest?.('.ss-select-option');
    if (opt) { e.preventDefault(); chooseOption(opt); return; }
    const btn = e.target.closest?.('.ss-select-btn');
    if (btn) {
      const wrap = btn.closest('.ss-dropdown');
      if (!wrap) return;
      if (wrap.classList.contains('open')) closeSelects();
      else openSelect(wrap);
      return;
    }
    // A click on this dropdown's own field label forwards to its button (which toggles then);
    // don't pre-close for it — but a click on any other field's label should close the menu.
    const label = e.target.closest?.('label');
    if (!e.target.closest?.('.ss-dropdown') && !label?.control?.closest?.('.ss-dropdown')) closeSelects();
  });
  // Escape/arrows inside an open menu are handled by settingsKeydown (the panel's own handler
  // runs before bubble-phase document handlers); here Tabbing away just closes the menu, in
  // the capture phase so it happens before the panel's Tab trap sees the event.
  document.addEventListener('keydown', (e) => {
    if (openWrap && e.key === 'Tab') closeSelects();
  }, { capture: true });
  let shadowRaf = 0;
  document.addEventListener('scroll', (e) => {
    if (!openWrap) return;
    const menu = e.target.closest?.('.ss-select-menu');
    if (menu) {
      if (typeof requestAnimationFrame === 'function') {
        if (!shadowRaf) shadowRaf = requestAnimationFrame(() => { shadowRaf = 0; updateMenuShadows(menu); });
      } else updateMenuShadows(menu);
      return;
    }
    closeSelects();
  }, { capture: true, passive: true });
  window.addEventListener('resize', () => closeSelects());
}

/** Clamp after opening and on viewport resize, so a formerly wide window cannot strand the panel. */
export function positionSettingsPanel(panel, anchor, { width, height }) {
  const r = anchor.getBoundingClientRect();
  panel.style.left = `${Math.max(8, Math.min(r.left, width - panel.offsetWidth - 12))}px`;
  panel.style.top = `${Math.max(8, Math.min(r.bottom + 6, height - panel.offsetHeight - 12))}px`;
}

/** Popover keyboard handling: no chart shortcuts, native controls/textarea keys remain native. */
export function settingsKeydown(event, panel, close) {
  // An open dropdown gets first claim on Escape/arrows (this panel handler runs before any
  // document bubble handler, so menu keys must be handled here): Escape closes only the menu
  // and returns focus to its button; arrows move between options.
  if (openWrap && !openWrap.isConnected) openWrap = null;
  if (openWrap && event.target?.closest?.('.ss-dropdown') === openWrap) {
    if (event.key === 'Escape') {
      event.preventDefault();
      event.stopPropagation();
      closeSelects();
      return;
    }
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      const opts = [...openWrap.querySelectorAll('.ss-select-option')];
      const i = opts.indexOf(document.activeElement);
      const n = event.key === 'Home' ? 0 : event.key === 'End' ? opts.length - 1
        : event.key === 'ArrowDown' ? Math.min(opts.length - 1, i + 1) : Math.max(0, i - 1);
      if (opts[n]) { event.preventDefault(); event.stopPropagation(); opts[n].focus(); }
      return;
    }
  }
  // Arrow keys on a closed dropdown button open its menu, like a native select.
  const closedBtn = event.target?.closest?.('.ss-select-btn');
  if (closedBtn && (event.key === 'ArrowDown' || event.key === 'ArrowUp')) {
    const wrap = closedBtn.closest('.ss-dropdown');
    if (wrap && !wrap.classList.contains('open')) {
      event.preventDefault();
      event.stopPropagation();
      openSelect(wrap);
      return;
    }
  }
  event.stopPropagation();
  if (event.key === 'Escape') {
    event.preventDefault();
    close();
  } else if (event.key === 'Tab') {
    const fields = [...panel.querySelectorAll('input, select, textarea, button')].filter((el) => !el.disabled && !el.hidden && el.type !== 'hidden' && !el.closest?.('[hidden]'));
    const first = fields[0], last = fields[fields.length - 1];
    if (event.shiftKey && event.target === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && event.target === last) { event.preventDefault(); first.focus(); }
  }
}

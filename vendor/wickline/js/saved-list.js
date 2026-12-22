// The list of saved layouts or templates (#43) with a box to save a new one: used in the Layout
// menu, the Indicators dialog and the drawing toolbar's template popover.

import { t } from './i18n.js';
import { esc } from './util.js';
import { NAME_MAX } from './templates.js';

const ICON_DEL = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true"><path stroke="currentColor" stroke-width="2" stroke-linecap="round" d="M7 7l10 10M17 7L7 17"/></svg>';

/**
 * items: [{ id, name, note?, swatch? }]. Clicking a name applies it, × deletes it, and the box
 * at the bottom saves the current one under a new name (or replaces the one with that name).
 */
export function savedListHtml({ items, placeholder, empty }) {
  const rows = items.map((e) => `
    <div class="tpl-row">
      <button type="button" class="tpl-apply" data-tpl-apply="${esc(e.id)}" title="${esc(t('tpl.apply', { name: e.name }))}">
        ${e.swatch ? `<i class="tpl-swatch" style="--c:${esc(e.swatch)}"></i>` : ''}<span class="tpl-name">${esc(e.name)}</span>${e.note ? `<small>${esc(e.note)}</small>` : ''}
      </button>
      <button type="button" class="tpl-del" data-tpl-del="${esc(e.id)}" title="${esc(t('tpl.delete', { name: e.name }))}" aria-label="${esc(t('tpl.delete', { name: e.name }))}">${ICON_DEL}</button>
    </div>`).join('');
  return `<div class="tpl-list">${rows || `<div class="tpl-empty">${esc(empty)}</div>`}</div>
    <form class="tpl-save" autocomplete="off">
      <input name="tplName" maxlength="${NAME_MAX}" placeholder="${esc(placeholder)}" aria-label="${esc(placeholder)}" spellcheck="false">
      <button type="submit" class="btn-primary">${esc(t('common.save'))}</button>
    </form>`;
}

/**
 * Handles clicks and saving inside `root` (delegated, so re-rendering is fine).
 * onApply(id), onDelete(id) and onSave(name) are called; names are asked for in the box.
 */
export function bindSavedList(root, { onApply, onDelete, onSave }) {
  root.addEventListener('click', (e) => {
    const apply = e.target.closest('[data-tpl-apply]');
    if (apply && root.contains(apply)) { e.stopPropagation(); onApply(apply.dataset.tplApply); return; }
    const del = e.target.closest('[data-tpl-del]');
    if (del && root.contains(del)) { e.stopPropagation(); onDelete(del.dataset.tplDel); }
  });
  root.addEventListener('submit', (e) => {
    const form = e.target.closest('.tpl-save');
    if (!form) return;
    e.preventDefault();
    const input = form.elements.tplName;
    const name = input.value.trim();
    if (!name) { input.focus(); return; }
    onSave(name, input);
  });
  // Typing a name must not reach the app's shortcuts (Delete, Ctrl+Z, letters that pick tools).
  root.addEventListener('keydown', (e) => {
    if (e.target.closest?.('.tpl-save') && e.key !== 'Escape') e.stopPropagation();
  });
}

// --- A floating popover (the drawing toolbar's templates) ---------------------------------------

const pop = { el: null, owner: null, onClose: null };

/** Opens (or refreshes) the popover under `anchor`; `owner` is the button that toggles it. */
export function openPopover(anchor, html, { owner, className = '' } = {}) {
  if (!pop.el) {
    const el = document.createElement('div');
    el.hidden = true;
    document.body.append(el);
    pop.el = el;
    el.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { closePopover(); e.stopPropagation(); }
    });
    document.addEventListener('mousedown', (e) => {
      if (!el.hidden && !el.contains(e.target) && !(pop.owner && e.target.closest?.(pop.owner))) closePopover();
    });
  }
  const { el } = pop;
  el.className = `popover tpl-pop ${className}`.trim();
  el.innerHTML = html;
  el.hidden = false;
  pop.owner = owner || null;
  const r = anchor.getBoundingClientRect();
  el.style.left = `${Math.max(8, Math.min(r.left, window.innerWidth - el.offsetWidth - 12))}px`;
  el.style.top = `${Math.max(8, Math.min(r.bottom + 6, window.innerHeight - el.offsetHeight - 12))}px`;
  return el;
}

export function closePopover() {
  if (pop.el) pop.el.hidden = true;
  pop.owner = null;
}

export const popoverEl = () => pop.el;
export const popoverOpen = (className) => !!pop.el && !pop.el.hidden && (!className || pop.el.classList.contains(className));

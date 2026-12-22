// Themed option lists for every native <select>. The select stays the real control: code reads and
// sets .value, rebuilds its options and listens for `change` as before. Only the list changes: a left
// press or an opening key on a select is cancelled (that stops the operating system's list) and this
// module shows a menu in the app's colors, with the look of the indicator settings dropdowns
// (.ss-select-menu in style.css). One set of capture-phase listeners on the window serves every
// select, including the ones panels re-render with innerHTML. Touch screens (pointer: coarse) keep
// the native picker.

const PAGE = 10; // PageUp / PageDown step, in options
const TYPEAHEAD_MS = 800;

// --- pure helpers (test/themed-select.test.mjs) ------------------------------------------------

/**
 * The menu's rows from a select's children: options in order with their `index` in select.options,
 * the optgroup each one sits in (-1 for none) and its disabled state (an option in a disabled group is
 * disabled). Hidden options are left out, as the native list leaves them out.
 */
export function menuItems(select) {
  const options = [];
  const groups = [];
  let index = 0;
  const add = (o, group) => {
    const i = index++;
    if (o.hidden) return;
    const label = String(o.label ?? o.textContent ?? '').replace(/\s+/g, ' ').trim();
    options.push({ index: i, label, disabled: !!o.disabled || (group >= 0 && groups[group].disabled), group });
  };
  for (const child of select.children || []) {
    const tag = String(child.tagName || '').toUpperCase();
    if (tag === 'OPTION') add(child, -1);
    else if (tag === 'OPTGROUP') {
      groups.push({ label: String(child.label ?? '').trim(), disabled: !!child.disabled });
      const g = groups.length - 1;
      for (const o of child.children || []) if (String(o.tagName || '').toUpperCase() === 'OPTION') add(o, g);
    }
  }
  return { options, groups };
}

/** Moves |delta| enabled options from `from` in delta's direction; stops at the ends; `from` when none. */
export function stepIndex(options, from, delta) {
  const dir = delta < 0 ? -1 : 1;
  let left = Math.abs(delta) || 1;
  let last = from;
  for (let i = from + dir; i >= 0 && i < options.length && left > 0; i += dir) {
    if (!options[i].disabled) { last = i; left--; }
  }
  return last;
}

/**
 * Typeahead: the next enabled option whose label starts with `buffer` (case ignored), from the one
 * after `from`, wrapping. A buffer of one repeated letter ("aaa") cycles through the options starting
 * with that letter; a longer word starts at the current option, so "ne" keeps "New York" after "n".
 */
export function typeaheadIndex(options, buffer, from) {
  const q = String(buffer).toLowerCase();
  if (!q || !options.length) return -1;
  const same = [...q].every((c) => c === q[0]);
  const needle = same ? q[0] : q;
  const start = same ? from + 1 : Math.max(0, from);
  for (let k = 0; k < options.length; k++) {
    const i = (((start + k) % options.length) + options.length) % options.length;
    const o = options[i];
    if (!o.disabled && o.label.toLowerCase().startsWith(needle)) return i;
  }
  return -1;
}

/**
 * Where the menu goes: under the select (left edges lined up), at least as wide as the select, inside
 * the window by `margin`; above it when it does not fit below and there is more room above. maxHeight
 * is what the chosen side has room for.
 */
export function menuPlacement(rect, size, view, { gap = 4, margin = 8 } = {}) {
  const width = Math.min(Math.max(size.width, rect.width), Math.max(0, view.width - 2 * margin));
  const left = Math.max(margin, Math.min(rect.left, view.width - margin - width));
  const below = view.height - margin - (rect.bottom + gap);
  const above = rect.top - gap - margin;
  const down = size.height <= below || below >= above;
  const maxHeight = Math.max(0, Math.min(size.height, down ? below : above));
  const top = down ? rect.bottom + gap : rect.top - gap - maxHeight;
  return { left, top, width, maxHeight, down };
}

/** Keys that open the menu of a focused, closed select (the native list's keys plus the arrows). */
export function opensMenu(e) {
  if (e.ctrlKey || e.metaKey) return false;
  if (e.key === 'F4') return !e.altKey; // Alt+F4 closes the window
  if (e.key === 'ArrowDown' || e.key === 'ArrowUp') return true;
  return !e.altKey && !e.shiftKey && (e.key === 'Enter' || e.key === ' ');
}

// --- the menu ------------------------------------------------------------------------------------

const SVG = 'http://www.w3.org/2000/svg';
let bound = null; // the window the listeners are on
let open = null; // { select, menu, rows, options, active, observer, rect }
let menuSeq = 0;
let typed = { text: '', at: 0 };

const isSelect = (el) => el?.tagName === 'SELECT';
/** The selects this module serves: single-choice dropdowns on a screen with a fine pointer. */
export function handles(el) {
  if (!isSelect(el) || el.multiple || el.size > 1) return false;
  const win = el.ownerDocument?.defaultView;
  return !win?.matchMedia?.('(pointer: coarse)').matches;
}

const shown = (el) => el.isConnected && el.getClientRects().length > 0
  && el.ownerDocument.defaultView.getComputedStyle(el).visibility !== 'hidden';

function checkMark() {
  const doc = open.select.ownerDocument;
  const svg = doc.createElementNS(SVG, 'svg');
  svg.setAttribute('class', 'ss-check');
  svg.setAttribute('viewBox', '0 0 12 12');
  svg.setAttribute('aria-hidden', 'true');
  const path = doc.createElementNS(SVG, 'path');
  path.setAttribute('d', 'M2 6.5 4.8 9 10 3');
  path.setAttribute('fill', 'none');
  path.setAttribute('stroke', 'currentColor');
  path.setAttribute('stroke-width', '1.8');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  svg.append(path);
  return svg;
}

function fillMenu() {
  const { select, menu } = open;
  const doc = select.ownerDocument;
  const { options, groups } = menuItems(select);
  const id = menu.id;
  menu.textContent = '';
  open.options = options;
  open.rows = [];
  let box = menu;
  let group = -1;
  for (const [k, o] of options.entries()) {
    if (o.group !== group) {
      group = o.group;
      box = menu;
      if (group >= 0) {
        box = doc.createElement('div');
        box.className = 'ts-group';
        box.setAttribute('role', 'group');
        const label = doc.createElement('div');
        label.className = 'ts-group-label';
        label.id = `${id}-g${group}`;
        label.textContent = groups[group].label;
        box.setAttribute('aria-labelledby', label.id);
        box.append(label);
        menu.append(box);
      }
    }
    const row = doc.createElement('div');
    const on = o.index === select.selectedIndex;
    row.className = `ss-select-option${on ? ' on' : ''}${o.disabled ? ' ts-disabled' : ''}`;
    row.id = `${id}-o${k}`;
    row.setAttribute('role', 'option');
    row.setAttribute('aria-selected', String(on));
    if (o.disabled) row.setAttribute('aria-disabled', 'true');
    row.dataset.k = String(k);
    const text = doc.createElement('span');
    text.className = 'ss-opt-text';
    const span = doc.createElement('span');
    span.textContent = o.label || ' ';
    text.append(span);
    row.append(text, checkMark());
    box.append(row);
    open.rows.push(row);
  }
  const selected = options.findIndex((o) => o.index === select.selectedIndex);
  setActive(selected >= 0 && !options[selected].disabled ? selected : stepIndex(options, -1, 1), 'center');
}

function setActive(k, scroll = 'nearest') {
  if (!open) return;
  const prev = open.rows[open.active];
  prev?.classList.remove('ts-active');
  open.active = k;
  const row = open.rows[k];
  if (!row) { open.select.removeAttribute('aria-activedescendant'); return; }
  row.classList.add('ts-active');
  open.select.setAttribute('aria-activedescendant', row.id);
  const menu = open.menu;
  if (scroll === 'center') {
    if (row.offsetTop + row.offsetHeight > menu.clientHeight) menu.scrollTop = row.offsetTop - (menu.clientHeight - row.offsetHeight) / 2;
  } else if (scroll) {
    if (row.offsetTop < menu.scrollTop) menu.scrollTop = row.offsetTop - 6;
    else if (row.offsetTop + row.offsetHeight > menu.scrollTop + menu.clientHeight) menu.scrollTop = row.offsetTop + row.offsetHeight - menu.clientHeight + 6;
  }
  shadows();
}

function shadows() {
  const menu = open?.menu;
  if (!menu) return;
  menu.classList.toggle('can-up', menu.scrollTop > 0);
  menu.classList.toggle('can-down', menu.scrollTop + menu.clientHeight < menu.scrollHeight - 1);
}

function place() {
  const { select, menu } = open;
  const win = select.ownerDocument.defaultView;
  const r = select.getBoundingClientRect();
  open.rect = `${r.left},${r.top},${r.width},${r.height}`;
  menu.style.maxHeight = '';
  menu.style.minWidth = `${Math.round(r.width)}px`;
  menu.style.left = '0px';
  menu.style.top = '-10000px';
  const p = menuPlacement(r, { width: menu.offsetWidth, height: menu.offsetHeight }, { width: win.innerWidth, height: win.innerHeight });
  menu.style.left = `${Math.round(p.left)}px`;
  menu.style.top = `${Math.round(p.top)}px`;
  menu.style.maxHeight = `${Math.floor(p.maxHeight)}px`;
  menu.classList.toggle('ts-up', !p.down);
}

/** Opens the themed menu for a select (closing any other). */
export function openMenu(select) {
  if (open?.select === select) return;
  closeMenu();
  if (!handles(select) || select.disabled || !shown(select)) return;
  const doc = select.ownerDocument;
  const menu = doc.createElement('div');
  menu.className = 'ss-select-menu ts-menu';
  menu.id = `ts-menu-${++menuSeq}`;
  menu.setAttribute('role', 'listbox');
  const label = select.labels?.[0];
  const name = select.getAttribute('aria-label') || select.title
    || (label ? [...label.childNodes].filter((n) => !n.contains(select)).map((n) => n.textContent).join(' ').trim() : '');
  if (name) menu.setAttribute('aria-label', name.slice(0, 120));
  open = { select, menu, rows: [], options: [], active: -1, observer: null, rect: '', pending: false };
  doc.body.append(menu);
  fillMenu();
  place();
  setActive(open.active, 'center');
  select.classList.add('ts-open');
  select.setAttribute('aria-expanded', 'true');
  select.setAttribute('aria-controls', menu.id);
  menu.addEventListener('mousemove', (e) => {
    const row = e.target.closest?.('[role="option"]');
    if (row && !row.classList.contains('ts-disabled') && open?.menu === menu) setActive(Number(row.dataset.k), false);
  });
  menu.addEventListener('scroll', shadows, { passive: true });
  // Re-rendered options refill the menu; a select that is removed, hidden or disabled closes it; a
  // select that moved takes the menu along.
  const observer = new doc.defaultView.MutationObserver((records) => {
    if (!open || open.menu !== menu) return;
    let refill = false, recheck = false;
    for (const rec of records) {
      if (menu.contains(rec.target)) continue;
      if (select.contains(rec.target) && !(rec.target === select && rec.type === 'attributes' && rec.attributeName !== 'disabled' && rec.attributeName !== 'hidden')) refill = true;
      else recheck = true;
    }
    if (refill || recheck) settle(refill);
  });
  observer.observe(doc.body, { subtree: true, childList: true, characterData: true, attributes: true, attributeFilter: ['hidden', 'style', 'class', 'disabled', 'label', 'open'] });
  open.observer = observer;
}

function settle(refill) {
  if (!open) return;
  const { select } = open;
  if (!shown(select) || select.disabled) { closeMenu(); return; }
  if (refill) {
    const value = open.options[open.active]?.index;
    fillMenu();
    const k = open.options.findIndex((o) => o.index === value);
    if (k >= 0 && !open.options[k].disabled) setActive(k, false);
  }
  const r = select.getBoundingClientRect();
  if (refill || `${r.left},${r.top},${r.width},${r.height}` !== open.rect) { place(); setActive(open.active, false); }
}

/** Closes the open menu, if any. The select keeps focus when it had it. */
export function closeMenu() {
  if (!open) return;
  const { select, menu, observer } = open;
  open = null;
  observer?.disconnect();
  menu.remove();
  select.classList.remove('ts-open');
  select.removeAttribute('aria-expanded');
  select.removeAttribute('aria-controls');
  select.removeAttribute('aria-activedescendant');
}

/** The open menu's select and element, for tests. */
export function openState() {
  return open ? { select: open.select, menu: open.menu, active: open.active } : null;
}

function pick(k) {
  const o = open?.options[k];
  if (!o || o.disabled) return;
  const select = open.select;
  closeMenu();
  select.focus({ preventScroll: true });
  if (select.selectedIndex === o.index) return;
  select.selectedIndex = o.index;
  select.dispatchEvent(new Event('input', { bubbles: true }));
  select.dispatchEvent(new Event('change', { bubbles: true }));
}

const consume = (e) => { e.preventDefault(); e.stopImmediatePropagation(); };

function onKeydown(e) {
  if (open) {
    if (e.target !== open.select) { closeMenu(); return; }
    if (e.key === 'Tab') { closeMenu(); return; } // focus moves on; a panel's Tab trap still sees it
    if (e.ctrlKey || e.metaKey || (e.altKey && e.key === 'F4')) return;
    consume(e);
    const { options, active } = open;
    if (e.key === 'Escape' || e.key === 'F4' || (e.altKey && (e.key === 'ArrowDown' || e.key === 'ArrowUp'))) closeMenu();
    else if (e.key === 'ArrowDown') setActive(stepIndex(options, active, 1));
    else if (e.key === 'ArrowUp') setActive(stepIndex(options, active, -1));
    else if (e.key === 'PageDown') setActive(stepIndex(options, active, PAGE));
    else if (e.key === 'PageUp') setActive(stepIndex(options, active, -PAGE));
    else if (e.key === 'Home') setActive(stepIndex(options, -1, 1));
    else if (e.key === 'End') setActive(stepIndex(options, options.length, -1));
    else if (e.key === 'Enter' || (e.key === ' ' && !(typed.text && e.timeStamp - typed.at < TYPEAHEAD_MS))) pick(active);
    else if (e.key.length === 1 && !e.altKey) {
      typed = { text: (e.timeStamp - typed.at < TYPEAHEAD_MS ? typed.text : '') + e.key, at: e.timeStamp };
      const k = typeaheadIndex(options, typed.text, active);
      if (k >= 0) setActive(k);
    }
    return;
  }
  if (!handles(e.target) || !opensMenu(e)) return;
  consume(e);
  if (!e.target.disabled) openMenu(e.target);
}

function onPointerdown(e) {
  if (!open) return;
  if (open.menu.contains(e.target)) e.stopPropagation(); // the app's outside-click closers never see the menu
  else if (e.target !== open.select) closeMenu();
}

function onMousedown(e) {
  if (open?.menu.contains(e.target)) { consume(e); return; } // keeps focus on the select
  if (e.button !== 0 || !handles(e.target)) return;
  e.preventDefault(); // no native list (and no native focus: given below)
  const select = e.target;
  if (select.disabled) return;
  if (open?.select === select) { closeMenu(); return; }
  select.focus({ preventScroll: true });
  openMenu(select);
}

function onClick(e) {
  if (!open?.menu.contains(e.target)) return;
  consume(e);
  const row = e.target.closest?.('[role="option"]');
  if (row) pick(Number(row.dataset.k));
}

function onScroll(e) {
  if (!open || open.menu.contains(e.target)) return;
  const t = e.target;
  if (t === open.select.ownerDocument || t?.contains?.(open.select)) closeMenu();
}

/** Wires the page once: every select on it, now or later, opens the themed menu. */
export function initThemedSelects(win = typeof window === 'undefined' ? null : window) {
  if (!win || bound === win) return;
  bound = win;
  win.addEventListener('pointerdown', onPointerdown, true);
  win.addEventListener('mousedown', onMousedown, true);
  win.addEventListener('mouseup', (e) => { if (open?.menu.contains(e.target)) e.stopPropagation(); }, true);
  win.addEventListener('pointerup', (e) => { if (open?.menu.contains(e.target)) e.stopPropagation(); }, true);
  win.addEventListener('click', onClick, true);
  win.addEventListener('contextmenu', (e) => { if (open?.menu.contains(e.target)) consume(e); }, true);
  win.addEventListener('keydown', onKeydown, true);
  win.addEventListener('scroll', onScroll, { capture: true, passive: true });
  win.addEventListener('resize', () => closeMenu());
  win.addEventListener('blur', () => closeMenu());
}

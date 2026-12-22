// A yes/no question in the app's own look, instead of the browser's confirm() box.
// askConfirm(message, { ok, danger }) resolves true for the confirm button or Enter, false for
// Cancel, Escape or a click outside. Keys and clicks inside it never reach the app behind it.

import { t } from './i18n.js';
import { esc } from './util.js';

let open = null; // { el, done } while a question is shown

/** Shows `message` with Cancel and `ok` (default: Delete). danger: red confirm button. */
export function askConfirm(message, { ok = t('common.delete'), danger = true } = {}) {
  if (open) open.done(false); // only one question at a time
  return new Promise((resolve) => {
    const el = document.createElement('div');
    el.className = 'modal confirm-modal';
    el.innerHTML = `
      <div class="modal-card confirm-card" role="alertdialog" aria-modal="true" aria-describedby="confirm-msg">
        <p id="confirm-msg" class="confirm-msg">${esc(message)}</p>
        <div class="pop-actions">
          <button type="button" class="btn-ghost" data-confirm="no">${esc(t('common.cancel'))}</button>
          <button type="button" class="btn-primary${danger ? ' btn-danger' : ''}" data-confirm="yes">${esc(ok)}</button>
        </div>
      </div>`;
    const prevFocus = document.activeElement;
    const onKey = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); done(false); }
      else if (e.key === 'Enter' && !e.target.closest?.('[data-confirm="no"]')) { e.preventDefault(); done(true); }
      else if (e.key === 'Tab') { // keep focus on the two buttons
        const [no, yes] = el.querySelectorAll('[data-confirm]');
        e.preventDefault();
        (document.activeElement === yes ? no : yes).focus();
      }
      e.stopPropagation();
    };
    function done(answer) {
      if (!open || open.el !== el) return;
      open = null;
      document.removeEventListener('keydown', onKey, true);
      el.remove();
      if (prevFocus?.isConnected) prevFocus.focus?.({ preventScroll: true });
      resolve(answer);
    }
    // Menus and popovers close on a mousedown outside them; one in here is not outside.
    el.addEventListener('mousedown', (e) => { e.stopPropagation(); if (e.target === el) done(false); });
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const b = e.target.closest('[data-confirm]');
      if (b) done(b.dataset.confirm === 'yes');
    });
    document.addEventListener('keydown', onKey, true);
    document.body.append(el);
    open = { el, done };
    el.querySelector('[data-confirm="yes"]').focus();
  });
}

/** True while a question is shown. */
export const confirmOpen = () => !!open;

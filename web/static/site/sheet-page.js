// The sheet page (plan S6; spec D11, AC8): a saved character drawn by the
// phone's own sheet component, read-only. /game-static/phone/sheet.js gives
// PH.sheet; no hooks are set, so there are no pencils, Cast or Use buttons.
(function () {
  'use strict';
  const el = document.getElementById('sheet-body');
  const S = window.PH && window.PH.sheet;
  if (!el || !S) return;

  function fail(text) {
    el.innerHTML = `<p class="placeholder">${S.esc(text)}</p>`;
  }

  fetch(el.dataset.src, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
    .then((parsed) => {
      // sheetView() takes the game server's {sheet, editable} shape.
      el.innerHTML = S.html(S.sheetView({ sheet: parsed, editable: [] }));
    })
    .catch(() => fail('This sheet couldn’t be loaded. Try again in a moment.'));

  // Folded sections open and close on a tap of their heading, as on the phone.
  el.addEventListener('click', (ev) => {
    const h = ev.target.closest('.sec.fold > .sec-h');
    if (h && !ev.target.closest('button')) h.parentElement.classList.toggle('unfold');
  });
})();

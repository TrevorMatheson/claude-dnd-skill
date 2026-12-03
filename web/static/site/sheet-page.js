// The sheet page (plan S6; spec D11, AC8): a saved character drawn by the
// phone's own sheet component, read-only. /game-static/phone/sheet.js gives
// PH.sheet; no hooks are set, so there are no pencils, Cast or Use buttons.
//
// Plan S8a (spec D44): every feature, trait, feat, spell and item name opens
// its full rules text. The names come from the element's data-details-src
// (GET /characters/<id>/details.json); each one found on the drawn sheet is
// marked with a data-details attribute and opens the shared details view
// (details-view.js) as a sheet.
(function () {
  'use strict';
  const el = document.getElementById('sheet-body');
  const S = window.PH && window.PH.sheet;
  if (!el || !S) return;
  const D = window.TalecastDetails;
  const dvEl = document.getElementById('details-view');
  const viewer = D && dvEl ? D.view(dvEl, { modal: 'always' }) : null;
  const detailsSrc = el.dataset.detailsSrc;
  let entries = {};

  function fail(text) {
    el.innerHTML = `<p class="placeholder">${S.esc(text)}</p>`;
  }

  const getJson = (url) => fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))));

  // Turn the names the details list knows into buttons.
  function markNames() {
    const has = (n) => Object.prototype.hasOwnProperty.call(entries, n);
    // Features & traits: "- **Name:** text" bullets, drawn as <b>Name:</b>.
    el.querySelectorAll('.sec-features li > b:first-child').forEach((b) => {
      const name = b.textContent.replace(/:\s*$/, '');
      if (!has(name)) return;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'dn-name';
      btn.setAttribute('data-details', name);
      btn.textContent = name;
      b.replaceWith(btn, document.createTextNode(':'));
    });
    // Spells: the sheet's own spell-name buttons.
    el.querySelectorAll('button.spell-name[data-spell]').forEach((b) => {
      if (has(b.dataset.spell)) b.setAttribute('data-details', b.dataset.spell);
    });
    // Inventory: the item name spans.
    el.querySelectorAll('.items li > .n').forEach((span) => {
      const name = span.textContent;
      if (!has(name)) return;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'n dn-name';
      btn.setAttribute('data-details', name);
      btn.textContent = name;
      span.replaceWith(btn);
    });
  }

  getJson(el.dataset.src)
    .then((parsed) => {
      // sheetView() takes the game server's {sheet, editable} shape.
      el.innerHTML = S.html(S.sheetView({ sheet: parsed, editable: [] }));
      if (!detailsSrc || !viewer) return null;
      return getJson(detailsSrc).then((body) => {
        entries = (body && body.entries) || {};
        markNames();
      }).catch(() => {});
    })
    .catch(() => fail('This sheet couldn’t be loaded. Try again in a moment.'));

  function openName(btn) {
    const e = entries[btn.dataset.details];
    if (!e) return;
    const shown = e.details || { kind: e.kind, name: e.name, text: e.text };
    const kicker = (D.KIND[e.kind] || 'Rules') + (e.source && e.kind !== 'item' ? ` · ${e.source}` : '');
    viewer.show({ kicker, title: e.name, html: D.body(shown), choose: null });
    viewer.open(btn);
  }

  el.addEventListener('click', (ev) => {
    const named = ev.target.closest('[data-details]');
    if (named && viewer) { ev.preventDefault(); openName(named); return; }
    // Folded sections open and close on a tap of their heading, as on the phone.
    const h = ev.target.closest('.sec.fold > .sec-h');
    if (h && !ev.target.closest('button')) h.parentElement.classList.toggle('unfold');
  });
})();

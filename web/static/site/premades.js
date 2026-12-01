// Pick a premade (plan S7; spec D36): "Play as …" copies the premade to your
// characters and opens its sheet. Without this script the form still posts and
// the server sends you on to the sheet.
(function () {
  'use strict';
  const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
  const errBox = document.getElementById('premade-errors');
  let busy = false;

  function showError(text) {
    if (!errBox) return;
    errBox.textContent = text;
    errBox.hidden = false;
  }

  document.addEventListener('submit', (ev) => {
    const form = ev.target.closest('form.premade-pick');
    if (!form) return;
    ev.preventDefault();
    if (busy) return;
    busy = true;
    const btn = form.querySelector('button');
    const label = btn.textContent;
    btn.disabled = true;
    btn.textContent = 'Copying…';
    if (errBox) errBox.hidden = true;
    fetch(form.action, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf, Accept: 'application/json' },
      body: '{}',
    })
      .then((r) => r.json().catch(() => ({})).then((j) => ({ ok: r.ok, j })))
      .then(({ ok, j }) => {
        if (ok && j.url) { window.location.href = j.url; return; }
        const msg = (j.errors && j.errors[0] && j.errors[0].message) || 'That premade couldn’t be copied. Try again.';
        throw new Error(msg);
      })
      .catch((e) => {
        busy = false;
        btn.disabled = false;
        btn.textContent = label;
        showError(e && e.message && !/fetch/i.test(e.message) ? e.message : 'The site couldn’t be reached. Try again.');
      });
  });
})();

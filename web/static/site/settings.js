// "Shape your game": the campaign settings form (plan S9; spec D28-D34, AC15).
//
// As the host types or picks, the page POSTs the settings to the form's
// data-check-url (/campaigns/settings/check, or /campaigns/<id>/settings/check
// on the edit page) and shows the clash warnings it returns (D33: content
// rating, then ruleset, then the picked options, then the table's own words).
// The server decides; this page only shows. Kids greys out the dark tone.
// The response rule's player count shows only for "At least…".
(function () {
  'use strict';

  const form = document.getElementById('camp-form');
  if (!form) return;
  const checkUrl = form.dataset.checkUrl;
  const warnBox = document.getElementById('clash-warnings');
  const csrfMeta = document.querySelector('meta[name="csrf-token"]');
  const csrf = csrfMeta ? csrfMeta.content : '';
  const darkNote = document.getElementById('kids-dark-note');
  const customBox = document.getElementById('custom-setting');
  const nBox = document.getElementById('resp-n');
  const ratingHelp = document.getElementById('rating-help');

  const checked = (name) => {
    const el = form.querySelector('input[name="' + name + '"]:checked');
    return el ? el.value : null;
  };
  const all = (name) => Array.from(form.querySelectorAll('input[name="' + name + '"]:checked')).map((el) => el.value);
  const val = (name) => {
    const el = form.elements.namedItem(name);
    return el && 'value' in el ? el.value : '';
  };
  const num = (raw) => (/^\s*\d+\s*$/.test(raw) ? parseInt(raw, 10) : raw);

  // The same shape as settings.parse_form on the server.
  function collect() {
    const limit = val('response_limit');
    return {
      tone: checked('tone'),
      focus: all('focus'),
      rating: checked('rating'),
      narrator: val('narrator'),
      setting: checked('setting'),
      setting_custom: val('setting_custom'),
      mechanics: all('mechanics'),
      other: val('other'),
      response: {
        who: checked('response_who'),
        n: num(val('response_n')),
        limit: limit === 'off' ? null : num(limit),
      },
    };
  }

  function ruleset() {
    return form.dataset.ruleset || val('ruleset') || '2024';
  }

  // ── Kids: no dark tone ────────────────────────────────────────────────────
  function applyRating() {
    const rating = checked('rating');
    const kids = rating === 'kids';
    const dark = form.querySelector('input[name="tone"][value="dark"]');
    let moved = false;
    if (dark) {
      if (kids && dark.checked) {
        const serious = form.querySelector('input[name="tone"][value="serious"]');
        if (serious) { serious.checked = true; moved = true; }
      }
      dark.disabled = kids;
    }
    if (darkNote) {
      darkNote.hidden = !kids;
      darkNote.textContent = moved
        ? 'Dark isn’t available with the Kids rating, so the tone is now Serious.'
        : 'Dark isn’t available with the Kids rating.';
    }
    if (ratingHelp) {
      ratingHelp.querySelectorAll('[data-rating]').forEach((el) => { el.hidden = el.dataset.rating !== rating; });
    }
  }

  function applyVisibility() {
    if (customBox) customBox.hidden = checked('setting') !== 'custom';
    if (nBox) nBox.hidden = checked('response_who') !== 'at_least';
  }

  // ── live checks ───────────────────────────────────────────────────────────
  let timer = null;
  let seq = 0;

  function show(warnings, errors) {
    if (!warnBox) return;
    warnBox.textContent = '';
    const seen = new Set();
    const add = (text, cls) => {
      if (!text || seen.has(text)) return;
      seen.add(text);
      const p = document.createElement('p');
      p.className = cls;
      p.textContent = text;
      warnBox.appendChild(p);
    };
    (warnings || []).forEach((w) => add(w, 'clash'));
    (errors || []).forEach((e) => add(e && e.message, 'clash clash-error'));
  }

  function check() {
    if (!checkUrl) return;
    const mine = ++seq;
    fetch(checkUrl, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf, Accept: 'application/json' },
      body: JSON.stringify({ settings: collect(), ruleset: ruleset() }),
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((body) => {
        if (mine !== seq || !body) return;
        show(body.warnings, body.errors);
      })
      .catch(() => { /* the save still checks everything */ });
  }

  function soon(delay) {
    clearTimeout(timer);
    timer = setTimeout(check, delay);
  }

  form.addEventListener('input', (ev) => {
    const t = ev.target;
    if (t && (t.name === 'other' || t.name === 'setting_custom' || t.name === 'response_n')) soon(400);
  });
  form.addEventListener('change', (ev) => {
    const t = ev.target;
    if (t && t.name === 'rating') applyRating();
    applyVisibility();
    soon(150);
  });

  applyRating();
  applyVisibility();
  check();
})();

// "Shape your game": the campaign settings form (plan S9; spec D28-D34, AC15).
//
// As the host types or picks, the page POSTs the settings to the form's
// data-check-url (/campaigns/settings/check, or /campaigns/<id>/settings/check
// on the edit page) and shows the clash warnings it returns (D33: content
// rating, then ruleset, then the picked options, then the table's own words).
// The server decides; this page only shows. Kids greys out the dark tone.
// The response rule's player count shows only for "At least…".
// A "Suggest ideas" chip applied to the settings (S11, AC17). Pure: returns a
// new settings object with that one field changed, or null when the chip
// can't be used here (not a suggestible field, or dark under Kids).
// setting and tone replace the value; focus and mechanics add to the list.
function applySettingsChip(settings, chip) {
  const s = settings || {};
  const field = chip && chip.field;
  const value = chip && chip.value;
  if (typeof value !== 'string' || !value) return null;
  const out = Object.assign({}, s);
  if (field === 'setting') {
    out.setting = value;
  } else if (field === 'tone') {
    if (value === 'dark' && s.rating === 'kids') return null;
    out.tone = value;
  } else if (field === 'focus' || field === 'mechanics') {
    const list = Array.isArray(s[field]) ? s[field].slice() : [];
    if (list.indexOf(value) < 0) list.push(value);
    out[field] = list;
  } else {
    return null;
  }
  return out;
}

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

  // ── narrator voice preview (S10, D31) ─────────────────────────────────────
  // Each ▶ fetches /voices/<id>/preview (a WAV of the TV picker's preview
  // line) and plays it in the one <audio>. Kokoro runs inside the game, so
  // when the game isn't running the site answers 503 with what to do, and
  // that text shows under the list.
  const voiceList = document.getElementById('voice-list');
  const voiceStatus = document.getElementById('voice-status');
  const voiceAudio = document.getElementById('voice-audio');
  let playing = null;     // the ▶ button whose voice is playing
  let voiceSeq = 0;
  const voiceUrls = {};   // id -> object URL, so a replay doesn't fetch again

  function voiceSay(text) {
    if (!voiceStatus) return;
    voiceStatus.textContent = text || '';
    voiceStatus.hidden = !text;
  }

  function resetPlay(btn) {
    if (!btn) return;
    btn.textContent = '▶';
    btn.classList.remove('is-playing', 'is-loading');
    btn.setAttribute('aria-label', btn.dataset.label);
  }

  function stopVoice() {
    if (voiceAudio) voiceAudio.pause();
    resetPlay(playing);
    playing = null;
  }

  function playVoice(btn) {
    const id = btn.dataset.voice;
    if (playing === btn) { stopVoice(); return; }
    stopVoice();
    voiceSay('');
    playing = btn;
    const mine = ++voiceSeq;
    btn.textContent = '…';
    btn.classList.add('is-loading');
    const ready = voiceUrls[id]
      ? Promise.resolve(voiceUrls[id])
      : fetch('/voices/' + encodeURIComponent(id) + '/preview', { credentials: 'same-origin' })
        .then((r) => {
          if (r.ok) return r.blob().then((b) => (voiceUrls[id] = URL.createObjectURL(b)));
          return r.text().then((t) => { throw new Error(t || 'That voice couldn’t be played.'); });
        });
    ready
      .then((url) => {
        if (mine !== voiceSeq) return;
        btn.classList.remove('is-loading');
        btn.classList.add('is-playing');
        btn.textContent = '■';
        btn.setAttribute('aria-label', 'Stop the sample');
        voiceAudio.src = url;
        return voiceAudio.play();
      })
      .catch((err) => {
        if (mine !== voiceSeq) return;
        resetPlay(btn);
        playing = null;
        const msg = err && err.name === 'NotAllowedError'
          ? 'Your browser blocked the sample. Tap ▶ again.'
          : (err && err.message && !/fetch|network/i.test(err.message) ? err.message : 'Can’t reach the site. Try again.');
        voiceSay(msg.trim());
      });
  }

  if (voiceList && voiceAudio) {
    voiceList.querySelectorAll('.voice-play').forEach((b) => { b.dataset.label = b.getAttribute('aria-label'); });
    voiceList.addEventListener('click', (ev) => {
      const btn = ev.target.closest('.voice-play');
      if (btn) { ev.preventDefault(); playVoice(btn); }
    });
    voiceAudio.addEventListener('ended', stopVoice);
    const picked = voiceList.querySelector('input[name="narrator"]:checked');
    const row = picked && picked.closest('.voice-row');
    if (row) voiceList.scrollTop = Math.max(0, row.offsetTop - 8);   // the list is position: relative
  }

  // ── "Suggest ideas" (S11, D32, AC17) ─────────────────────────────────────
  // POSTs the form's settings to /companion/settings and shows the helper's
  // reply with tap-to-fill chips, each with its reason. A tap fills that one
  // field (applySettingsChip); nothing is saved until the host saves the
  // form. When the helper is unavailable the reason shows here and the form
  // keeps working by hand.
  const ideas = document.getElementById('suggest-ideas');
  const FIELD_LABELS = { setting: 'Setting', focus: 'Story focus', mechanics: 'Mechanic', tone: 'Tone' };

  function inputFor(chip) {
    return Array.from(form.querySelectorAll('input[name="' + chip.field + '"]'))
      .find((el) => el.value === chip.value) || null;
  }

  function labelFor(chip) {
    const input = inputFor(chip);
    const lab = input && input.closest('label');
    const text = lab && (lab.querySelector('b') || lab.querySelector('span'));
    return text ? text.textContent.trim() : chip.value;
  }

  // Set the form's inputs for one field from a settings object; true if any changed.
  function fillField(next, field) {
    const want = Array.isArray(next[field]) ? next[field] : [next[field]];
    let changed = null;
    form.querySelectorAll('input[name="' + field + '"]').forEach((el) => {
      const on = want.indexOf(el.value) >= 0;
      if (el.checked !== on && !el.disabled) { el.checked = on; changed = el; }
    });
    if (changed) changed.dispatchEvent(new Event('change', { bubbles: true }));
    return !!changed;
  }

  function chipButton(chip) {
    const name = FIELD_LABELS[chip.field] || chip.field;
    const label = labelFor(chip);
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'cchip';
    const v = document.createElement('span');
    v.className = 'cchip-v';
    const f = document.createElement('b');
    f.textContent = name + ': ';
    v.appendChild(f);
    v.appendChild(document.createTextNode(label));
    const r = document.createElement('span');
    r.className = 'cchip-r';
    r.textContent = chip.reason;
    b.appendChild(v);
    b.appendChild(r);
    b.setAttribute('aria-label', 'Use ' + name + ': ' + label + '. ' + chip.reason);
    b.addEventListener('click', () => {
      const next = applySettingsChip(collect(), chip);
      const note = b.querySelector('.cchip-n') || b.appendChild(document.createElement('span'));
      note.className = 'cchip-n';
      b.classList.remove('used', 'stale');
      if (!next || !inputFor(chip)) {
        b.classList.add('stale');
        note.textContent = 'Can’t use this one with the current rating.';
        return;
      }
      const changed = fillField(next, chip.field);
      b.classList.add('used');
      note.textContent = changed ? 'Used ✓' : 'Already picked ✓';
    });
    return b;
  }

  if (ideas) {
    ideas.textContent = '';
    const head = document.createElement('div');
    head.className = 'ideas-head';
    const h = document.createElement('h3');
    h.className = 'camp-h3';
    h.textContent = 'Not sure? Get ideas';
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'btn-secondary ideas-btn';
    btn.textContent = 'Suggest ideas';
    head.appendChild(h);
    head.appendChild(btn);
    const hint = document.createElement('p');
    hint.className = 'aside';
    hint.textContent = 'The helper reads your choices so far and suggests a setting, story focus, mechanics and tone. Tap an idea to use it.';
    const status = document.createElement('p');
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    const out = document.createElement('div');
    out.className = 'ideas-out';
    ideas.appendChild(head);
    ideas.appendChild(hint);
    ideas.appendChild(status);
    ideas.appendChild(out);

    const setStatus = (text, cls) => {
      status.textContent = text || '';
      status.className = 'companion-status' + (cls ? ' ' + cls : '');
      status.hidden = !text;
    };
    setStatus('');

    btn.addEventListener('click', () => {
      btn.disabled = true;
      out.textContent = '';
      setStatus('thinking…', 'thinking');
      fetch('/companion/settings', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf, Accept: 'application/json' },
        body: JSON.stringify({ settings: collect(), ruleset: ruleset() }),
      })
        .then((r) => r.json().catch(() => null).then((j) => ({ ok: r.ok, j })))
        .then(({ ok, j }) => {
          if (j && typeof j.unavailable === 'string') {
            const why = j.unavailable.trim().replace(/([^.!?])$/, '$1.');
            setStatus('The helper is unavailable: ' + why + ' You can still pick everything by hand.', 'unavailable');
            return;
          }
          if (!ok || !j || typeof j.text !== 'string') {
            setStatus('The helper didn’t answer. Try again.', 'unavailable');
            return;
          }
          setStatus('');
          const p = document.createElement('p');
          p.className = 'ideas-text';
          p.textContent = j.text;
          out.appendChild(p);
          const chips = Array.isArray(j.chips) ? j.chips : [];
          if (chips.length) {
            const box = document.createElement('div');
            box.className = 'cchips';
            chips.forEach((c) => box.appendChild(chipButton(c)));
            out.appendChild(box);
          }
        })
        .catch(() => setStatus('Can’t reach the site. Try again.', 'unavailable'))
        .finally(() => { btn.disabled = false; btn.textContent = 'Suggest more ideas'; });
    });
  }

  applyRating();
  applyVisibility();
  check();
})();

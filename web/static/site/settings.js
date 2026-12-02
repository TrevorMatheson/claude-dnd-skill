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

  applyRating();
  applyVisibility();
  check();
})();

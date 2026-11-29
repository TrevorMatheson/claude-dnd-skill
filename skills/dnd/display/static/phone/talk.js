// The Talk button (phone sheet spec D15, AC12): today's speech-to-text,
// unchanged from the old page (templates/index.html, "Pass the mic").
//
// One speaker at a time: Talk claims the mic on the server, records, uploads
// the clip, and the PC transcribes it (local Whisper); the words land in the
// Send box to check and send. Hidden when speech-to-text is off.
//
// This is the only file on /phone that touches /mic/* or /stt. The Pass the
// mic spec replaces this file and the #talk-slot it mounts in:
//   PH.talk.mount(el, {character, headers: () => {...}, onText: (text) => {}})
// The page feeds it the server's `mic` stream payloads through PH.app.on().
(function (root) {
  'use strict';

  const MAX_MS = 45000;
  let btn = null, opts = null, state = { holder: '', on: false, reason: '' };
  let rec = null, stream = null, chunks = [], tick = null, t0 = 0, busy = false;

  function can() {
    const n = root.navigator;
    return !!(n && n.mediaDevices && n.mediaDevices.getUserMedia && root.MediaRecorder);
  }

  function toast(text) {
    const el = root.document.getElementById('talk-note');
    if (!el) return;
    el.textContent = text;
    el.hidden = !text;
    clearTimeout(toast.t);
    if (text) toast.t = setTimeout(() => { el.hidden = true; }, 6000);
  }

  function who() { return (opts && opts.character) || ''; }
  function mine() { return !!state.holder && state.holder.toLowerCase() === who().toLowerCase(); }

  function headers(json) {
    const h = Object.assign({}, opts.headers());
    if (!json) delete h['Content-Type'];
    else h['Content-Type'] = 'application/json';
    return h;
  }

  function render() {
    if (!btn) return;
    btn.hidden = !state.on;
    btn.classList.remove('recording', 'busy', 'taken');
    btn.disabled = false;
    if (rec) {
      const secs = Math.floor((Date.now() - t0) / 1000);
      btn.textContent = `Stop · ${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}`;
      btn.classList.add('recording');
    } else if (busy) {
      btn.textContent = 'Writing it down…';
      btn.classList.add('busy');
      btn.disabled = true;
    } else if (state.holder && !mine()) {
      btn.textContent = `${state.holder} is talking`;
      btn.classList.add('taken');
      btn.disabled = true;
    } else {
      btn.textContent = 'Talk';
    }
  }

  function releaseQuiet() {
    root.fetch('/mic/release', { method: 'POST', headers: headers(true),
      body: JSON.stringify({ character: who() }) }).catch(() => {});
  }

  async function startTalk() {
    if (!can()) { toast('The mic needs a secure (https) link to this page. Typing still works.'); return; }
    if (!who()) { toast('Pick your character first, then tap Talk.'); return; }
    let res;
    try {
      res = await root.fetch('/mic/claim', { method: 'POST', headers: headers(true),
        body: JSON.stringify({ character: who() }) });
    } catch (_) { toast("Couldn't reach the table to take the mic."); return; }
    if (res.status === 409) {
      const d = await res.json().catch(() => ({}));
      toast(`${d.holder || 'Someone'} has the mic — wait for them to finish.`);
      return;
    }
    if (res.status === 202) { toast('This phone is waiting for the DM to approve it.'); return; }
    if (!res.ok) {
      const d = await res.json().catch(() => ({}));
      toast('Mic unavailable: ' + (d.error || ('error ' + res.status)));
      return;
    }
    try {
      stream = await root.navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
    } catch (_) {
      releaseQuiet();
      toast('This browser blocked the microphone. Allow it in the site settings and try again.');
      return;
    }
    const MR = root.MediaRecorder;
    const mime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']
      .find((t) => MR.isTypeSupported && MR.isTypeSupported(t)) || '';
    chunks = [];
    rec = new MR(stream, mime ? { mimeType: mime } : undefined);
    rec.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
    rec.onstop = send;
    rec.start(250);
    t0 = Date.now();
    tick = setInterval(() => { if (Date.now() - t0 >= MAX_MS) stopTalk(); else render(); }, 250);
    render();
  }

  function stopTalk() {
    clearInterval(tick); tick = null;
    if (rec && rec.state !== 'inactive') rec.stop();
  }

  async function send() {
    const r = rec;
    rec = null;
    if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
    const type = (r && r.mimeType) || 'audio/webm';
    const blob = new Blob(chunks, { type });
    chunks = [];
    if (!blob.size) { releaseQuiet(); render(); return; }
    busy = true; render();
    try {
      const fd = new FormData();
      fd.append('character', who());
      fd.append('audio', blob, 'clip.' + (type.includes('mp4') ? 'mp4' : 'webm'));
      const res = await root.fetch('/stt', { method: 'POST', headers: headers(false), body: fd });
      const d = await res.json().catch(() => ({}));
      if (!res.ok) { toast("Didn't catch that: " + (d.error || ('error ' + res.status))); return; }
      const said = String(d.text || '').trim();
      if (!said) { toast("Didn't hear any words — try again a little closer."); return; }
      if (opts.onText) opts.onText(said);
    } catch (_) {
      toast("Couldn't send the recording to the table.");
    } finally {
      busy = false; render();
    }
  }

  function mount(el, o) {
    opts = o || {};
    el.innerHTML = '<button type="button" id="talk-btn" class="talk-btn" hidden>Talk</button>'
      + '<div id="talk-note" class="talk-note" hidden role="status"></div>';
    btn = el.querySelector('#talk-btn');
    btn.addEventListener('click', () => { if (rec) stopTalk(); else if (!busy) startTalk(); });
    root.addEventListener('pagehide', () => { if (rec || mine()) releaseQuiet(); });
    if (root.PH && root.PH.app) {
      root.PH.app.on((p) => { if (p && p.mic) { state = p.mic; render(); } });
    }
    render();
  }

  // ── Pure helpers (Pass the mic spec; node-tested) ───────────────────────

  // Hold to talk, swipe up to lock, tap to end (D3). Each call returns the
  // events it causes: 'start', 'lock', 'stop', 'tooShort'.
  function makeGesture(o) {
    const lockPx = (o && o.lockPx) || 60;
    const minMs = (o && o.minMs) || 300;
    let mode = 'idle', y0 = 0, t0g = 0;
    return {
      down(y, t) {
        if (mode === 'idle') { mode = 'holding'; y0 = y; t0g = t; return ['start']; }
        if (mode === 'locked') { mode = 'idle'; return ['stop']; }
        return [];
      },
      move(y) {
        if (mode === 'holding' && y0 - y >= lockPx) { mode = 'locked'; return ['lock']; }
        return [];
      },
      up(y, t) {
        if (mode !== 'holding') return [];
        mode = 'idle';
        return [t - t0g < minMs ? 'tooShort' : 'stop'];
      },
      cancel() {
        if (mode !== 'holding') return [];
        mode = 'idle';
        return ['stop'];
      },
      get mode() { return mode; },
    };
  }

  function ordinal(n) {
    const s = (n % 100 >= 11 && n % 100 <= 13) ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' }[n % 10] || 'th');
    return n + s;
  }

  function clock(secs) {
    secs = Math.max(0, Math.floor(Number(secs) || 0));
    return `${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}`;
  }

  // What the mic button says (D2, D5, D10). Nothing here touches the text
  // box: typing works in every state (AC1).
  function buttonView(mic, me, local) {
    const l = local || {};
    const v = (label, cls, disabled, note) => ({ label, cls, disabled: !!disabled, note: note || '' });
    if (!mic || !mic.on) {
      const reason = String((mic && mic.reason) || 'speech-to-text is loading…');
      if (/loading/i.test(reason)) return v('Mic starting…', 'loading', true, 'Typing works meanwhile.');
      return v('Mic off', 'off', true, `Speech is off (${reason}). Type instead.`);
    }
    if (!l.secure) return v('Mic needs https', 'insecure', true, micProblem(null, false));
    if (l.blocked) return v('Mic blocked', 'blocked', false, l.blocked);
    if (l.sending) return v('Writing it down…', 'sending', true, l.note);
    if (l.locked) return v(`Locked on · ${clock(l.seconds)} · tap to send`, 'locked', false, l.note);
    if (l.recording) return v(`Listening · ${clock(l.seconds)}`, 'recording', false, 'Let go to send · swipe up to lock');
    if (l.waiting) return v('Getting the mic…', 'waiting', false, l.note);
    const mine = String(me || '').toLowerCase();
    const holder = String(mic.holder || '');
    if (holder && holder.toLowerCase() === mine && mine) {
      if (!mic.talking) return v('Your turn — hold to talk', 'turn', false, l.note);
    } else if (holder) {
      const q = (Array.isArray(mic.queue) ? mic.queue : []).map((n) => String(n).toLowerCase());
      const at = q.indexOf(mine);
      if (mine && at >= 0) return v(`${holder} is talking · you're ${ordinal(at + 1)}`, 'queued', false, l.note);
      return v(`${holder} is talking`, 'taken', false, l.note || 'Hold to go next.');
    }
    return v('Hold to talk', 'idle', false, l.note);
  }

  // The few seconds a confident transcript waits before it sends (D4).
  function makeUndo(o) {
    const ms = (o && o.ms) || 3000;
    const st = o.setTimeout, ct = o.clearTimeout;
    let timer = null, text = '', live = false;
    function stop() { if (timer != null) ct(timer); timer = null; live = false; }
    return {
      show(t) {
        stop();
        text = String(t || '');
        live = true;
        timer = st(() => { timer = null; if (!live) return; live = false; if (o.send) o.send(text); }, ms);
      },
      edit() { if (!live) return; stop(); if (o.onText) o.onText(text); },
      cancel() { if (!live) return; stop(); },
      get live() { return live; },
    };
  }

  const TYPE_IT = "Couldn't hear that — type it instead";

  // What to do with /stt's answer (D4, D10): send after the undo card, put it
  // in the box to check, or fall back to typing with a one-line message.
  function outcome(status, body) {
    const b = body || {};
    const text = String(b.text || '').trim();
    if (b.fallback === 'slow') return { kind: 'fallback', text, message: b.message || TYPE_IT };
    if (status !== 200) return { kind: 'fallback', text: '', message: b.message || TYPE_IT };
    if (b.confident === true && !b.fallback && text) return { kind: 'undo', text, message: '' };
    return { kind: 'box', text,
      message: b.message || (text ? 'Check it and press Send.' : "Didn't hear any words — try again or type it.") };
  }

  // How to fix a mic the browser won't give us (D10, AC8).
  function micProblem(err, secure) {
    if (!secure) return 'The mic needs the secure (https) link to this page. Typing works; ask the DM about https.';
    if (!err) return '';
    const name = String(err.name || '');
    if (name === 'NotAllowedError' || name === 'SecurityError') {
      return 'This browser blocked the mic. Allow it in the site settings (the lock icon by the address), then hold again.';
    }
    if (name === 'NotFoundError' || name === 'OverconstrainedError') return 'No microphone found on this device. Typing still works.';
    return "Couldn't start the mic. Close other apps using it and hold again, or type instead.";
  }

  const api = { mount, makeGesture, buttonView, makeUndo, outcome, micProblem };
  if (root) { root.PH = root.PH || {}; root.PH.talk = api; }
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : null);

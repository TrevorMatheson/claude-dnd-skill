// Pass the mic on /phone (Pass the mic spec; replaces the phone sheet's Talk
// button, its D15). Hold the button and talk, let go to send; swipe up while
// holding to lock it on for a long speech, and tap to end (D3). A confident
// transcript shows for about 3 s with Edit and Cancel, then sends itself; an
// unsure or empty one waits in the Send box (D4). One speaker at a time:
// holding while someone else talks puts you in line, and the phone buzzes when
// it's your turn (D5). When speech is off, slow or blocked, one line says so
// and the box takes over (D10). The text box is never touched except to put
// words in it: typing works in every state (D2).
//
// This is the only file on /phone that touches /mic/* or /stt.
//   PH.talk.mount(el, {character, headers: () => {...},
//                      onText: (text) => {},   // into the box, to check
//                      onSend: (text) => {}})  // send as an action
// The page feeds it the server's `mic` stream payloads through PH.app.on().
// Pure helpers (makeGesture, buttonView, makeUndo, outcome, micProblem) are
// exported for node tests.
(function (root) {
  'use strict';

  const MAX_MS = 55000;          // under the server's 60 s hold (D5)

  let el = null, btn = null, noteEl = null, undoEl = null, opts = null;
  let mic = null;                // the server's mic payload
  const local = { secure: false, blocked: '', waiting: false, recording: false, locked: false,
                  sending: false, seconds: 0, note: '' };
  let gesture = null, undo = null, perm = '';
  let rec = null, stream = null, chunks = [], tick = null, t0 = 0;
  let pressId = 0, priming = false, wasMyTurn = false, keep = false;

  function can() {
    const n = root.navigator;
    return !!(n && n.mediaDevices && n.mediaDevices.getUserMedia && root.MediaRecorder);
  }

  function who() { return (opts && opts.character) || ''; }
  function isMe(n) { return !!n && !!who() && String(n).toLowerCase() === who().toLowerCase(); }
  function fingerDown() { return !!gesture && gesture.mode !== 'idle'; }

  function headers(json) {
    const h = Object.assign({}, opts.headers ? opts.headers() : {});
    if (!json) delete h['Content-Type'];
    else h['Content-Type'] = 'application/json';
    return h;
  }

  function say(text, ms) {
    local.note = text || '';
    clearTimeout(say.t);
    if (text) say.t = setTimeout(() => { local.note = ''; render(); }, ms || 6000);
    render();
  }

  function render() {
    if (!btn) return;
    const v = buttonView(mic, who(), local);
    btn.textContent = v.label;
    btn.className = 'talk-btn ' + v.cls;
    btn.disabled = !!v.disabled;
    btn.setAttribute('aria-label', v.label + (v.note ? '. ' + v.note : ''));
    noteEl.textContent = v.note;
    noteEl.hidden = !v.note;
  }

  function post(path, body, extra) {
    return root.fetch(path, Object.assign({ method: 'POST', headers: headers(true),
      body: JSON.stringify(body) }, extra || {}));
  }

  // keepalive so the release still arrives when the page is closing.
  function releaseQuiet() {
    post('/mic/release', { character: who() }, { keepalive: true }).catch(() => {});
  }

  // Busy with a press, a recording or an upload (a stale press must not
  // release the mic out from under it).
  function busy() { return local.waiting || local.recording || local.sending || !!rec; }

  function dropStream() {
    if (stream) { stream.getTracks().forEach((t) => t.stop()); stream = null; }
  }

  function buzz() {
    const n = root.navigator;
    if (n && typeof n.vibrate === 'function') { try { n.vibrate([200, 100, 200]); } catch (_) { /* not allowed */ } }
  }

  // The first press on a phone that hasn't allowed the mic yet only asks, so
  // the permission prompt never eats the start of a sentence.
  async function prime() {
    priming = true;
    try {
      const s = await root.navigator.mediaDevices.getUserMedia({ audio: true });
      s.getTracks().forEach((t) => t.stop());
      perm = 'granted';
      local.blocked = '';
      say('Mic allowed — now hold to talk');
    } catch (e) {
      local.blocked = micProblem(e, true);
      render();
    } finally {
      priming = false;
    }
  }

  // Pressed: ask for the mic (joining the line if it's taken) and open the
  // microphone at the same time; record once both are ready and the finger
  // is still down.
  async function press() {
    if (!can() || !local.secure) { render(); return; }
    if (!who()) { say('Pick your character first, then hold to talk.'); return; }
    if (perm === 'prompt') { await prime(); return; }
    const id = ++pressId;
    local.waiting = true; local.blocked = ''; render();
    const claim = post('/mic/claim', { character: who(), queue: true })
      .then(async (r) => ({ status: r.status, body: await r.json().catch(() => ({})) }))
      .catch(() => ({ status: 0, body: {} }));
    const media = root.navigator.mediaDevices
      .getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } })
      .then((s) => ({ s }), (e) => ({ e }));
    const [c, m] = await Promise.all([claim, media]);
    if (id !== pressId) {                       // let go before it was ready
      if (m.s) m.s.getTracks().forEach((t) => t.stop());
      if (c.status === 200 && !busy()) releaseQuiet();
      return;
    }
    local.waiting = false;
    if (m.e) {
      // No mic on this phone: give the mic back and leave the line, so the
      // next speaker isn't kept waiting on an offer this phone can't take.
      if (c.status === 200 || c.status === 409) releaseQuiet();
      keep = false;
      perm = '';
      local.blocked = micProblem(m.e, true);
      render();
      return;
    }
    if (c.status !== 200) {
      m.s.getTracks().forEach((t) => t.stop());
      const b = c.body || {};
      if (c.status === 409) {
        // In line: the button follows the server ("you're 2nd"); the phone
        // buzzes when the mic is offered (D5). A swipe-to-lock made while
        // waiting doesn't carry over to a turn that comes later.
        if (mic && isMe(mic.holder) && !mic.talking) {
          // The stream already offered this phone the mic while the claim
          // was answered; don't step back to "in line". (Only an offer:
          // a stale "me, talking" from a clip just sent must not loop.)
          if (fingerDown() && !busy()) press();
          render();
          return;
        }
        keep = false;
        if (gesture && gesture.mode === 'locked') gesture.reset();
        if (b.holder) mic = Object.assign({}, mic, { holder: b.holder, talking: true,
          queue: b.queue || (mic && mic.queue) || [] });
        say(`You're in line after ${b.holder || 'them'} — your phone buzzes when it's your turn.`, 4000);
      } else if (c.status === 202) {
        say('This phone is waiting for the DM to approve it. Typing still works.');
      } else if (c.status === 503) {
        say(`Speech is off (${shortReason(b.error) || 'not available'}). Type instead.`);
      } else if (c.status === 0) {
        say("Couldn't reach the table to take the mic. Type instead.");
      } else {
        say(`Mic unavailable (${b.error || 'error ' + c.status}). Type instead.`);
      }
      return;
    }
    if (!fingerDown() && !keep) {                // the press ended while we waited
      m.s.getTracks().forEach((t) => t.stop());
      releaseQuiet();
      say('Hold the button until it says Listening.', 3000);
      return;
    }
    startRecording(m.s);
  }

  function startRecording(s) {
    stream = s;
    const MR = root.MediaRecorder;
    const mime = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4']
      .find((t) => MR.isTypeSupported && MR.isTypeSupported(t)) || '';
    chunks = [];
    try {
      rec = new MR(stream, mime ? { mimeType: mime } : undefined);
    } catch (e) {
      rec = null; dropStream(); releaseQuiet();
      local.blocked = micProblem(e, true); render();
      return;
    }
    rec.ondataavailable = (e) => { if (e.data && e.data.size) chunks.push(e.data); };
    rec.onstop = finish;
    rec.start(250);
    t0 = Date.now();
    local.recording = true; local.seconds = 0;
    if (keep || (gesture && gesture.mode === 'locked')) local.locked = true;
    keep = false;
    tick = setInterval(() => {
      local.seconds = Math.floor((Date.now() - t0) / 1000);
      if (Date.now() - t0 >= MAX_MS) stopRecording(true); else render();
    }, 250);
    render();
  }

  // Let go (or tapped while locked, or hit the cap): stop and upload, unless
  // `send` is false (a press too short to be speech).
  function stopRecording(send) {
    clearInterval(tick); tick = null;
    local.recording = false; local.locked = false;
    if (gesture) gesture.reset();            // the cap (or a tap) ended it
    if (rec && rec.state !== 'inactive') {
      rec.discard = !send;
      rec.stop();
    } else {
      rec = null; dropStream();
    }
    render();
  }

  async function finish() {
    const r = rec;
    rec = null;
    dropStream();
    const type = (r && r.mimeType) || 'audio/webm';
    const blob = new Blob(chunks, { type });
    chunks = [];
    if ((r && r.discard) || !blob.size) {
      releaseQuiet();
      if (r && r.discard) say('Hold the button while you talk.', 3000);
      render();
      return;
    }
    local.sending = true; render();
    let status = 0, body = {};
    try {
      const fd = new FormData();
      fd.append('character', who());
      fd.append('audio', blob, 'clip.' + (type.includes('mp4') ? 'mp4' : 'webm'));
      const res = await root.fetch('/stt', { method: 'POST', headers: headers(false), body: fd });
      status = res.status;
      body = await res.json().catch(() => ({}));
    } catch (_) {
      status = 0; body = { message: "Couldn't send the recording to the table — type it instead" };
    }
    local.sending = false;
    handle(outcome(status, body));
  }

  function handle(o) {
    if (o.kind === 'undo') { showUndo(o.text); render(); return; }
    if (opts.onText) opts.onText(o.text);
    say(o.message, 8000);
  }

  // ── The undo card (D4) ──────────────────────────────────────────────────
  function showUndo(text) {
    undo.flush();                // an earlier card still counting down sends now
    undoEl.querySelector('.talk-said').textContent = `“${text}”`;
    undoEl.hidden = false;
    const bar = undoEl.querySelector('.talk-count');
    bar.classList.remove('run'); void bar.offsetWidth; bar.classList.add('run');
    undo.show(text);
  }

  function hideUndo() { undoEl.hidden = true; }

  function sendSpoken(text) {
    hideUndo();
    if (opts.onSend) opts.onSend(text);
    else if (opts.onText) opts.onText(text);
  }

  // ── Server mic state ────────────────────────────────────────────────────
  function apply(p) {
    mic = p;
    const myTurn = !!p && !!p.on && isMe(p.holder) && !p.talking;
    if (myTurn && !wasMyTurn) {
      // The mic was offered to this phone (D5): buzz, show Play, and if the
      // finger is still on the button, start right away.
      buzz();
      if (root.PH && root.PH.app && typeof root.PH.app.setTab === 'function') root.PH.app.setTab('play');
      if (fingerDown() && !local.waiting && !local.recording) press();
    }
    wasMyTurn = myTurn;
    render();
  }

  // ── Gesture wiring (D3) ─────────────────────────────────────────────────
  function onEvents(evs) {
    evs.forEach((ev) => {
      if (ev === 'start') {
        if (!priming) press();
      } else if (ev === 'lock') {
        if (local.recording) { local.locked = true; render(); } else keep = true;
      } else if (ev === 'stop' || ev === 'tooShort') {
        keep = false;
        if (local.recording) stopRecording(ev === 'stop');
        else if (local.waiting) { pressId++; local.waiting = false; render(); }
      }
    });
  }

  function mount(target, o) {
    el = target;
    opts = o || {};
    local.secure = !!(root.isSecureContext !== false && can());
    el.innerHTML = '<button type="button" id="talk-btn" class="talk-btn">Hold to talk</button>'
      + '<div id="talk-note" class="talk-note" hidden role="status" aria-live="polite"></div>'
      + '<div id="talk-undo" class="talk-undo" hidden role="status" aria-live="polite">'
      + '<p class="talk-said"></p><div class="talk-count"></div>'
      + '<div class="talk-undo-row"><span class="muted">Sending…</span>'
      + '<button type="button" class="btn talk-edit">Edit</button>'
      + '<button type="button" class="btn talk-cancel">Cancel</button></div></div>';
    btn = el.querySelector('#talk-btn');
    noteEl = el.querySelector('#talk-note');
    undoEl = el.querySelector('#talk-undo');
    gesture = makeGesture({ lockPx: 60, minMs: 300 });
    undo = makeUndo({ ms: 3000, send: sendSpoken,
      onText: (t) => { hideUndo(); if (opts.onText) opts.onText(t); say('Edit it, then press Send.', 5000); },
      setTimeout: (f, ms) => root.setTimeout(f, ms), clearTimeout: (t) => root.clearTimeout(t) });
    undoEl.querySelector('.talk-edit').addEventListener('click', () => undo.edit());
    undoEl.querySelector('.talk-cancel').addEventListener('click', () => { undo.cancel(); hideUndo(); say('Dropped.', 2000); });

    const now = () => Date.now();
    btn.addEventListener('pointerdown', (e) => {
      if (btn.disabled) return;
      e.preventDefault();
      try { btn.setPointerCapture(e.pointerId); } catch (_) { /* old browser */ }
      onEvents(gesture.down(e.clientY, now()));
    });
    btn.addEventListener('pointermove', (e) => onEvents(gesture.move(e.clientY, now())));
    btn.addEventListener('pointerup', (e) => onEvents(gesture.up(e.clientY, now())));
    btn.addEventListener('pointercancel', () => onEvents(gesture.cancel()));
    btn.addEventListener('contextmenu', (e) => e.preventDefault());
    // Keyboard: Space or Enter starts a locked recording; again ends it.
    btn.addEventListener('keydown', (e) => {
      if (e.key !== ' ' && e.key !== 'Enter') return;
      e.preventDefault();
      if (e.repeat) return;
      if (gesture.mode === 'locked') { onEvents(gesture.down(0, now())); return; }
      onEvents(gesture.down(0, now()));
      onEvents(gesture.move(-1000, now()));
    });

    const n = root.navigator;
    if (local.secure && n.permissions && n.permissions.query) {
      n.permissions.query({ name: 'microphone' }).then((st) => {
        perm = st.state;
        st.onchange = () => { perm = st.state; if (perm === 'granted') { local.blocked = ''; render(); } };
      }).catch(() => {});
    }
    root.addEventListener('pagehide', () => {
      if (rec || local.waiting || (mic && (isMe(mic.holder) || (mic.queue || []).some(isMe)))) releaseQuiet();
    });
    if (root.PH && root.PH.app) root.PH.app.on((p) => { if (p && p.mic) apply(p.mic); });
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
      reset() { mode = 'idle'; },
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
    // A recording already under way can always be ended, whatever the server
    // says meanwhile.
    if (l.locked) return v(`Locked on · ${clock(l.seconds)} · tap to send`, 'locked', false, l.note);
    if (l.recording) return v(`Listening · ${clock(l.seconds)}`, 'recording', false, 'Let go to send · swipe up to lock');
    if (!mic || !mic.on) {
      const reason = String((mic && mic.reason) || 'speech-to-text is loading…');
      if (/loading/i.test(reason)) return v('Mic starting…', 'loading', true, 'Typing works meanwhile.');
      return v('Mic off', 'off', true, `Speech is off (${shortReason(reason)}). Type instead.`);
    }
    if (!l.secure) return v('Mic needs https', 'insecure', true, micProblem(null, false));
    if (l.blocked) return v('Mic blocked', 'blocked', false, l.blocked);
    if (l.sending) return v('Writing it down…', 'sending', true, l.note);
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

  // The server's reason, cut to one line for a phone (D10, AC7): the
  // detail in brackets (an exception, an install command) is for the DM's
  // /health, not the player.
  function shortReason(reason) {
    let r = String(reason || '').replace(/\s*\(.*$/s, '').trim();
    if (r.length > 60) r = r.slice(0, 57).replace(/\s+\S*$/, '') + '…';
    return r;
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
      flush() { if (!live) return; stop(); if (o.send) o.send(text); },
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

  const api = { mount, makeGesture, buttonView, makeUndo, outcome, micProblem, shortReason };
  if (root) { root.PH = root.PH || {}; root.PH.talk = api; }
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : null);

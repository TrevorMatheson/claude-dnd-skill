// The Host tab (web app plan S17; spec D38, D39, D40).
//
// The campaign owner's phone gets a fourth tab, and the laptop gets the same
// controls at /host (loopback only):
// - the last 20 narration and NPC blocks: tap one, then Replay plays it on
//   the TV (the TV refuses while live voice speaks: "the TV is busy");
// - Rewind the last turn (the TV's ↶, through /rewind);
// - a private correction the DM sees before its next turn, never on the TV;
// - Pause / Resume narration, at the next sentence;
// - the seat list with Remove (D40: Remove replaces the TV's Deny card);
// - End session, after a second tap.
//
// makeHostModel() has no DOM so node can test it; mount() draws it; start()
// is the phone's module entry (phone.js) and boot() the laptop page's.
(function (root) {
  'use strict';

  const LIMIT = 20;
  const ARM_MS = 4000;             // a second tap within this confirms
  const ANSWER_MS = 5000;          // no word from the TV after this: say so
  // Blocks that are shown but never spoken (voice.js UNSPOKEN): not replayable.
  const UNSPOKEN = ['player', 'action', 'dice', 'tutor', 'effect_expired',
                    'inspiration_award', 'milestone_award', 'xp_award'];
  const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

  function replayable(b) {
    return isObj(b) && typeof b.seq === 'number' && typeof b.text === 'string'
      && /[A-Za-z0-9]/.test(b.text) && !UNSPOKEN.some((k) => b[k]);
  }

  function makeHostModel() {
    let blocks = [];               // newest last, at most LIMIT
    let seats = [];
    let paused = false;
    let room = null;
    let ended = false;

    function add(b) {
      if (!replayable(b)) return;
      const entry = { seq: b.seq, text: b.text, npc: b.npc || null };
      blocks = blocks.filter((x) => x.seq !== b.seq);
      blocks.push(entry);
      blocks.sort((a, c) => a.seq - c.seq);
      if (blocks.length > LIMIT) blocks = blocks.slice(-LIMIT);
    }

    function apply(p) {
      if (!isObj(p)) return false;
      let changed = false;
      if (Array.isArray(p.replay_batch)) { p.replay_batch.forEach(add); changed = true; }
      if (isObj(p.rewind)) {
        blocks = [];
        (Array.isArray(p.rewind.log) ? p.rewind.log : []).forEach(add);
        changed = true;
      }
      if (p.clear) { blocks = []; changed = true; }
      if (replayable(p)) { add(p); changed = true; }
      if (Array.isArray(p.seats)) { seats = p.seats.filter(isObj); changed = true; }
      if (typeof p.narration_paused === 'boolean') { paused = p.narration_paused; changed = true; }
      if ('room' in p) { room = isObj(p.room) ? p.room : null; if (room) ended = false; changed = true; }
      if (p.session_ended) { ended = true; seats = []; room = null; changed = true; }
      return changed;
    }

    return {
      apply,
      view() {
        return { blocks: blocks.slice().reverse(), seats: seats.slice(), paused, room, ended };
      },
    };
  }

  // ── Drawing ──────────────────────────────────────────────────────────────

  function esc(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  function plain(text, n) {
    const t = String(text || '').replace(/\*+/g, '').replace(/\s+/g, ' ').trim();
    return t.length > n ? t.slice(0, n - 1).trimEnd() + '…' : t;
  }

  // opts.post(url, body) → Promise<{status, body}>; opts.on(fn) subscribes
  // to stream payloads.
  function mount(el, opts) {
    const doc = el.ownerDocument || root.document;
    const model = makeHostModel();
    let selected = null;           // the seq picked for Replay
    let asked = null;              // {seq, timer} while waiting on the TV
    const armed = {};              // control → until (ms)

    el.innerHTML = `
      <div class="host-paused" data-h="paused" hidden role="status">Paused</div>
      <div class="host-room" data-h="room" hidden></div>
      <section class="host-sec">
        <h2 class="host-h">Replay</h2>
        <p class="host-hint">Tap a line, then Replay plays it again on the TV.</p>
        <div class="host-list" data-h="list" role="listbox" aria-label="Recent narration"></div>
        <div class="host-row">
          <button type="button" class="btn primary" data-h="replay" disabled>Replay</button>
          <span class="host-note" data-h="replay-note" aria-live="polite"></span>
        </div>
      </section>
      <section class="host-sec">
        <h2 class="host-h">Narration</h2>
        <div class="host-row">
          <button type="button" class="btn" data-h="pause">Pause narration</button>
          <button type="button" class="btn" data-h="rewind">Rewind last turn</button>
        </div>
        <span class="host-note" data-h="narr-note" aria-live="polite"></span>
      </section>
      <section class="host-sec send">
        <h2 class="host-h">Correction for the DM</h2>
        <p class="host-hint">The DM will see this before its next turn. It never shows on the TV.</p>
        <textarea data-h="correction" rows="3" maxlength="500"
          placeholder="That NPC is dead. We're in the tavern, not the cave."></textarea>
        <div class="host-row">
          <button type="button" class="btn primary" data-h="send">Send to the DM</button>
          <span class="host-note" data-h="send-note" aria-live="polite"></span>
        </div>
      </section>
      <section class="host-sec">
        <h2 class="host-h">Seats</h2>
        <ul class="host-seats" data-h="seats"></ul>
        <span class="host-note" data-h="seat-note" aria-live="polite"></span>
      </section>
      <section class="host-sec">
        <div class="host-row">
          <button type="button" class="btn host-end" data-h="end">End session</button>
          <span class="host-note" data-h="end-note" aria-live="polite"></span>
        </div>
      </section>`;
    const $ = (k) => el.querySelector(`[data-h="${k}"]`);

    function note(k, text, warn) {
      const n = $(k);
      if (!n) return;
      n.textContent = text || '';
      n.classList.toggle('warn', !!warn);
    }

    function arm(key, btn, label, armedLabel) {
      const now = Date.now();
      if ((armed[key] || 0) > now) { armed[key] = 0; btn.textContent = label; btn.classList.remove('armed'); return true; }
      armed[key] = now + ARM_MS;
      btn.textContent = armedLabel;
      btn.classList.add('armed');
      setTimeout(() => {
        if ((armed[key] || 0) <= Date.now()) { btn.textContent = label; btn.classList.remove('armed'); }
      }, ARM_MS + 20);
      return false;
    }

    const why = (res, fallback) => (res && res.body && (res.body.error || res.body.reason)) || fallback;
    const failed = () => ({ status: 0, body: { reason: 'No connection' } });

    function draw() {
      const v = model.view();
      $('paused').hidden = !v.paused;
      $('pause').textContent = v.paused ? 'Resume narration' : 'Pause narration';
      $('pause').setAttribute('aria-pressed', v.paused ? 'true' : 'false');
      const roomEl = $('room');
      if (v.ended) { roomEl.hidden = false; roomEl.textContent = 'Session ended'; }
      else if (v.room && v.room.code) { roomEl.hidden = false; roomEl.textContent = `Room ${v.room.code}`; }
      else roomEl.hidden = true;

      const list = $('list');
      if (!v.blocks.length) {
        list.innerHTML = '<p class="muted">Narration and NPC lines will appear here.</p>';
      } else {
        list.innerHTML = v.blocks.map((b) => `<button type="button" class="host-line${b.seq === selected ? ' on' : ''}"
            role="option" aria-selected="${b.seq === selected ? 'true' : 'false'}" data-seq="${b.seq}">
            ${b.npc ? `<b>${esc(b.npc)}:</b> ` : ''}${esc(plain(b.text, 110))}</button>`).join('');
      }
      if (selected != null && !v.blocks.some((b) => b.seq === selected)) selected = null;
      $('replay').disabled = selected == null;

      const seatsEl = $('seats');
      if (!v.seats.length) {
        seatsEl.innerHTML = `<li class="muted">${v.ended ? 'Nobody is seated.' : 'No one has joined yet.'}</li>`;
      } else {
        seatsEl.innerHTML = v.seats.map((s) => `<li class="host-seat">
            <span class="host-dot${s.connected ? ' on' : ''}" title="${s.connected ? 'Connected' : 'Not connected'}"></span>
            <span class="host-seat-n"><b>${esc(s.character)}</b>${s.name ? ` <small>${esc(s.name)}</small>` : ''}
              <small>${s.host ? 'host' : (s.guest ? 'guest' : 'account')}</small></span>
            ${s.host ? '' : `<button type="button" class="act host-remove" data-remove="${esc(s.id)}">Remove</button>`}
          </li>`).join('');
      }
      $('end').disabled = v.ended;
    }

    // The TV's answer to the replay this Host tab asked for.
    function answered(r) {
      if (!isObj(r) || !asked || r.seq !== asked.seq) return;
      clearTimeout(asked.timer);
      asked = null;
      note('replay-note', r.ok ? 'Playing on the TV.' : (r.message || "The TV couldn't play it."), !r.ok);
    }

    function onPayload(p) {
      if (model.apply(p)) draw();
      if (isObj(p) && isObj(p.host_replay_result)) answered(p.host_replay_result);
    }

    el.addEventListener('click', (ev) => {
      const t = ev.target.closest ? ev.target : null;
      if (!t) return;
      const line = t.closest('.host-line');
      if (line) {
        const seq = Number(line.dataset.seq);
        selected = selected === seq ? null : seq;
        note('replay-note', '');
        draw();
        return;
      }
      const rm = t.closest('[data-remove]');
      if (rm) {
        const id = rm.dataset.remove;
        if (!arm('rm:' + id, rm, 'Remove', 'Remove?')) return;
        rm.disabled = true;
        opts.post(`/host/seats/${encodeURIComponent(id)}/remove`, {}).catch(failed).then((res) => {
          rm.disabled = false;
          note('seat-note', res.status >= 200 && res.status < 300 ? 'Removed. Their phone went back to the join page.'
            : why(res, "Couldn't remove that seat."), !(res.status >= 200 && res.status < 300));
        });
      }
    });

    $('replay').addEventListener('click', () => {
      if (selected == null) return;
      const seq = selected;
      if (asked) clearTimeout(asked.timer);
      asked = { seq, timer: setTimeout(() => {
        if (asked && asked.seq === seq) { asked = null; note('replay-note', 'No answer from the TV. Is it open?', true); }
      }, ANSWER_MS) };
      note('replay-note', 'Asking the TV…');
      opts.post('/host/replay', { seq }).catch(failed).then((res) => {
        if (res.status >= 200 && res.status < 300) return;
        if (asked && asked.seq === seq) { clearTimeout(asked.timer); asked = null; }
        note('replay-note', why(res, "Couldn't ask the TV."), true);
      });
    });

    $('pause').addEventListener('click', () => {
      const want = !model.view().paused;
      const btn = $('pause');
      btn.disabled = true;
      opts.post('/host/pause', { paused: want }).catch(failed).then((res) => {
        btn.disabled = false;
        if (res.status >= 200 && res.status < 300) {
          model.apply({ narration_paused: want });
          note('narr-note', want ? 'Narration pauses after this sentence.' : 'Narration carries on.');
          draw();
        } else note('narr-note', why(res, "Couldn't reach the game."), true);
      });
    });

    $('rewind').addEventListener('click', () => {
      const btn = $('rewind');
      if (!arm('rewind', btn, 'Rewind last turn', 'Tap again to rewind')) return;
      btn.disabled = true;
      note('narr-note', 'Rewinding…');
      opts.post('/rewind', {}).catch(failed).then((res) => {
        btn.disabled = false;
        const ok = res.status >= 200 && res.status < 300;
        note('narr-note', ok ? 'Rewound. The players get their last actions back to resend.'
          : why(res, "Couldn't rewind."), !ok);
      });
    });

    $('send').addEventListener('click', () => {
      const box = $('correction');
      const text = String(box.value || '').trim();
      if (!text) { note('send-note', 'Write the correction first.', true); return; }
      const btn = $('send');
      btn.disabled = true;
      opts.post('/host/correction', { text }).catch(failed).then((res) => {
        btn.disabled = false;
        if (res.status >= 200 && res.status < 300) {
          box.value = '';
          note('send-note', 'Sent. The DM sees it before its next turn.');
        } else note('send-note', why(res, "Couldn't send it."), true);
      });
    });

    $('end').addEventListener('click', () => {
      const btn = $('end');
      if (!arm('end', btn, 'End session', 'Tap again to end it for everyone')) return;
      btn.disabled = true;
      opts.post('/host/end', {}).catch(failed).then((res) => {
        const ok = res.status >= 200 && res.status < 300;
        if (ok) model.apply({ session_ended: true });
        else btn.disabled = false;
        note('end-note', ok ? 'The room code is closed.' : why(res, "Couldn't end the session."), !ok);
        draw();
      });
    });

    if (typeof opts.on === 'function') opts.on(onPayload);
    draw();
    return { apply: onPayload, view: model.view };
  }

  function poster(headers) {
    return (url, body) => root.fetch(url, { method: 'POST', headers: headers(), body: JSON.stringify(body || {}) })
      .then((r) => r.text().then((t) => {
        let j = {};
        try { j = t ? JSON.parse(t) : {}; } catch (_) { j = { error: t }; }
        return { status: r.status, body: j };
      }));
  }

  // The phone: phone.js starts this with its app when the seat is the host's.
  function start(app) {
    if (!app || !app.caps || !app.caps.host) return;
    const el = root.document.getElementById('host-body');
    if (!el) return;
    mount(el, { post: poster(() => app.headers()), on: (fn) => app.on(fn) });
  }

  // The laptop's /host page: its own stream, the same controls.
  function boot() {
    const doc = root.document;
    const el = doc.getElementById('host-body');
    if (!el) return;
    const m = doc.querySelector('meta[name="dnd-token"]');
    const token = m ? m.getAttribute('content') || '' : '';
    const listeners = [];
    mount(el, {
      post: poster(() => Object.assign({ 'Content-Type': 'application/json' }, token ? { 'X-DND-Token': token } : {})),
      on: (fn) => listeners.push(fn),
    });
    root.TV.stream.connect('/stream', (p) => listeners.forEach((fn) => {
      try { fn(p); } catch (err) { console.error('host: payload failed', err); }
    }), doc.getElementById('conn'));
  }

  const api = { LIMIT, makeHostModel, mount, start, boot, replayable };
  if (root) { root.PH = root.PH || {}; root.PH.host = api; }
  if (typeof module !== 'undefined') module.exports = api;
  if (root && root.document && root.document.body && root.document.body.dataset
      && root.document.body.dataset.page === 'host') boot();
})(typeof window !== 'undefined' ? window : null);

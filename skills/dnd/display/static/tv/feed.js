// The story feed on the TV.
//
// makeFeedModel() holds what the feed shows and has no DOM, so node can test
// it: the blocks in order, and the roll card for a pending roll request. It
// takes the server's stream payloads as they come (see the shapes in
// tests/test_tv_feed.py). mount() draws a model into the page.
(function (root) {
  'use strict';

  const streamApi = (typeof module !== 'undefined' && typeof require === 'function')
    ? require('./stream.js')
    : (root && root.TV && root.TV.stream);

  // Payload keys that make a block even without text.
  const BLOCK_KEYS = ['inspiration_award', 'milestone_award', 'xp_award', 'effect_expired'];
  const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

  function isBlock(p) {
    if (!isObj(p) || 'milestone_spend' in p) return false;
    if (BLOCK_KEYS.some((k) => k in p)) return true;
    return typeof p.text === 'string';
  }

  function makeFeedModel() {
    const filter = streamApi.makeSeqFilter();
    let blocks = [];
    let requests = new Map();   // request_id -> the dice_request payload
    let pending = new Map();    // request_id -> {pending, label} from dice_pending

    const addBlock = (entry, history) => {
      if (!isObj(entry) || !filter.keep(entry)) return;
      blocks.push(Object.assign({}, entry, { history: !!history }));
    };

    const forgetRolls = () => { requests = new Map(); pending = new Map(); };

    function setPending(list) {
      pending = new Map();
      if (Array.isArray(list)) {
        for (const p of list) {
          if (isObj(p) && p.request_id != null) pending.set(p.request_id, p);
        }
      }
      // A request no longer pending is done (or was never tracked, like an
      // open "anyone roll"): it never gets a card.
      for (const rid of [...requests.keys()]) if (!pending.has(rid)) requests.delete(rid);
    }

    function applyOne(p) {
      if (!isObj(p)) return;

      if (isObj(p.hello)) {
        // The server re-sends what is still pending after the hello, so the
        // roll card is rebuilt from that; anything resolved while away is gone.
        forgetRolls();
        if (filter.hello(p.hello.epoch) !== 'same') blocks = [];
        return;
      }
      if ('replay_batch' in p) {
        if (Array.isArray(p.replay_batch)) p.replay_batch.forEach((e) => addBlock(e, true));
        return;
      }
      if ('rewind' in p) {
        const r = p.rewind;
        if (!isObj(r)) return;
        blocks = (Array.isArray(r.log) ? r.log : [])
          .filter(isObj)
          .map((e) => Object.assign({}, e, { history: true }));
        forgetRolls();
        return;
      }
      if (p.clear) { blocks = []; forgetRolls(); return; }

      if ('dice_pending' in p) setPending(p.dice_pending);
      if (p.dice_request_cancelled != null) requests.delete(p.dice_request_cancelled);
      if ('dice_request' in p) {
        const req = p.dice_request;
        if (isObj(req) && req.request_id != null) requests.set(req.request_id, req);
      }

      if (isBlock(p)) addBlock(p, false);
    }

    function apply(payload) {
      try { applyOne(payload); } catch (err) {
        if (typeof console !== 'undefined') console.error('tv feed: bad payload', err);
      }
    }

    function rollCard() {
      // The oldest request that is still waiting on someone.
      for (const [rid, req] of requests) {
        const p = pending.get(rid);
        if (p) return Object.assign({}, req, { pending: p.pending || [] });
      }
      return null;
    }

    return {
      apply,
      view() { return { blocks: blocks.slice(), rollCard: rollCard() }; },
    };
  }

  // ── Drawing ──────────────────────────────────────────────────────────────

  const MAX_BLOCKS = 80;

  function esc(s) {
    return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  }

  // **bold**, *italic* and paragraph breaks.
  function inline(text) {
    return esc(text)
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/(^|[^*])\*([^*\n]+?)\*/g, '$1<em>$2</em>')
      .split(/\n{2,}/).map((para) => para.replace(/\n/g, '<br>')).join('</p><p>');
  }

  function blockHTML(b) {
    if (b.npc) {
      return `<div class="who">${esc(b.npc)}</div><q>${inline(b.text || '')}</q>`;
    }
    if (b.player || b.action) {
      return `<span class="who">${esc(b.player || b.action)}</span>${inline(b.text || '')}`;
    }
    if (b.effect_expired) {
      const e = b.effect_expired;
      return `${esc(e.name || 'An effect')} on ${esc(e.owner || 'someone')} has ended.`;
    }
    if (b.inspiration_award) return `<strong>${esc(b.inspiration_award)}</strong> gains Inspiration.${b.reason ? ` <span class="why">${esc(b.reason)}</span>` : ''}`;
    if (b.milestone_award) return `<strong>${esc(b.milestone_award)}</strong>: ${esc(b.label || 'Milestone')}.${b.reason ? ` <span class="why">${esc(b.reason)}</span>` : ''}`;
    return `<p>${inline(b.text || '')}</p>`;
  }

  function blockClass(b) {
    if (b.npc) return 'npc';
    if (b.player || b.action) return 'you';
    if (b.dice) return 'dice';
    if (b.tutor) return 'tutor';
    if (b.effect_expired || b.inspiration_award || b.milestone_award || b.xp_award) return 'note';
    return 'narr';
  }

  // What the feed shows, as a string: the feed is re-drawn only when this
  // changes, so stats, mic and queue updates don't rebuild it.
  function signature(v) {
    const last = v.blocks[v.blocks.length - 1];
    const c = v.rollCard;
    return [v.blocks.length, v.blocks.length ? v.blocks[0].seq : '', last ? last.seq : '',
            last ? String(last.text || '').length : '',
            c ? `${c.request_id}:${(c.pending || []).join(',')}` : ''].join('|');
  }

  const CHAR_MS = 36;   // typing speed with no voice to keep pace with (old charDelay)

  // Draw `model` into `el` after every payload that changes it. `opts.token`
  // signs the rewind request. With `opts.voice` (voice.js makeVoice) every
  // live block goes through the voice timeline: it appears when its turn
  // comes and types out — in step with its voice when it has one — while
  // later blocks wait (the old page's deferral queue). History shows whole.
  // `opts.onHostReplay({seq, ok, message?})` hears how a host_replay went;
  // `opts.whyNoReplay()` may name why the TV can't (audio locked, voice off).
  function mount(el, model, opts) {
    opts = opts || {};
    const headers = { 'Content-Type': 'application/json' };
    if (opts.token) headers['X-DND-Token'] = opts.token;
    const voice = opts.voice || null;
    let drawn = null;
    // Per block: {key, shown, started, done}. Blocks are the model's own
    // objects, so a WeakMap follows them across re-draws.
    let reveal = new WeakMap();
    let nextKey = 1;
    let version = 0;      // bumps when a block starts or finishes typing

    const stateOf = (b) => reveal.get(b);

    // The battle map plays a block's effects (map_fx) when the block starts
    // and snaps them when it is skipped (battle-map spec D12, D17). The map
    // can never stall or break the story: every call is fire-and-forget.
    function mapHook(name, seq, arg) {
      const m = opts.map || (root && root.TV && root.TV.map);
      if (!m || typeof m[name] !== 'function' || typeof seq !== 'number') return;
      try { m[name](seq, arg); } catch (err) {
        if (typeof console !== 'undefined') console.error('tv feed: map ' + name + ' failed', err);
      }
    }

    function track(blocks) {
      for (const b of blocks) {
        if (reveal.has(b)) continue;
        const live = voice && !b.history;
        reveal.set(b, { key: nextKey++, shown: live ? '' : String(b.text || ''), started: !live, done: !live });
        if (live) {
          if (b.map_fx) mapHook('blockArrived', b.seq, b.map_fx);
          voice.enqueue(b);
        } else {
          mapHook('blockSkipped', b.seq);
        }
      }
    }

    // Rewind, clear or a server restart replace the feed: stop the voice and
    // show whatever is left whole.
    function settleAll() {
      if (voice) voice.reset();
      for (const b of model.view().blocks) {
        const st = stateOf(b);
        if (st && !st.started) mapHook('blockSkipped', b.seq);
        if (st) { st.started = true; st.done = true; st.shown = String(b.text || ''); }
      }
      version++;
    }

    function partialHTML(b, shown) {
      // Unclosed ** or * mid-sentence would show as stray asterisks.
      return blockHTML(Object.assign({}, b, { text: shown })).replace(/\*/g, '');
    }

    function updateTyping(b, st) {
      const node = el.querySelector(`[data-key="${st.key}"]`);
      if (!node) return;
      const rewind = node.querySelector('.rewind-btn');
      node.innerHTML = partialHTML(b, st.shown);
      if (rewind) node.appendChild(rewind);
    }

    // voice.js calls this for each segment of a block, in order, and waits
    // for it: instant (history), all at once (msPerChar 0 on a block that
    // isn't narration), or typed at msPerChar (0 = the normal speed).
    function type(seg) {
      const b = seg.block, st = b && stateOf(b);
      if (!st || st.done) return Promise.resolve();
      const full = String(b.text || '');
      const finish = () => {
        if (st.shown.length >= full.length) { st.done = true; st.shown = full; version++; render(true); }
      };
      if (!st.started) {
        st.started = true; version++;
        mapHook('blockStarted', b.seq);
        render(true);
      }
      const speaks = blockClass(b) === 'narr' || blockClass(b) === 'npc';
      const ms = seg.msPerChar || (speaks ? CHAR_MS : 0);
      if (seg.instant || !ms) { st.shown += seg.text; finish(); return Promise.resolve(); }
      const target = st.shown + seg.text;
      const t0 = Date.now(), from = st.shown.length;
      return new Promise((resolve) => {
        const tick = () => {
          if (st.done) { resolve(); return; }          // settled by a rewind or clear
          const n = Math.min(target.length, from + Math.floor((Date.now() - t0) / ms) + 1);
          if (n > st.shown.length) { st.shown = target.slice(0, n); updateTyping(b, st); }
          if (st.shown.length >= target.length) { finish(); resolve(); return; }
          setTimeout(tick, Math.min(60, Math.max(16, ms)));
        };
        tick();
      });
    }
    // The armed ↶ survives a re-draw: which block it was on, and until when.
    let armed = { seq: null, until: 0 };

    function rewindButton(seq) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'rewind-btn';
      b.title = 'Rewind this turn';
      b.setAttribute('aria-label', 'Rewind this turn');
      const isArmed = () => armed.seq === seq && Date.now() < armed.until;
      const show = () => {
        b.classList.toggle('armed', isArmed());
        b.textContent = isArmed() ? '↶ Rewind?' : '↶';
      };
      show();
      if (isArmed()) setTimeout(show, armed.until - Date.now());
      b.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (!isArmed()) {
          armed = { seq, until: Date.now() + 4000 };
          show();
          setTimeout(show, 4000);
          return;
        }
        armed = { seq: null, until: 0 };
        b.disabled = true;
        b.textContent = '↶ Rewinding…';
        fetch('/rewind', { method: 'POST', headers })
          .then((r) => { if (!r.ok) throw new Error(String(r.status)); })
          .catch(() => {
            b.disabled = false;
            b.classList.remove('armed');
            b.textContent = '↶ Rewind failed';
            setTimeout(show, 4000);
          });
      });
      return b;
    }

    // ▶ plays the block again; ■ (while it plays) stops it.
    function replayButton(b, playing) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'replay-btn' + (playing ? ' playing' : '');
      btn.textContent = playing ? '■' : '▶';
      const label = playing ? 'Stop' : 'Play this again';
      btn.title = label;
      btn.setAttribute('aria-label', label);
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (voice.replaying && voice.replaying() === b) { voice.stopReplay(); return; }
        // The tap itself can unlock browser audio (a TV reloaded before
        // anyone tapped), so unlock first, then replay.
        Promise.resolve(opts.unlockAudio ? opts.unlockAudio() : null)
          .catch(() => {})
          .then(() => voice.replay(b));
      });
      return btn;
    }

    function render(force) {
      const v = model.view();
      track(v.blocks);
      const sig = signature(v) + '|' + version;
      if (!force && sig === drawn) return;
      drawn = sig;
      // A live block waiting its turn on the voice timeline isn't shown yet.
      const shown = v.blocks.filter((b) => { const st = stateOf(b); return !st || st.started; }).slice(-MAX_BLOCKS);
      const frag = document.createDocumentFragment();
      let lastTurn = null;
      let lastTurnSeq = null;
      shown.forEach((b, i) => {
        const div = document.createElement('div');
        // Every block but the newest is "old" (narration dims; NPC and
        // player lines keep their colours). `history` only means "not spoken".
        const st = stateOf(b);
        const typing = st && !st.done;
        div.className = `block ${blockClass(b)}${i < shown.length - 1 ? ' old' : ''}${typing ? ' typing' : ''}`;
        if (typeof b.seq === 'number') div.dataset.seq = String(b.seq);
        if (st) div.dataset.key = String(st.key);
        div.innerHTML = typing ? partialHTML(b, st.shown) : blockHTML(b);
        if (b.player || b.action) { lastTurn = div; lastTurnSeq = b.seq; }
        frag.appendChild(div);
      });
      if (lastTurn) lastTurn.appendChild(rewindButton(lastTurnSeq));
      // D25: a ▶ on every narration and NPC block that has finished typing.
      if (voice && voice.replay) {
        const playing = voice.replaying ? voice.replaying() : null;
        for (const node of frag.children) {
          const key = node.dataset && node.dataset.key;
          if (!key || node.classList.contains('typing')) continue;
          if (!node.classList.contains('narr') && !node.classList.contains('npc')) continue;
          const b = shown.find((x) => { const st = stateOf(x); return st && String(st.key) === key; });
          // At the end of the last line, not on a line of its own.
          const last = node.lastElementChild;
          if (b) (last && last.tagName === 'P' ? last : node).appendChild(replayButton(b, b === playing));
        }
      }
      if (v.rollCard) {
        const c = v.rollCard;
        const card = document.createElement('div');
        card.className = 'roll-card';
        card.dataset.requestId = String(c.request_id);
        const who = (c.pending && c.pending.length) ? c.pending.join(', ') : (c.characters || []).join(', ');
        const mod = typeof c.modifier === 'number' && c.modifier ? (c.modifier > 0 ? ` +${c.modifier}` : ` ${c.modifier}`) : '';
        card.innerHTML = `<span class="die" aria-hidden="true">d20</span><div><div>${esc(who)}, roll <strong>${esc(c.label || c.spec || 'the dice')}</strong></div>`
          + `<small>${esc((c.spec || '') + mod)}${c.dc ? ` · DC ${esc(c.dc)}` : ''} · roll on your phone, or roll real dice</small></div>`;
        frag.appendChild(card);
      }
      el.replaceChildren(frag);
    }

    // The Host tab's Replay (web app S17): play block `seq` again, unless live
    // voice is speaking (voice.replay's own rule), and tell the host.
    const BUSY = 'the TV is busy, try again';
    function hostReplay(req) {
      const seq = req && req.seq;
      const report = (r) => {
        if (typeof opts.onHostReplay !== 'function') return;
        try { opts.onHostReplay(Object.assign({ seq }, r)); } catch (err) {
          if (typeof console !== 'undefined') console.error('tv feed: host replay report failed', err);
        }
      };
      const b = typeof seq === 'number' ? model.view().blocks.find((x) => x.seq === seq) : null;
      if (!b) { report({ ok: false, message: "the TV doesn't have that line" }); return; }
      if (!voice || typeof voice.replay !== 'function') { report({ ok: false, message: 'the TV has no voice' }); return; }
      if (voice.replaying && voice.replaying() === b) { report({ ok: true }); return; }   // already playing
      if (voice.replay(b)) { report({ ok: true }); return; }
      const why = typeof opts.whyNoReplay === 'function' ? opts.whyNoReplay() : null;
      report({ ok: false, message: why || BUSY });
    }

    render(true);
    let epoch = null;
    return {
      apply(p) {
        if (p && typeof p === 'object' && p.host_replay && typeof p.host_replay === 'object') {
          hostReplay(p.host_replay);
          return;
        }
        // A reconnect to the same server run replays only what was missed,
        // so the voice carries on; a new run (restart), rewind or clear
        // replaces the feed.
        let restarted = false;
        if (p && typeof p === 'object' && p.hello && typeof p.hello === 'object') {
          restarted = epoch !== null && p.hello.epoch !== epoch;
          epoch = p.hello.epoch;
        }
        const replaces = p && typeof p === 'object' && ('rewind' in p || p.clear || restarted);
        if (replaces && voice) settleAll();
        model.apply(p);
        if (replaces && voice) {
          // The rewound log is history: mark it shown, not spoken.
          for (const b of model.view().blocks) if (!reveal.has(b)) reveal.set(b, { key: nextKey++, shown: String(b.text || ''), started: true, done: true });
        }
        render(false);
      },
      render: () => render(true),
      type,
      // Stop the voice and show every block whole (the voice turned off).
      settle() { if (voice) settleAll(); render(true); },
    };
  }

  const api = { makeFeedModel, mount };
  if (root) { root.TV = root.TV || {}; root.TV.feed = api; }
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : null);

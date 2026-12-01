// The quick-build creator (plan S6; spec D15, D16, AC5).
//
// The draft is plain JSON (see web/tests/test_rules_2024.py). The server owns
// the rules: POST /characters/defaults gives a quick-build draft for a class,
// species and background; POST /characters/options says which values each
// field allows for the draft; POST /characters/roll makes a 4d6 roll and keeps
// it in the session; POST /characters validates and saves. The page never
// sends `rolled` — the server puts its own roll in.

// A companion chip applied to a draft (plan S8). Pure: returns a NEW draft
// that differs from `draft` only in chip.field, or null when the options do
// not allow the chip. A one-value field is set; a multi-pick field gains the
// one item (already there: unchanged; list full: the oldest item drops out).
// Kept at top level, with no helpers from the page, so tests can run it alone.
function applyChip(draft, options, chip) {
  if (!chip || typeof chip !== 'object') return null;
  const field = chip.field;
  const value = chip.value;
  const out = JSON.parse(JSON.stringify(draft));
  if (field === 'name') {
    if (typeof value !== 'string' || !value.trim() || value.trim().length > 60) return null;
    out.name = value.trim();
    return out;
  }
  if (field === 'scores' || field === 'increase') return null;
  if (!options || !Object.prototype.hasOwnProperty.call(options, field)) return null;
  const spec = options[field];
  if (!spec || !Array.isArray(spec.values)) return null;
  if (value === null || value === undefined || typeof value === 'object' || typeof value === 'boolean') return null;
  const want = String(value).toLowerCase();
  const hit = spec.values.find((v) => String(v).toLowerCase() === want);
  if (hit === undefined) return null;
  if (spec.pick === 1) {
    out[field] = hit;
    return out;
  }
  const cur = out[field];
  const list = Array.isArray(cur) ? cur : (cur === null || cur === undefined || cur === '' ? [] : [cur]);
  if (list.indexOf(hit) >= 0) return out;
  while (list.length >= spec.pick) list.shift();
  list.push(hit);
  out[field] = list;
  return out;
}

(function () {
  'use strict';

  const boot = JSON.parse(document.getElementById('creator-boot').textContent);
  const form = document.getElementById('creator');
  const errBox = document.getElementById('creator-errors');
  const grid = document.getElementById('abil-grid');
  const moreBody = document.getElementById('more-body');
  const methodNote = document.getElementById('method-note');
  const rollRow = document.getElementById('roll-row');
  const rollBtn = document.getElementById('roll-btn');
  const rollOut = document.getElementById('roll-out');
  const saveBtn = document.getElementById('save-btn');
  const saveNote = document.getElementById('save-note');
  const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';

  const ABILS = ['STR', 'DEX', 'CON', 'INT', 'WIS', 'CHA'];
  const ABIL_NAMES = { STR: 'Strength', DEX: 'Dexterity', CON: 'Constitution',
                       INT: 'Intelligence', WIS: 'Wisdom', CHA: 'Charisma' };
  // Fields drawn by their own controls, not in "More choices".
  const OWN = new Set(['class', 'species', 'background', 'ability_method', 'scores', 'increase', 'name']);
  const KEEP = new Set(['name', 'class', 'species', 'background', 'ability_method', 'scores', 'increase']);
  const PB = boot.point_buy;

  let draft = boot.draft;
  let options = boot.options;
  let rolled = null;             // the server's roll, shown and assigned here only
  let optSeq = 0;
  let trioSeq = 0;
  // Did the player arrange the scores / the background bonus themselves? Then
  // a new class, species or background keeps them; otherwise the new quick
  // build's suggested arrangement is used.
  let scoresTouched = false;
  let increaseTouched = false;

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const sign = (n) => (n >= 0 ? '+' : '−') + Math.abs(n);
  const mod = (s) => Math.floor((s - 10) / 2);

  function post(path, body) {
    return fetch(path, {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf, Accept: 'application/json' },
      body: JSON.stringify(body),
    }).then((r) => r.json().catch(() => ({})).then((j) => ({ ok: r.ok, status: r.status, j })));
  }

  // ── Labels ───────────────────────────────────────────────────────────────
  function fieldLabel(field) {
    const fixed = {
      skills: 'Class skills', cantrips: 'Cantrips', spells: 'Prepared spells',
      spellbook: 'Spellbook', class_equipment: 'Class equipment',
      background_equipment: 'Background equipment', tools: 'Tool proficiencies',
      background_tool: 'Background tool', languages: 'Languages',
      weapon_masteries: 'Weapon masteries', lineage: 'Lineage', size: 'Size',
    };
    if (fixed[field]) return fixed[field];
    const m = field.match(/^(feature|trait|feat|versatile):(.+)$/);
    if (m) {
      const rest = m[2].replace(/_/g, ' ');
      if (m[1] === 'feat') return 'Origin feat: ' + rest;
      if (m[1] === 'versatile') return 'Versatile feat: ' + rest;
      return rest;
    }
    return field.replace(/_/g, ' ').replace(/^./, (c) => c.toUpperCase());
  }

  function valueLabel(field, v) {
    const L = boot.labels || {};
    if (field === 'class_equipment') {
      const t = ((L.class_equipment || {})[draft.class] || {})[v];
      return t ? `${v}: ${t}` : `Package ${v}`;
    }
    if (field === 'background_equipment') {
      const t = ((L.background_equipment || {})[draft.background] || {})[v];
      return t ? `${v}: ${t}` : `Package ${v}`;
    }
    if (ABIL_NAMES[v]) return ABIL_NAMES[v];
    return String(v);
  }

  // ── Ability scores ───────────────────────────────────────────────────────
  // standard and roll: a pool of six values, each ability holds one index.
  function pool() {
    if (draft.ability_method === 'roll') return rolled ? rolled.slice() : null;
    return boot.standard_array.slice();
  }

  // Indices into the pool for each ability, matched from the draft's scores.
  function assignment(p) {
    const used = new Set();
    const out = {};
    ABILS.forEach((a) => {
      const want = draft.scores && draft.scores[a];
      const i = p.findIndex((v, j) => v === want && !used.has(j));
      if (i >= 0) { out[a] = i; used.add(i); }
    });
    ABILS.forEach((a) => {
      if (out[a] != null) return;
      const i = p.findIndex((_, j) => !used.has(j));
      out[a] = i; used.add(i);
    });
    return out;
  }

  // The abilities in the order the draft ranks them (highest score first).
  function priority() {
    const s = draft.scores || {};
    return ABILS.slice().sort((a, b) => (s[b] || 0) - (s[a] || 0));
  }

  function assignRollByPriority() {
    const order = priority();
    const sorted = rolled.slice().sort((a, b) => b - a);
    const scores = {};
    order.forEach((a, i) => { scores[a] = sorted[i]; });
    draft.scores = scores;
  }

  function pbCost() {
    return ABILS.reduce((t, a) => t + (PB.cost[String(draft.scores[a])] ?? 99), 0);
  }

  function finalScore(a) {
    const inc = (draft.increase || {})[a] || 0;
    return (draft.scores[a] || 0) + inc;
  }

  function drawScores() {
    const m = draft.ability_method;
    rollRow.hidden = m !== 'roll';
    if (m === 'standard') methodNote.textContent = 'Use 15, 14, 13, 12, 10 and 8 once each. Pick a score to swap it with another.';
    if (m === 'point_buy') {
      const left = PB.budget - pbCost();
      methodNote.innerHTML = `Scores from 8 to 15. Points left: <b class="${left < 0 ? 'over' : ''}">${left}</b> of ${PB.budget}.`;
    }
    if (m === 'roll') {
      methodNote.textContent = rolled
        ? 'Your roll, highest first by your class’s needs. Pick a score to swap it.'
        : 'Roll four dice six times, keeping the highest three each time. The server rolls.';
      rollBtn.textContent = rolled ? 'Roll again' : 'Roll';
      rollOut.textContent = rolled ? rolled.join(' · ') : '';
    }

    const p = pool();
    if (m === 'roll' && !p) { grid.innerHTML = ''; drawIncrease(); return; }
    const asg = p ? assignment(p) : null;
    grid.innerHTML = ABILS.map((a) => {
      let ctl;
      if (m === 'point_buy') {
        const v = draft.scores[a];
        ctl = `<span class="step"><button type="button" class="st-b" data-pb="${a}" data-d="-1" aria-label="Lower ${ABIL_NAMES[a]}"${v <= 8 ? ' disabled' : ''}>−</button>
          <b class="st-v">${esc(v)}</b>
          <button type="button" class="st-b" data-pb="${a}" data-d="1" aria-label="Raise ${ABIL_NAMES[a]}"${v >= 15 ? ' disabled' : ''}>+</button></span>`;
      } else {
        ctl = `<select data-assign="${a}" aria-label="${ABIL_NAMES[a]} score">${p.map((v, i) =>
          `<option value="${i}"${asg[a] === i ? ' selected' : ''}>${v}</option>`).join('')}</select>`;
      }
      const inc = (draft.increase || {})[a] || 0;
      const fin = finalScore(a);
      return `<div class="abil-row"><span class="abil-k" title="${ABIL_NAMES[a]}">${a}</span>${ctl}
        <span class="abil-fin">${inc ? `<small>+${inc}</small> ` : ''}<b>${fin}</b> <small>(${sign(mod(fin))})</small></span></div>`;
    }).join('');
    drawIncrease();
  }

  // The background's +2/+1 or +1/+1/+1 among its three abilities.
  function drawIncrease() {
    let box = document.getElementById('incr-box');
    const spec = options.increase;
    if (!spec) { if (box) box.remove(); return; }
    if (!box) {
      box = document.createElement('div');
      box.id = 'incr-box';
      box.className = 'incr-box';
      box.dataset.field = 'increase';
      grid.parentNode.insertBefore(box, grid.nextSibling);
    }
    const inc = draft.increase || {};
    box.innerHTML = `<div class="incr-h">${esc(draft.background)} bonus: +2 and +1, or +1 to all three</div>
      <div class="incr-row">${spec.values.map((a) =>
        `<label class="incr"><span>${a}</span><select data-incr="${a}">${[0, 1, 2].map((n) =>
          `<option value="${n}"${(inc[a] || 0) === n ? ' selected' : ''}>+${n}</option>`).join('')}</select></label>`).join('')}</div>
      <span class="field-err" hidden></span>`;
  }

  grid.addEventListener('change', (ev) => {
    const sel = ev.target.closest('select[data-assign]');
    if (!sel) return;
    const p = pool();
    const asg = assignment(p);
    const a = sel.dataset.assign;
    const to = Number(sel.value);
    const other = ABILS.find((b) => b !== a && asg[b] === to);
    if (other) asg[other] = asg[a];
    asg[a] = to;
    const scores = {};
    ABILS.forEach((b) => { scores[b] = p[asg[b]]; });
    draft.scores = scores;
    scoresTouched = true;
    drawScores();
  });

  grid.addEventListener('click', (ev) => {
    const b = ev.target.closest('button[data-pb]');
    if (!b) return;
    const a = b.dataset.pb;
    const v = Math.max(8, Math.min(15, draft.scores[a] + Number(b.dataset.d)));
    draft.scores = Object.assign({}, draft.scores, { [a]: v });
    scoresTouched = true;
    drawScores();
  });

  form.addEventListener('change', (ev) => {
    const s = ev.target.closest('select[data-incr]');
    if (!s) return;
    const inc = Object.assign({}, draft.increase || {});
    const n = Number(s.value);
    if (n) inc[s.dataset.incr] = n; else delete inc[s.dataset.incr];
    draft.increase = inc;
    increaseTouched = true;
    drawScores();
  });

  function setMethod(m) {
    const prev = draft.ability_method;
    draft.ability_method = m;
    if (m === 'standard' && prev !== 'standard') {
      // Keep the ranking, back on the standard array.
      const order = priority();
      const scores = {};
      order.forEach((a, i) => { scores[a] = boot.standard_array[i]; });
      draft.scores = scores;
    }
    if (m === 'point_buy' && prev === 'roll') {
      const order = priority();
      const scores = {};
      order.forEach((a, i) => { scores[a] = boot.standard_array[i]; });   // the array costs exactly 27
      draft.scores = scores;
    }
    if (m === 'roll' && rolled) assignRollByPriority();
    drawScores();
  }

  form.addEventListener('change', (ev) => {
    if (ev.target.name === 'ability_method') setMethod(ev.target.value);
  });

  rollBtn.addEventListener('click', () => {
    rollBtn.disabled = true;
    post('/characters/roll', {}).then(({ ok, j }) => {
      if (!ok || !Array.isArray(j.rolled)) { showErrors([{ field: 'scores', message: 'The roll didn’t go through. Try again.' }]); return; }
      rolled = j.rolled;
      assignRollByPriority();
      clearErrors();
      drawScores();
    }).catch(() => showErrors([{ field: 'scores', message: 'Can’t reach the site. Try again.' }]))
      .finally(() => { rollBtn.disabled = false; });
  });

  // ── More choices ─────────────────────────────────────────────────────────
  function asList(v) { return Array.isArray(v) ? v : (v == null || v === '' ? [] : [v]); }

  // Bring the draft in line with new options: drop fields that no longer
  // apply, drop values that are no longer allowed, and fill new fields.
  function reconcile(prevOpts) {
    Object.keys(draft).forEach((k) => {
      if (!KEEP.has(k) && !options[k]) delete draft[k];
    });
    Object.keys(options).forEach((k) => {
      if (OWN.has(k)) return;
      const spec = options[k];
      const allowed = spec.values.map(String);
      const fresh = !prevOpts || !prevOpts[k] || prevOpts[k].pick !== spec.pick || !(k in draft);
      if (spec.pick === 1) {
        const v = draft[k];
        if (v == null || !allowed.includes(String(v))) draft[k] = spec.values[0];
        return;
      }
      let list = asList(draft[k]).filter((v) => allowed.includes(String(v)));
      if (list.length > spec.pick) list = list.slice(0, spec.pick);
      if (fresh || list.length === 0) {
        spec.values.forEach((v) => { if (list.length < spec.pick && !list.includes(v)) list.push(v); });
      }
      draft[k] = list;
    });
  }

  function drawMore() {
    const keys = Object.keys(options).filter((k) => !OWN.has(k));
    if (!keys.length) { moreBody.innerHTML = '<p class="aside">Nothing else to choose.</p>'; return; }
    moreBody.innerHTML = keys.map((k) => {
      const spec = options[k];
      const label = esc(fieldLabel(k));
      if (spec.pick === 1) {
        return `<label class="field" data-field="${esc(k)}"><span class="field-l">${label}</span>
          <select data-opt="${esc(k)}">${spec.values.map((v) =>
            `<option value="${esc(v)}"${String(draft[k]) === String(v) ? ' selected' : ''}>${esc(valueLabel(k, v))}</option>`).join('')}</select>
          <span class="field-err" hidden></span></label>`;
      }
      const chosen = asList(draft[k]).map(String);
      const full = chosen.length >= spec.pick;
      return `<fieldset class="field picks" data-field="${esc(k)}">
        <legend class="field-l">${label} <small class="count${chosen.length === spec.pick ? '' : ' short'}">${chosen.length} of ${spec.pick}</small></legend>
        <div class="chips">${spec.values.map((v) => {
          const on = chosen.includes(String(v));
          return `<label class="pick${on ? ' on' : ''}"><input type="checkbox" data-multi="${esc(k)}" value="${esc(v)}"${on ? ' checked' : ''}${!on && full ? ' disabled' : ''}><span>${esc(valueLabel(k, v))}</span></label>`;
        }).join('')}</div>
        <span class="field-err" hidden></span></fieldset>`;
    }).join('');
  }

  moreBody.addEventListener('change', (ev) => {
    const t = ev.target;
    if (t.dataset.opt) {
      const spec = options[t.dataset.opt];
      const hit = spec.values.find((v) => String(v) === t.value);
      draft[t.dataset.opt] = hit === undefined ? t.value : hit;
    } else if (t.dataset.multi) {
      const k = t.dataset.multi;
      const spec = options[k];
      let list = asList(draft[k]).slice();
      const hit = spec.values.find((v) => String(v) === t.value);
      if (t.checked) { if (!list.includes(hit)) list.push(hit); } else list = list.filter((v) => String(v) !== t.value);
      draft[k] = list.slice(0, spec.pick);
    } else return;
    refreshOptions();
  });

  function refreshOptions() {
    const seq = ++optSeq;
    return post('/characters/options', { draft: sendable() }).then(({ ok, j }) => {
      if (seq !== optSeq || !ok || !j.options) return;
      const prev = options;
      options = j.options;
      reconcile(prev);
      drawMore();
      drawScores();
    }).catch(() => {});
  }

  // ── Class, species, background ───────────────────────────────────────────
  // A new class, species or background (from its dropdown or a companion
  // chip) keeps the name, the score method, the scores and bonus the player
  // set, and every other pick that is still allowed; only picks the new
  // choice makes invalid go back to the quick-build default.
  function okFor(spec, v) {
    const allowed = spec.values.map(String);
    if (spec.pick === 1) return v != null && !Array.isArray(v) && allowed.includes(String(v));
    return Array.isArray(v) && v.length === spec.pick && new Set(v.map(String)).size === v.length &&
      v.every((x) => allowed.includes(String(x)));
  }

  function changeTrio(name) {
    const seq = ++trioSeq;
    const body = { class: form.elements.class.value, species: form.elements.species.value,
                   background: form.elements.background.value };
    const old = draft;
    return post('/characters/defaults', body).then(({ ok, j }) => {
      if (seq !== trioSeq) return null;
      if (!ok || !j.draft) { showErrors(j.errors || [{ field: name, message: 'That choice isn’t available.' }]); return null; }
      const fallback = j.draft;
      const next = Object.assign({}, fallback);
      next.name = form.elements.name.value;
      next.ability_method = old.ability_method;
      if (scoresTouched) next.scores = Object.assign({}, old.scores);
      if (increaseTouched && old.background === next.background) next.increase = Object.assign({}, old.increase || {});
      Object.keys(old).forEach((k) => { if (!KEEP.has(k) && k in fallback) next[k] = old[k]; });
      draft = next;
      if (draft.ability_method === 'roll' && rolled && !scoresTouched) assignRollByPriority();
      return post('/characters/options', { draft: sendable() }).then((res) => {
        if (seq !== trioSeq) return null;
        if (res.ok && res.j.options) {
          Object.keys(res.j.options).forEach((k) => {
            if (OWN.has(k)) return;
            const spec = res.j.options[k];
            if (!okFor(spec, draft[k]) && okFor(spec, fallback[k])) draft[k] = fallback[k];
          });
        }
        clearErrors();
        options = null;
        return refreshOptions();
      });
    });
  }

  ['class', 'species', 'background'].forEach((name) => {
    form.elements[name].addEventListener('change', () => { changeTrio(name); });
  });

  form.elements.name.addEventListener('input', () => { draft.name = form.elements.name.value; });

  // ── Saving ───────────────────────────────────────────────────────────────
  function sendable() {
    const d = Object.assign({}, draft);
    delete d.rolled;
    return d;
  }

  function clearErrors() {
    errBox.hidden = true;
    errBox.innerHTML = '';
    form.querySelectorAll('.field-err').forEach((e) => { e.hidden = true; e.textContent = ''; });
    form.querySelectorAll('.has-err').forEach((e) => e.classList.remove('has-err'));
  }

  function showErrors(errors) {
    clearErrors();
    const loose = [];
    errors.forEach((e) => {
      const field = e.field === 'rolled' ? 'scores' : e.field;
      const box = form.querySelector(`[data-field="${CSS.escape(field || '')}"]`);
      const slot = box && box.querySelector(':scope > .field-err');
      if (slot) {
        slot.hidden = false;
        slot.textContent = (slot.textContent ? slot.textContent + ' ' : '') + e.message;
        box.classList.add('has-err');
        if (box.closest('details')) box.closest('details').open = true;
      } else loose.push(e);
    });
    errBox.innerHTML = `<p>${errors.length === 1 ? 'One thing to fix' : 'A few things to fix'} before saving:</p><ul>${
      errors.map((e) => `<li>${esc(e.message)}</li>`).join('')}</ul>`;
    errBox.hidden = false;
    errBox.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    draft.name = form.elements.name.value;
    saveBtn.disabled = true;
    saveNote.textContent = 'Saving…';
    post('/characters', { draft: sendable(), personality: form.elements.personality.value,
                          backstory: form.elements.backstory.value }).then(({ ok, j }) => {
      if (ok && j.url) { saveNote.textContent = 'Saved.'; window.location.href = j.url; return; }
      saveNote.textContent = '';
      showErrors(j.errors || [{ field: '', message: 'That didn’t save. Try again.' }]);
    }).catch(() => {
      saveNote.textContent = '';
      showErrors([{ field: '', message: 'Can’t reach the site. Try again.' }]);
    }).finally(() => { saveBtn.disabled = false; });
  });

  // ── The companion panel (companion.js) ─────────────────────────────────
  function flash(field) {
    const box = form.querySelector(`[data-field="${CSS.escape(field)}"]`);
    if (!box) return;
    box.classList.remove('flash');
    void box.offsetWidth;   // restart the animation
    box.classList.add('flash');
  }

  // A tapped chip goes through the same setters the form's own controls use.
  function tapChip(chip) {
    if (!chip) return false;
    if (chip.field === 'personality' || chip.field === 'backstory') {
      const box = form.elements[chip.field];
      if (typeof chip.value !== 'string' || !chip.value.trim()) return false;
      box.value = box.maxLength > 0 ? chip.value.trim().slice(0, box.maxLength) : chip.value.trim();
      flash(chip.field);
      return true;
    }
    const next = applyChip(draft, options, chip);
    if (!next) return false;
    const f = chip.field;
    if (f === 'name') {
      form.elements.name.value = next.name;
      draft.name = next.name;
    } else if (f === 'class' || f === 'species' || f === 'background') {
      form.elements[f].value = next[f];
      changeTrio(f);
    } else if (f === 'ability_method') {
      form.querySelector(`input[name="ability_method"][value="${CSS.escape(next[f])}"]`).checked = true;
      setMethod(next[f]);
    } else {
      draft = next;
      drawMore();
      refreshOptions();
      const more = document.getElementById('more');
      if (more) more.open = true;
    }
    flash(f);
    return true;
  }

  const PLAIN = { name: 'Name', personality: 'Personality', backstory: 'Backstory',
                  class: 'Class', species: 'Species', background: 'Background' };
  function chipLabel(chip) {
    const f = chip.field;
    return { field: PLAIN[f] || fieldLabel(f), value: valueLabel(f, chip.value) };
  }

  window.MyDMCreator = {
    draft: () => sendable(),
    notes: () => ({ personality: form.elements.personality.value, backstory: form.elements.backstory.value }),
    applyChip: tapChip,
    chipLabel,
  };

  // ── Start ────────────────────────────────────────────────────────────────
  form.querySelector(`input[name="ability_method"][value="${draft.ability_method}"]`).checked = true;
  drawMore();
  drawScores();
})();

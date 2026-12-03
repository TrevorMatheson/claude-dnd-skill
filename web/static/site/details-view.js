// The details view (plan S8a; spec D44): the full rules text of a creator
// option, a "What you get" entry or a name on the saved sheet.
//
// One component, two ways of showing:
//   - "sheet": a full-screen dialog (role="dialog", focus moves in, Esc and
//     Close close it, focus goes back to the button that opened it). The
//     creator uses it on a phone; the sheet page uses it everywhere (as a
//     drawer on a wide screen).
//   - "panel": always on screen beside the form; the creator uses it on a
//     wide screen (>= 701px) to show the highlighted option.
// window.TalecastDetails.body(details) draws a rules.details() result (or a plain
// {kind, name, text} entry) as HTML; TalecastDetails.view(el) wires an element.
(function (root) {
  'use strict';

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const ABIL = { STR: 'Strength', DEX: 'Dexterity', CON: 'Constitution',
                 INT: 'Intelligence', WIS: 'Wisdom', CHA: 'Charisma' };
  const abil = (a) => ABIL[a] || a;
  const list = (v) => (Array.isArray(v) ? v : []);
  const KIND = {
    class: 'Class', species: 'Species', lineage: 'Lineage', background: 'Background',
    feat: 'Origin feat', fighting_style: 'Fighting Style', invocation: 'Eldritch Invocation',
    spell: 'Spell', item: 'Equipment', feature: 'Class feature', trait: 'Species trait',
    package: 'Starting equipment',
  };

  function paras(text) {
    return String(text || '').split(/\n+/).filter((t) => t.trim())
      .map((t) => `<p>${esc(t)}</p>`).join('');
  }

  function facts(rows) {
    const shown = rows.filter((r) => r[1] !== null && r[1] !== undefined && r[1] !== '' &&
      !(Array.isArray(r[1]) && !r[1].length));
    if (!shown.length) return '';
    return `<dl class="dv-facts">${shown.map(([k, v]) =>
      `<div><dt>${esc(k)}</dt><dd>${esc(Array.isArray(v) ? v.join(', ') : v)}</dd></div>`).join('')}</dl>`;
  }

  function block(title, inner) {
    return `<section class="dv-block"><h3>${esc(title)}</h3>${inner}</section>`;
  }

  function packages(eq) {
    const opts = list(eq && eq.options);
    if (!opts.length) return '';
    return block('Starting equipment', `<p class="dv-note">Choose ${opts.map((o) => o.id).join(' or ')}.</p>
      <ul class="dv-list">${opts.map((o) => {
        const items = list(o.items).map((it) => (it.qty > 1 ? `${it.qty} × ${it.item}` : it.item));
        if (o.gp) items.push(`${o.gp} GP`);
        return `<li><b>${esc(o.id)}:</b> ${esc(items.join(', ') || 'Nothing')}</li>`;
      }).join('')}</ul>`);
  }

  function slots(sc) {
    const lvl = sc.slot_level || 1;
    return `${sc.slots} level ${lvl}${sc.pact_magic ? ' (Pact Magic)' : ''}`;
  }

  const DRAW = {
    class(d) {
      const p = d.proficiencies || {};
      const tc = p.tool_choice;
      let out = facts([
        ['Hit die', `d${d.hit_die}`],
        ['Primary ability', list(d.primary).map(abil).join(' or ')],
        ['Saving throws', list(d.saves).map(abil)],
        ['Skills', `Choose ${d.skills.count}: ${list(d.skills.options).join(', ')}`],
        ['Armor training', list(p.armor).length ? p.armor : 'None'],
        ['Weapon training', p.weapons],
        ['Tools', tc ? `Choose ${tc.count} ${tc.from}` : (list(p.tools).length ? p.tools : null)],
        ['Weapon mastery', d.weapon_mastery ? `${d.weapon_mastery} kinds of weapon` : null],
      ]);
      out += block('Level 1 features', list(d.features).map((f) =>
        `<div class="dv-feat"><h4>${esc(f.name)}</h4>${paras(f.text)}${f.choice
          ? `<p class="dv-note">Choose ${f.choice.count}: ${esc(f.choice.options.join(', '))}</p>` : ''}</div>`).join(''));
      const sc = d.spellcasting;
      if (sc) {
        out += block('Spellcasting', facts([
          ['Ability', abil(sc.ability)], ['Cantrips', sc.cantrips],
          ['Prepared spells', sc.prepared], ['Spellbook', sc.spellbook ? `${sc.spellbook} level 1 spells` : null],
          ['Spell slots', slots(sc)],
        ]));
      }
      return out + packages(d.equipment);
    },
    species(d) {
      let out = facts([['Size', list(d.size).join(' or ')], ['Speed', `${d.speed} feet`],
                       ['Creature type', d.creature_type]]);
      out += block('Traits', list(d.traits).map((t) =>
        `<div class="dv-feat"><h4>${esc(t.name)}</h4>${paras(t.text)}</div>`).join(''));
      if (d.lineage) {
        out += block(d.lineage.name, list(d.lineage.options).map((o) =>
          `<div class="dv-feat"><h4>${esc(o.name)}</h4>${paras(o.text)}</div>`).join(''));
      }
      return out;
    },
    lineage(d) { return facts([['Species', d.species]]) + paras(d.text); },
    background(d) {
      let out = facts([
        ['Ability scores', list(d.abilities).map(abil)],
        ['Increase', d.ability_increase],
        ['Skills', d.skills], ['Tool', d.tool],
      ]);
      out += block(`Origin feat: ${d.feat.name}`, (d.feat.spell_list
        ? `<p class="dv-note">Spell list: ${esc(d.feat.spell_list)}</p>` : '') + paras(d.feat.text));
      return out + packages(d.equipment);
    },
    spell(d) {
      const lvl = d.level === 0 ? `${d.school} cantrip` : `Level ${d.level} ${d.school}`;
      return facts([
        ['Level', lvl],
        ['Casting time', d.casting_time + (d.ritual ? ' or Ritual' : '')],
        ['Range', d.range], ['Components', d.components],
        ['Duration', (d.concentration ? 'Concentration, ' : '') + d.duration],
        ['Spell lists', d.classes],
      ]) + paras(d.text);
    },
    item(d) {
      const t = d.type ? d.type.charAt(0).toUpperCase() + d.type.slice(1) : null;
      const hasCost = /Cost:/.test(d.text || '');
      return facts([['Type', d.category ? `${d.category} ${d.type}` : t],
                    ['Cost', hasCost ? null : d.cost]]) + paras(d.text);
    },
    package(d) {
      return (d.gp ? facts([['Gold', `${d.gp} GP`]]) : '') + list(d.items).map((it) =>
        `<div class="dv-feat"><h4>${esc(it.qty > 1 ? `${it.name} × ${it.qty}` : it.name)}</h4>${paras(it.text)}</div>`).join('');
    },
  };

  function body(d) {
    if (!d) return '';
    const draw = DRAW[d.kind];
    return draw ? draw(d) : paras(d.text);
  }

  const wideQuery = root.matchMedia ? root.matchMedia('(min-width: 701px)') : { matches: false };
  const isWide = () => !!wideQuery.matches;

  // view(el, {modal}) — modal: 'always' (sheet at every width) or 'phone'
  // (sheet on a phone, panel on a wide screen).
  function view(el, opts) {
    opts = opts || {};
    const kicker = el.querySelector('.dv-kicker');
    const title = el.querySelector('.dv-title');
    const bodyEl = el.querySelector('.dv-body');
    const browse = el.querySelector('.dv-browse');
    const chooseBtn = el.querySelector('.dv-choose');
    const closeBtn = el.querySelector('.dv-close');
    let opener = null;
    let current = null;
    const modalAlways = opts.modal === 'always';

    function sheetMode() { return modalAlways || !isWide(); }

    function setMode() {
      const sheet = sheetMode();
      el.classList.toggle('dv-as-sheet', sheet);
      el.classList.toggle('dv-as-panel', !sheet);
      if (sheet) {
        el.setAttribute('role', 'dialog');
        el.setAttribute('aria-modal', 'true');
        if (!el.classList.contains('open')) el.hidden = true;
      } else {
        el.removeAttribute('role');
        el.removeAttribute('aria-modal');
        el.classList.remove('open');
        document.documentElement.classList.remove('dv-lock');
        el.hidden = false;
      }
    }

    // show({kicker, title, html, browse: [{label, value, on}], onBrowse(value),
    //       choose: {label, disabled, run()} | null})
    function show(c) {
      current = c;
      kicker.textContent = c.kicker || '';
      title.textContent = c.title || '';
      bodyEl.innerHTML = c.html || '';
      bodyEl.scrollTop = 0;
      if (browse) {
        const items = list(c.browse);
        browse.hidden = items.length < 2;
        browse.innerHTML = items.map((b) =>
          `<button type="button" class="dv-opt${b.on ? ' on' : ''}" data-v="${esc(b.value)}" aria-pressed="${b.on ? 'true' : 'false'}">${esc(b.label)}</button>`).join('');
        const on = browse.querySelector('.dv-opt.on');
        if (on && on.scrollIntoView) on.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      }
      if (chooseBtn) {
        chooseBtn.hidden = !c.choose;
        if (c.choose) {
          chooseBtn.textContent = c.choose.label;
          chooseBtn.disabled = !!c.choose.disabled;
        }
      }
    }

    function loading(c) {
      show(Object.assign({}, c, { html: '<p class="dv-loading">Loading the rules…</p>' }));
    }

    function focusables() {
      return Array.from(el.querySelectorAll('button:not([disabled]):not([hidden]), [href], [tabindex]:not([tabindex="-1"])'))
        .filter((n) => n.offsetParent !== null);
    }

    function open(from) {
      if (!sheetMode()) return;
      opener = from || document.activeElement;
      el.hidden = false;
      el.classList.add('open');
      document.documentElement.classList.add('dv-lock');
      (closeBtn || title).focus();
    }

    function close() {
      if (!sheetMode() || el.hidden) return;
      el.classList.remove('open');
      el.hidden = true;
      document.documentElement.classList.remove('dv-lock');
      const back = opener && document.contains(opener) ? opener : (opts.fallbackFocus && opts.fallbackFocus());
      opener = null;
      if (back && back.focus) back.focus();
    }

    function isOpen() { return sheetMode() && !el.hidden; }

    if (closeBtn) closeBtn.addEventListener('click', close);
    el.addEventListener('keydown', (ev) => {
      if (!isOpen()) return;
      if (ev.key === 'Escape') { ev.preventDefault(); close(); return; }
      if (ev.key === 'Tab') {
        const f = focusables();
        if (!f.length) return;
        const first = f[0], last = f[f.length - 1];
        if (ev.shiftKey && document.activeElement === first) { ev.preventDefault(); last.focus(); }
        else if (!ev.shiftKey && document.activeElement === last) { ev.preventDefault(); first.focus(); }
      }
    });
    if (browse) {
      browse.addEventListener('click', (ev) => {
        const b = ev.target.closest('.dv-opt');
        if (b && current && current.onBrowse) current.onBrowse(b.dataset.v);
      });
    }
    if (chooseBtn) {
      chooseBtn.addEventListener('click', () => {
        if (current && current.choose && current.choose.run) current.choose.run();
      });
    }
    if (wideQuery.addEventListener) wideQuery.addEventListener('change', setMode);
    setMode();

    return { show, loading, open, close, isOpen, sheetMode, opener: () => opener };
  }

  root.TalecastDetails = { body, view, esc, KIND, isWide };
})(window);

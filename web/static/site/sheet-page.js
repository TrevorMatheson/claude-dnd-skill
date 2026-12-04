// The sheet page (plan S6; spec D11, AC8): a saved character drawn by the
// phone's own sheet component, read-only. /game-static/phone/sheet.js gives
// PH.sheet; no hooks are set, so there are no pencils, Cast or Use buttons.
//
// Plan S8a (spec D44): every feature, trait, feat, spell and item name opens
// its full rules text. The names come from the element's data-details-src
// (GET /characters/<id>/details.json); each one found on the drawn sheet is
// marked with a data-details attribute and opens the shared details view
// (details-view.js) as a sheet.
(function () {
  'use strict';
  const el = document.getElementById('sheet-body');
  const S = window.PH && window.PH.sheet;
  if (!el || !S) return;
  const D = window.TalecastDetails;
  const dvEl = document.getElementById('details-view');
  const viewer = D && dvEl ? D.view(dvEl, { modal: 'always' }) : null;
  const detailsSrc = el.dataset.detailsSrc;
  let entries = {};

  function fail(text) {
    el.innerHTML = `<p class="placeholder">${S.esc(text)}</p>`;
  }

  const getJson = (url) => fetch(url, { headers: { Accept: 'application/json' }, credentials: 'same-origin' })
    .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))));

  // Turn the names the details list knows into buttons.
  function markNames() {
    const has = (n) => Object.prototype.hasOwnProperty.call(entries, n);
    // Features & traits: "- **Name:** text" bullets, drawn as <b>Name:</b>.
    el.querySelectorAll('.sec-features li > b:first-child').forEach((b) => {
      const name = b.textContent.replace(/:\s*$/, '');
      if (!has(name)) return;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'dn-name';
      btn.setAttribute('data-details', name);
      btn.textContent = name;
      b.replaceWith(btn, document.createTextNode(':'));
    });
    // Spells: the sheet's own spell-name buttons.
    el.querySelectorAll('button.spell-name[data-spell]').forEach((b) => {
      if (has(b.dataset.spell)) b.setAttribute('data-details', b.dataset.spell);
    });
    // Inventory: the item name spans.
    el.querySelectorAll('.items li > .n').forEach((span) => {
      const name = span.textContent;
      if (!has(name)) return;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'n dn-name';
      btn.setAttribute('data-details', name);
      btn.textContent = name;
      span.replaceWith(btn);
    });
  }

  // 6b sheet tabs: under the header card, the drawn sections are sorted into
  // tabs (Actions, Features & traits, Skills, Inventory, Story). Only when the
  // page has the header (.has-hero); otherwise the sheet stays one long list.
  const TABS = [
    { id: 'actions', label: 'Actions', kinds: ['combat', 'attacks', 'slots', 'spells'] },
    { id: 'features', label: 'Features & traits', kinds: ['features'] },
    { id: 'skills', label: 'Skills', kinds: ['saves', 'skills'] },
    { id: 'inventory', label: 'Inventory', kinds: ['inventory'] },
    { id: 'story', label: 'Story', kinds: [] }, // notes and anything else
  ];
  const SHOWN_IN_HERO = new Set(['identity', 'abilities']);

  function makeTabs() {
    const page = el.closest('.sheet-page');
    if (!page || !page.classList.contains('has-hero')) return;
    const secs = Array.from(el.querySelectorAll(':scope > .sec'));
    const panels = TABS.map((t) => ({ ...t, secs: [] }));
    secs.forEach((s) => {
      const kind = s.dataset.kind;
      if (SHOWN_IN_HERO.has(kind)) { s.remove(); return; }
      s.classList.remove('fold', 'unfold'); // a tab shows its sections whole
      (panels.find((p) => p.kinds.includes(kind)) || panels[panels.length - 1]).secs.push(s);
    });
    const used = panels.filter((p) => p.secs.length);
    if (!used.length) return;

    const nav = document.createElement('div');
    nav.className = 'sheet-tabs';
    nav.setAttribute('role', 'tablist');
    nav.setAttribute('aria-label', 'Sheet sections');
    used.forEach((p) => {
      const tab = document.createElement('button');
      tab.type = 'button';
      tab.id = `tab-${p.id}`;
      tab.className = 'sheet-tab';
      tab.setAttribute('role', 'tab');
      tab.setAttribute('aria-controls', `panel-${p.id}`);
      tab.dataset.tab = p.id;
      tab.textContent = p.label;
      nav.appendChild(tab);

      const panel = document.createElement('div');
      panel.id = `panel-${p.id}`;
      panel.className = `sheet-panel panel-${p.id}`;
      panel.setAttribute('role', 'tabpanel');
      panel.setAttribute('aria-labelledby', tab.id);
      panel.tabIndex = 0;
      p.secs.forEach((s) => panel.appendChild(s));
      el.appendChild(panel);
    });
    el.before(nav);
    el.classList.add('tabbed');

    const tabs = Array.from(nav.querySelectorAll('.sheet-tab'));
    function pick(id, focus) {
      tabs.forEach((t) => {
        const on = t.dataset.tab === id;
        t.setAttribute('aria-selected', on ? 'true' : 'false');
        t.tabIndex = on ? 0 : -1;
        document.getElementById(`panel-${t.dataset.tab}`).hidden = !on;
        if (on && focus) t.focus();
        if (on && (t.offsetLeft < nav.scrollLeft || t.offsetLeft + t.offsetWidth > nav.scrollLeft + nav.clientWidth)) nav.scrollLeft = t.offsetLeft - 16; // only the tab row scrolls, not the page
      });
      if (focus !== null && history.replaceState) history.replaceState(null, "", `#${id}`);
    }
    nav.addEventListener('click', (ev) => {
      const t = ev.target.closest('.sheet-tab');
      if (t) pick(t.dataset.tab, false);
    });
    nav.addEventListener('keydown', (ev) => {
      const i = tabs.indexOf(document.activeElement);
      if (i < 0) return;
      let j = null;
      if (ev.key === 'ArrowRight') j = (i + 1) % tabs.length;
      else if (ev.key === 'ArrowLeft') j = (i - 1 + tabs.length) % tabs.length;
      else if (ev.key === 'Home') j = 0;
      else if (ev.key === 'End') j = tabs.length - 1;
      if (j === null) return;
      ev.preventDefault();
      pick(tabs[j].dataset.tab, true);
    });
    const want = location.hash.slice(1);
    pick(used.some((p) => p.id === want) ? want : used[0].id, null);
  }

  getJson(el.dataset.src)
    .then((parsed) => {
      // sheetView() takes the game server's {sheet, editable} shape.
      el.innerHTML = S.html(S.sheetView({ sheet: parsed, editable: [] }));
      makeTabs();
      if (!detailsSrc || !viewer) return null;
      return getJson(detailsSrc).then((body) => {
        entries = (body && body.entries) || {};
        markNames();
      }).catch(() => {});
    })
    .catch(() => fail('This sheet couldn’t be loaded. Try again in a moment.'));

  function openName(btn) {
    const e = entries[btn.dataset.details];
    if (!e) return;
    const shown = e.details || { kind: e.kind, name: e.name, text: e.text };
    const kicker = (D.KIND[e.kind] || 'Rules') + (e.source && e.kind !== 'item' ? ` · ${e.source}` : '');
    viewer.show({ kicker, title: e.name, html: D.body(shown), choose: null });
    viewer.open(btn);
  }

  el.addEventListener('click', (ev) => {
    const named = ev.target.closest('[data-details]');
    if (named && viewer) { ev.preventDefault(); openName(named); return; }
    // Folded sections open and close on a tap of their heading, as on the phone.
    const h = ev.target.closest('.sec.fold > .sec-h');
    if (h && !ev.target.closest('button')) h.parentElement.classList.toggle('unfold');
  });
})();

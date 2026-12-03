// The AI companion panel beside the creator (plan S8; spec D19-D21, AC6, AC7).
//
// The player pitches an idea or asks a question; POST /companion/creator
// sends the conversation and the draft so far, and answers {text, chips} or
// {unavailable: reason}. A reply never changes the character: each chip is a
// tap target, and a tap goes through creator.js (window.TalecastCreator.applyChip,
// built on its applyChip), the same setters the form's own controls use.
// While waiting the panel shows "thinking…"; when the companion is
// unavailable it says why, and the form keeps working by hand.
(function () {
  'use strict';

  const panel = document.getElementById('companion');
  if (!panel) return;
  const log = document.getElementById('companion-log');
  const status = document.getElementById('companion-status');
  const form = document.getElementById('companion-form');
  const input = document.getElementById('companion-input');
  const send = document.getElementById('companion-send');
  const csrf = (document.querySelector('meta[name="csrf-token"]') || {}).content || '';
  const creator = () => window.TalecastCreator;

  const MAX_SENT = 20;          // the newest messages go to the server
  const messages = [];          // [{role, content}] — the conversation so far
  let waiting = false;

  const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

  function setStatus(text, kind) {
    status.hidden = !text;
    status.textContent = text || '';
    status.className = 'companion-status' + (kind ? ' ' + kind : '');
  }

  function addMsg(who, html) {
    const li = document.createElement('li');
    li.className = 'cmsg cmsg-' + who;
    li.innerHTML = html;
    log.appendChild(li);
    li.scrollIntoView({ block: 'nearest' });
    return li;
  }

  function short(text, n) {
    const t = String(text);
    return t.length > n ? t.slice(0, n - 1).trimEnd() + '…' : t;
  }

  function chipButton(chip) {
    const lab = creator() ? creator().chipLabel(chip) : { field: chip.field, value: chip.value };
    const b = document.createElement('button');
    b.type = 'button';
    b.className = 'cchip';
    b.innerHTML = `<span class="cchip-v"><b>${esc(lab.field)}:</b> ${esc(short(lab.value, 90))}</span>
      <span class="cchip-r">${esc(chip.reason)}</span>`;
    b.setAttribute('aria-label', `Use ${lab.field}: ${String(lab.value).replace(/[.!?]$/, '')}. ${chip.reason}`);
    b.addEventListener('click', () => {
      const ok = creator() && creator().applyChip(chip);
      b.classList.toggle('used', !!ok);
      b.classList.toggle('stale', !ok);
      const note = b.querySelector('.cchip-n') || b.appendChild(document.createElement('span'));
      note.className = 'cchip-n';
      note.textContent = ok ? '✓ Filled in' : 'That no longer fits your picks.';
    });
    return b;
  }

  function showReply(j) {
    const li = addMsg('ai', `<p>${esc(j.text)}</p>`);
    const chips = Array.isArray(j.chips) ? j.chips : [];
    if (chips.length) {
      const box = document.createElement('div');
      box.className = 'cchips';
      chips.forEach((c) => box.appendChild(chipButton(c)));
      li.appendChild(box);
      li.scrollIntoView({ block: 'nearest' });
    }
    // The companion sees what it suggested last time.
    const said = chips.length
      ? j.text + '\n(Suggested: ' + chips.map((c) => `${c.field} = ${short(c.value, 60)}`).join('; ') + ')'
      : j.text;
    messages.push({ role: 'assistant', content: said });
  }

  function ask(text) {
    messages.push({ role: 'user', content: text });
    addMsg('me', `<p>${esc(text)}</p>`);
    waiting = true;
    send.disabled = true;
    setStatus('thinking…', 'thinking');
    const notes = creator() ? creator().notes() : {};
    const body = { messages: messages.slice(-MAX_SENT), draft: creator() ? creator().draft() : {},
                   personality: notes.personality || '', backstory: notes.backstory || '' };
    fetch('/companion/creator', {
      method: 'POST',
      credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-CSRFToken': csrf, Accept: 'application/json' },
      body: JSON.stringify(body),
    }).then((r) => r.json().catch(() => ({})).then((j) => ({ ok: r.ok, status: r.status, j })))
      .then(({ ok, status: code, j }) => {
        if (j && typeof j.unavailable === 'string') {
          messages.pop();   // unanswered: not part of the conversation
          const why = j.unavailable.trim().replace(/([^.!?])$/, '$1.');
          setStatus('The companion is unavailable: ' + why + ' You can still finish your character by hand.', 'unavailable');
          return;
        }
        if (!ok || !j || typeof j.text !== 'string') {
          messages.pop();
          setStatus(code === 401 ? 'Sign in again to use the companion.'
            : 'The companion didn’t answer. Try again.', 'unavailable');
          return;
        }
        setStatus('');
        showReply(j);
      })
      .catch(() => {
        messages.pop();
        setStatus('Can’t reach the site. Try again.', 'unavailable');
      })
      .finally(() => { waiting = false; send.disabled = false; });
  }

  form.addEventListener('submit', (ev) => {
    ev.preventDefault();
    const text = input.value.trim();
    if (!text || waiting) return;
    input.value = '';
    ask(text);
  });

  // Enter sends; Shift+Enter makes a new line.
  input.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) {
      ev.preventDefault();
      form.requestSubmit ? form.requestSubmit() : form.dispatchEvent(new Event('submit', { cancelable: true }));
    }
  });
})();

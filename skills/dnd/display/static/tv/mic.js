// Who has the mic, on the TV (Pass the mic spec D6, D7): a small "🎙 Mira"
// badge while someone holds it, with the line beneath it, and how loud the
// narration should be (about 30% while someone talks, full otherwise).
//
// micView() and duckLevel() have no DOM so node can test them; mount() draws
// the badge. tv.js feeds it every `mic` payload from the stream.
(function (root) {
  'use strict';

  const DUCK = 0.3;

  function micView(mic) {
    const holder = String((mic && mic.holder) || '');
    if (!holder) return { show: false, name: '', talking: false, queue: [] };
    const h = holder.toLowerCase();
    const queue = (Array.isArray(mic.queue) ? mic.queue : [])
      .map((n) => String(n || ''))
      .filter((n) => n && n.toLowerCase() !== h);
    return { show: true, name: holder, talking: !!mic.talking, queue };
  }

  // The narration's level while this mic state lasts (D6).
  function duckLevel(mic) {
    return mic && mic.holder && mic.talking ? DUCK : 1;
  }

  function mount(el) {
    function apply(mic) {
      if (!el) return;
      const v = micView(mic);
      el.hidden = !v.show;
      el.classList.toggle('waiting', v.show && !v.talking);
      el.textContent = '';
      if (!v.show) return;
      const badge = root.document.createElement('div');
      badge.className = 'mic-now';
      badge.textContent = v.talking ? `🎙 ${v.name}` : `🎙 ${v.name}'s turn`;
      el.appendChild(badge);
      if (v.queue.length) {
        const line = root.document.createElement('ol');
        line.className = 'mic-line';
        v.queue.forEach((n) => {
          const li = root.document.createElement('li');
          li.textContent = n;
          line.appendChild(li);
        });
        el.appendChild(line);
      }
    }
    if (el) el.hidden = true;
    return { apply };
  }

  const api = { micView, duckLevel, mount, DUCK };
  root.TV = root.TV || {};
  root.TV.mic = api;
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);

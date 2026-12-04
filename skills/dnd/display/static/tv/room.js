// The room code card on the TV (web-app plan S15, spec D22): during a code
// session the server sends {room: {code, join_url}}; the TV shows the code
// large, a QR code of the join URL and the short URL in the bottom-right
// corner. {room: null} or {session_ended: true} hides it.
//
// roomView/makeRoomModel/qrMatrix have no DOM so node can test them; mount()
// draws the card. The QR comes from the vendored /static/vendor/qrcode.js
// (global `qrcode`), loaded before this file.
(function (root) {
  'use strict';

  const HIDDEN = { show: false, code: '', url: '', href: '' };

  // The short URL for the screen: no scheme, no trailing slash.
  function shortUrl(href) {
    return String(href || '').replace(/^https?:\/\//i, '').replace(/\/+$/, '');
  }

  // The short URL split before the code: {base: "host/join/", code: "JQCW"}.
  // mount() puts a <wbr> between them and keeps the code on one line, so a
  // narrow card breaks the URL before the code, never inside it.
  function urlParts(url) {
    const s = String(url || '');
    const i = s.lastIndexOf('/');
    return { base: s.slice(0, i + 1), code: s.slice(i + 1) };
  }

  function roomView(room) {
    if (!room || typeof room !== 'object') return Object.assign({}, HIDDEN);
    const code = String(room.code || '').trim();
    if (!code) return Object.assign({}, HIDDEN);
    const href = String(room.join_url || '');
    return { show: true, code, url: shortUrl(href), href };
  }

  function makeRoomModel() {
    let room = null;
    return {
      apply(p) {
        if (!p || typeof p !== 'object') return;
        if ('room' in p) room = p.room && typeof p.room === 'object' ? Object.assign({}, p.room) : null;
        if (p.session_ended === true) room = null;
      },
      view() { return roomView(room); },
    };
  }

  function qrLib() {
    if (root && typeof root.qrcode === 'function') return root.qrcode;
    if (typeof qrcode === 'function') return qrcode;   // eslint-disable-line no-undef
    throw new Error('room.js: /static/vendor/qrcode.js is not loaded');
  }

  // Square boolean matrix, true = dark module. Error correction M: a TV
  // across the room is read from a distance, not through damage.
  function qrMatrix(text) {
    const qr = qrLib()(0, 'M');
    qr.addData(String(text));
    qr.make();
    const n = qr.getModuleCount(), m = [];
    for (let r = 0; r < n; r++) {
      const row = [];
      for (let c = 0; c < n; c++) row.push(!!qr.isDark(r, c));
      m.push(row);
    }
    return m;
  }

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const QUIET = 4;   // the standard 4-module quiet zone, drawn light

  function qrSvg(matrix) {
    const n = matrix.length, size = n + QUIET * 2;
    const svg = document.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('viewBox', `0 0 ${size} ${size}`);
    svg.setAttribute('shape-rendering', 'crispEdges');
    svg.setAttribute('class', 'room-qr');
    svg.setAttribute('aria-hidden', 'true');
    const bg = document.createElementNS(SVG_NS, 'rect');
    bg.setAttribute('width', size); bg.setAttribute('height', size);
    bg.setAttribute('class', 'room-qr-bg');
    let d = '';
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) if (matrix[r][c]) d += `M${c + QUIET} ${r + QUIET}h1v1h-1z`;
    }
    const path = document.createElementNS(SVG_NS, 'path');
    path.setAttribute('d', d);
    path.setAttribute('class', 'room-qr-dark');
    svg.append(bg, path);
    return svg;
  }

  function mount(el) {
    const model = makeRoomModel();
    let drawn = null;   // the href the card shows, so a repeat payload is free

    function render() {
      const v = model.view();
      el.hidden = !v.show;
      if (!v.show) { drawn = null; el.replaceChildren(); return; }
      const key = v.code + '\n' + v.href;
      if (key === drawn) return;
      drawn = key;
      const card = document.createElement('div');
      card.className = 'room-card';
      if (v.href) {
        try { card.appendChild(qrSvg(qrMatrix(v.href))); } catch (err) { console.error('tv: room QR failed', err); }
      }
      const text = document.createElement('div');
      text.className = 'room-text';
      const label = document.createElement('span');
      label.className = 'room-label';
      label.textContent = 'Join the game';
      const code = document.createElement('span');
      code.className = 'room-code';
      code.textContent = v.code;
      text.append(label, code);
      if (v.url) {
        const url = document.createElement('span');
        url.className = 'room-url';
        const parts = urlParts(v.url);
        const tail = document.createElement('span');
        tail.className = 'room-url-code';
        tail.textContent = parts.code;
        url.append(parts.base, document.createElement('wbr'), tail);
        text.appendChild(url);
      }
      card.appendChild(text);
      el.setAttribute('aria-label', `Room code ${v.code.split('').join(' ')}` + (v.url ? `, join at ${v.url}` : ''));
      el.replaceChildren(card);
    }

    render();
    return { apply(p) { model.apply(p); render(); }, render };
  }

  const api = { roomView, urlParts, makeRoomModel, qrMatrix, mount };
  if (root) { root.TV = root.TV || {}; root.TV.room = api; }
  if (typeof module !== 'undefined') module.exports = api;
})(typeof window !== 'undefined' ? window : null);

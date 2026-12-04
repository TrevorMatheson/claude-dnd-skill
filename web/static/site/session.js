// The session page (plan S14): copy the share link, and draw its QR code.
// The QR library is the game's static/vendor/qrcode.js (a qrcode(type, level)
// facade, MIT), served at /game-static/vendor/qrcode.js. Without it the page still
// works, just with no QR code.
(function () {
  'use strict';
  const page = document.querySelector('.session-page');
  if (!page) return;
  const url = page.dataset.joinUrl;

  const copyBtn = document.getElementById('session-copy');
  const said = document.getElementById('session-copied');
  const link = document.getElementById('session-link');

  function selectLink() {
    const range = document.createRange();
    range.selectNodeContents(link);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  }

  function legacyCopy() {
    const ta = document.createElement('textarea');
    ta.value = url;
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    ta.remove();
    return ok;
  }

  function tell(text) {
    if (said) said.textContent = text;
    if (copyBtn) {
      copyBtn.textContent = text === 'Link copied.' ? 'Copied' : 'Copy';
      setTimeout(() => { copyBtn.textContent = 'Copy'; }, 2000);
    }
  }

  if (copyBtn) {
    copyBtn.addEventListener('click', async () => {
      let ok = false;
      // The clipboard API needs a secure page (https or localhost).
      if (navigator.clipboard && window.isSecureContext) {
        try { await navigator.clipboard.writeText(url); ok = true; } catch (e) { ok = false; }
      }
      if (!ok) ok = legacyCopy();
      if (ok) tell('Link copied.');
      else { selectLink(); tell('Press Ctrl+C (or long-press) to copy the link.'); }
    });
  }

  // An SVG of the matrix: one path, a 2-module quiet zone.
  function svgFor(qr) {
    const n = qr.getModuleCount();
    const q = 2;
    let d = '';
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        if (qr.isDark(r, c)) d += 'M' + (c + q) + ' ' + (r + q) + 'h1v1h-1z';
      }
    }
    const size = n + 2 * q;
    return '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ' + size + ' ' + size +
      '" shape-rendering="crispEdges"><rect width="100%" height="100%" fill="#fff"/>' +
      '<path fill="#000" d="' + d + '"/></svg>';
  }

  function drawQr() {
    const box = document.getElementById('session-qr');
    if (!box || typeof window.qrcode !== 'function') return false;
    try {
      const qr = window.qrcode(0, 'M');
      qr.addData(url);
      qr.make();
      box.innerHTML = svgFor(qr);
      box.hidden = false;
      return true;
    } catch (e) {
      return false;
    }
  }

  if (!drawQr()) window.addEventListener('load', drawQr, { once: true });
})();

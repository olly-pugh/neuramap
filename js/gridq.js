/* ═══════════════════════════════════════════════════════════════
   GridQ hand-off — the "Size a battery here" link shared by the map's site card and sizing.html.
   GridQ (branch neura/gridq, gridq/src/gridq/app/) is a separate FastAPI app; this static site only
   links to it. Base URL: localStorage 'neura_gridq_url' (this browser) → window.NEURA_GRIDQ_URL
   (js/config.js) → none. With none, render() shows the honest "not hosted yet" state.
   Query parameters reuse GridQ's own wizard field names where one exists (site_name, latitude,
   longitude, dno_region); NeuraMap context travels as nm_* fields.
   ═══════════════════════════════════════════════════════════════ */
(function () {
  'use strict';
  const KEY = 'neura_gridq_url';
  const CMD = 'cd gridq && PYTHONPATH=src python -m uvicorn gridq.app.app:app --port 8000';
  const PATH = '/new-quote';
  const esc = s => String(s ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

  function readLocal() { try { return (localStorage.getItem(KEY) || '').trim(); } catch (e) { return ''; } }
  function get() {
    const local = readLocal();
    if (local) return { url: local, source: 'browser' };
    const cfg = String(window.NEURA_GRIDQ_URL || '').trim();
    if (cfg) return { url: cfg.replace(/\/+$/, ''), source: 'config' };
    return { url: '', source: '' };
  }
  function normalise(raw) {
    let v = String(raw || '').trim();
    if (!v) return { error: 'Enter a URL, e.g. http://localhost:8000' };
    if (!/^[a-z]+:\/\//i.test(v)) v = 'http://' + v;
    let u;
    try { u = new URL(v); } catch (e) { return { error: 'That is not a URL.' }; }
    if (u.protocol !== 'http:' && u.protocol !== 'https:') return { error: 'Only http:// or https:// URLs.' };
    return { url: (u.origin + u.pathname).replace(/\/+$/, '') };
  }
  function set(raw) {
    const n = normalise(raw);
    if (n.error) return n;
    try { localStorage.setItem(KEY, n.url); } catch (e) { return { error: 'This browser blocks local storage, so the URL cannot be remembered.' }; }
    window.dispatchEvent(new CustomEvent('gridq:change'));
    return n;
  }
  function clear() {
    try { localStorage.removeItem(KEY); } catch (e) { /* nothing stored */ }
    window.dispatchEvent(new CustomEvent('gridq:change'));
  }
  function query(params) {
    const q = new URLSearchParams();
    Object.entries(Object.assign({ source: 'neuramap' }, params || {})).forEach(([k, v]) => {
      if (v !== null && v !== undefined && v !== '' && !(typeof v === 'number' && !isFinite(v))) q.set(k, String(v));
    });
    return q.toString();
  }
  function handoffUrl(params, base) {
    const b = base || get().url;
    return b ? `${b}${PATH}?${query(params)}` : '';
  }
  // the fields we can hand over, labelled for people
  const LABELS = { site_name: 'Site / node', nm_cc: 'Market', nm_kv: 'Voltage (kV)', latitude: 'Latitude', longitude: 'Longitude',
    nm_headroom_mw: 'Published headroom (MW)', nm_deliverable_mw: 'Deliverable after upstream check (MW)', nm_measured_min_headroom_mw: 'Measured min headroom (MW)',
    dno_region: 'DNO', nm_operator: 'Operator' };
  function fieldList(params) {
    const rows = Object.keys(LABELS).filter(k => params && params[k] !== undefined && params[k] !== null && params[k] !== '');
    if (!rows.length) return '';
    return `<dl class="gq-fields">${rows.map(k => `<dt>${LABELS[k]}</dt><dd>${esc(params[k])}</dd>`).join('')}</dl>`;
  }
  async function copy(text, btn) {
    let ok = false;
    try { await navigator.clipboard.writeText(text); ok = true; } catch (e) {
      try { const t = document.createElement('textarea'); t.value = text; document.body.appendChild(t); t.select(); ok = document.execCommand('copy'); t.remove(); } catch (e2) { ok = false; }
    }
    if (btn) { const o = btn.textContent; btn.textContent = ok ? 'Copied' : 'Copy failed'; setTimeout(() => { btn.textContent = o; }, 1400); }
  }

  /* render(el, params, opts) — fills `el` with the hand-off block and keeps it current when the URL changes.
     opts.compact: site-card layout (fields collapsed) · opts.moreHref: link to the full sizing page */
  function render(el, params, opts) {
    el._gqParams = params || {}; el._gqOpts = opts || {};
    const draw = () => {
      const params = el._gqParams, opts = el._gqOpts;
      const g = get();
      let h = '';
      if (g.url) {
        // compact (site card): the card's sticky footer already carries the primary "Size a battery here" link
        if (!opts.compact) h += `<a class="btn btn-primary gq-go" href="${esc(handoffUrl(params))}" target="_blank" rel="noopener">Size a battery here in GridQ ↗</a>`;
        h += `<p class="gq-note">Opens GridQ's New Quote at <span class="num">${esc(g.url)}</span> ` +
          `(${g.source === 'browser' ? 'set in this browser' : 'workbench config'}). The node's details ride along in the link; ` +
          `GridQ's wizard does not read them yet, so copy them across. You'll still need the site's postcode, connection (MIC) and load data.</p>`;
        h += opts.compact ? `<details class="gq-more"><summary>Fields sent</summary>${fieldList(params)}</details>` : fieldList(params);
        h += `<div class="gq-row">` +
          `<button type="button" class="btn btn-sm gq-copylink">Copy GridQ link</button>` +
          (g.source === 'browser' ? `<button type="button" class="btn btn-sm btn-ghost gq-clear">Forget this URL</button>` : '') +
          `</div>`;
      } else {
        h += `<div class="gq-off"><div class="gq-off-head"><span class="nm-chip warn"><span class="dot"></span>not hosted</span>` +
          `<b>GridQ isn't hosted yet — run it locally</b></div>` +
          `<p class="gq-note">From a checkout of the <span class="num">neura/gridq</span> branch:</p>` +
          `<div class="nm-code"><code>${esc(CMD)}</code><button type="button" class="btn btn-sm gq-copycmd" aria-label="Copy the command">Copy</button></div>` +
          `<form class="gq-form"><label class="gq-lbl" for="${opts.idPrefix || 'gq'}Url">Then point this browser at it</label>` +
          `<div class="gq-row"><input id="${opts.idPrefix || 'gq'}Url" class="gq-input" type="url" inputmode="url" placeholder="http://localhost:8000" value="http://localhost:8000" autocomplete="off" spellcheck="false">` +
          `<button type="submit" class="btn btn-sm btn-primary">Use this URL</button></div>` +
          `<p class="gq-err" role="alert" hidden></p></form>` +
          `<p class="gq-note">Saved in this browser only. A hosted GridQ goes in <span class="num">js/config.js</span> for everyone.</p></div>`;
        h += opts.compact ? `<details class="gq-more"><summary>Fields that will be sent</summary>${fieldList(params)}</details>` : fieldList(params);
      }
      if (opts.moreHref) h += `<a class="gq-morelink" href="${esc(opts.moreHref)}">About battery sizing (GridQ) →</a>`;
      el.innerHTML = h;
      const q = s => el.querySelector(s);
      if (q('.gq-copylink')) q('.gq-copylink').onclick = e => copy(handoffUrl(params), e.currentTarget);
      if (q('.gq-clear')) q('.gq-clear').onclick = () => clear();
      if (q('.gq-copycmd')) q('.gq-copycmd').onclick = e => copy(CMD, e.currentTarget);
      if (q('.gq-form')) q('.gq-form').onsubmit = e => {
        e.preventDefault();
        const r = set(q('.gq-input').value);
        if (r.error) { const er = q('.gq-err'); er.hidden = false; er.textContent = r.error; }
      };
    };
    draw();
    if (!el._gqBound) { el._gqBound = true; window.addEventListener('gridq:change', () => { if (el.isConnected) draw(); }); }
  }

  window.NeuraGridq = { get, set, clear, handoffUrl, render, query, CMD, KEY };
})();

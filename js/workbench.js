/* ═══════════════════════════════════════════════════════════════
   Workbench layer for the map page (index.html). Loaded after app.js, atlas.js and loadgrowth.js.
   Like atlas.js it wraps app.js functions at load instead of editing them:
     · site card — every node popup (marker click, search, ranks, pipeline, permalinks all go through
       popup()) opens in a docked card with next steps, including the GridQ hand-off
     · map views from the URL hash: #view=gb, #view=funnel, #methodology (and the nav's links to them)
     · legend show/hide, mode hint, summary figure on the collapsed capacity section
   Nothing here changes a figure: the card shows exactly what popup() renders.
   ═══════════════════════════════════════════════════════════════ */
(function () {
  'use strict';
  const $ = id => document.getElementById(id);
  const card = $('siteCard'), body = $('scBody'), foot = $('scFoot'), eyebrow = $('scEyebrow');
  const area = $('mapArea');
  let current = null;          // { cc, p }
  let selMarker = null;

  /* ── site card ─────────────────────────────────────────── */
  const popup0 = popup;
  popup = function (p, srcs, cc) {                                                  // eslint-disable-line no-func-assign
    return `<div class="pp-site" data-cc="${esc(cc || '')}" data-n="${esc(p.n)}" data-lat="${p.lat}" data-lon="${p.lon}">` +
      popup0.apply(this, arguments) + '</div>';
  };

  function findNode(cc, n, lat, lon) {
    const nodes = (COUNTRIES[cc] && COUNTRIES[cc].nodes) || [];
    return nodes.find(x => x.n === n && Math.abs(x.lat - lat) < 1e-6 && Math.abs(x.lon - lon) < 1e-6) || nodes.find(x => x.n === n);
  }
  function layerLabel(cc, p) {
    const L_ = ((COUNTRIES[cc] || {}).layers || []).find(x => x.id === p.lay);
    return L_ ? L_.label : '';
  }
  function gridqParams(cc, p) {
    const g = cc === 'GB' && typeof nodeCtx !== 'undefined' && nodeCtx ? nodeCtx.gb[p.n] : null;
    const s0 = COUNTRIES[cc] && COUNTRIES[cc].srcs && COUNTRIES[cc].srcs[p.lay] && COUNTRIES[cc].srcs[p.lay][p.si || 0];
    return {
      site_name: p.n,
      latitude: p.lat != null ? Number(p.lat).toFixed(5) : '',
      longitude: p.lon != null ? Number(p.lon).toFixed(5) : '',
      dno_region: g && g.dno ? g.dno : '',
      nm_cc: cc,
      nm_kv: p.kv || '',
      // only demand headroom is handed over as headroom; queued and generation-proxy figures are not
      nm_headroom_mw: p.kind === 'demand' && p.mw != null ? p.mw : '',
      nm_deliverable_mw: g && g.up === 'tight' && g.eff_mw != null ? g.eff_mw : '',
      nm_measured_min_headroom_mw: p.meas && p.meas.min_headroom_mw != null ? p.meas.min_headroom_mw.toFixed(1) : '',
      nm_operator: s0 && s0.op ? s0.op : '',
    };
  }
  const permalink = (cc, p) => `${location.origin}${location.pathname}#cc=${cc}&n=${encodeURIComponent(p.n)}`;

  function renderCard() {
    if (!current) return;
    const { cc, p } = current;
    const c = COUNTRIES[cc] || {};
    eyebrow.textContent = ['Site card', c.name || cc, layerLabel(cc, p)].filter(Boolean).join(' · ');
    const pinned = typeof pins !== 'undefined' && pins.some(x => x.cc === cc && x.n === p.n);
    const canScreen = p.kind === 'demand' && p.mw >= 5;
    const params = gridqParams(cc, p);
    const gq = NeuraGridq.get();
    // body: everything we know (exactly what the popup showed), then the battery-sizing hand-off
    body.innerHTML = `<div class="sc-known">${popup0(p, c.srcs, cc)}</div>` +
      `<section class="sc-next" id="scSizing" aria-labelledby="scSizingH"><h3 id="scSizingH">Battery sizing · GridQ</h3><div id="scGridq"></div></section>`;
    NeuraGridq.render($('scGridq'), params, { compact: true, idPrefix: 'sc', moreHref: 'sizing.html?' + NeuraGridq.query(params) });
    // footer: the next steps, always in view
    let f = gq.url
      ? `<a class="btn btn-primary sc-main" href="${esc(NeuraGridq.handoffUrl(params))}" target="_blank" rel="noopener">Size a battery here ↗</a>`
      : `<button type="button" class="btn btn-primary sc-main" data-sc="size">Size a battery here</button>`;
    f += `<div class="sc-row">`;
    if (canScreen && !dealMode) f += `<button type="button" class="btn btn-sm" data-sc="funnel">Screen in funnel</button>`;
    if (canScreen && !dealMode) f += `<button type="button" class="btn btn-sm" data-sc="pin">${pinned ? '✓ In pipeline' : '★ Pipeline'}</button>`;
    f += `<button type="button" class="btn btn-sm" data-sc="zoom">Zoom</button>`;
    f += `<button type="button" class="btn btn-sm" data-sc="link">Copy link</button>`;
    f += `</div>`;
    foot.innerHTML = f;
    foot.querySelectorAll('[data-sc]').forEach(b => { b.onclick = () => act(b.dataset.sc, b); });
  }
  function act(what, btn) {
    if (!current) return;
    const { cc, p } = current;
    if (what === 'size') {
      const sec = $('scSizing');
      sec.scrollIntoView({ block: 'start', behavior: 'smooth' });
      sec.classList.remove('flash'); void sec.offsetWidth; sec.classList.add('flash');
      const inp = sec.querySelector('input'); if (inp) setTimeout(() => inp.focus({ preventScroll: true }), 350);
      return;
    }
    if (what === 'zoom') map.flyTo([p.lat, p.lon], Math.max(map.getZoom(), 11), { duration: 0.9 });
    else if (what === 'funnel') { setMode('deal'); renderCard(); }
    else if (what === 'pin') {
      if (pins.some(x => x.cc === cc && x.n === p.n)) removePin(cc, p.n); else addPin(cc, p);
      renderCard();
    } else if (what === 'link') {
      const t = permalink(cc, p);
      const done = ok => { btn.textContent = ok ? 'Copied' : 'Copy failed'; setTimeout(() => { btn.textContent = 'Copy link'; }, 1400); };
      try { navigator.clipboard.writeText(t).then(() => done(true), () => done(false)); } catch (e) { done(false); }
    }
  }
  function select(p) {
    if (selMarker) { map.removeLayer(selMarker); selMarker = null; }
    if (!p || p.lat == null) return;
    selMarker = L.marker([p.lat, p.lon], {
      icon: L.divIcon({ className: 'sc-sel', iconSize: [34, 34], iconAnchor: [17, 17], html: '<span></span>' }),
      interactive: false, keyboard: false, zIndexOffset: 1000,
    }).addTo(map);
  }
  let moving = false;
  map.on('movestart', () => { moving = true; });
  map.on('moveend', () => { moving = false; });
  // keep the chosen node in sight: pan it out from under the docked card (right side) or the phone sheet (bottom)
  function reveal(p) {
    if (!isFinite(p.lat) || !isFinite(p.lon)) return;
    // a search result flies to the node first: wait for the flight to land rather than cutting it short
    if (moving) { map.once('moveend', () => { if (current && current.p === p) reveal(p); }); return; }
    requestAnimationFrame(() => {
      const pt = map.latLngToContainerPoint([p.lat, p.lon]), sz = map.getSize();
      const mr = $('map').getBoundingClientRect(), cr = card.getBoundingClientRect();
      const sheet = cr.width >= mr.width - 4;          // phone: full-width bottom sheet
      if (sheet) {
        const free = Math.max(80, cr.top - mr.top);     // visible map height above the sheet
        if (pt.y > free - 24 || pt.y < 24) map.panBy([0, pt.y - free / 2]);
      } else {
        const free = Math.max(120, cr.left - mr.left);  // visible map width left of the card
        if (pt.x > free - 24 || pt.x < 24 || pt.y < 24 || pt.y > sz.y - 24) map.panBy([pt.x - free / 2, pt.y - sz.y / 2]);
      }
    });
  }
  function openCard(cc, p) {
    current = { cc, p };
    renderCard();
    card.hidden = false;
    area.classList.add('card-open');
    select(p);
    reveal(p);
    try { history.replaceState(null, '', `#cc=${cc}&n=${encodeURIComponent(p.n)}`); } catch (e) { /* file:// */ }
    card.focus({ preventScroll: true });
  }
  function closeCard() {
    if (card.hidden) return;
    card.hidden = true; current = null;
    area.classList.remove('card-open');
    select(null);
    if (/^#cc=/.test(location.hash)) { try { history.replaceState(null, '', location.pathname + location.search); } catch (e) { /* ignore */ } }
  }
  $('scClose').onclick = closeCard;
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || card.hidden) return;
    if (!$('methModal').hidden) return;                              // the dialog closes first
    if (document.activeElement && document.activeElement.id === 'search') return;
    closeCard();
  });
  // node popups become the card: hide the bubble (CSS), close it next frame, open the card
  map.on('popupopen', e => {
    const el = e.popup.getElement();
    const site = el && el.querySelector('.pp-site');
    if (!site) return;
    const p = findNode(site.dataset.cc, site.dataset.n, +site.dataset.lat, +site.dataset.lon);
    setTimeout(() => map.closePopup(e.popup), 0);
    if (p) openCard(site.dataset.cc, p);
  });
  // mode, target, duration and colour changes re-render the card so its firming block stays current
  let rq = 0;
  const refresh = () => { cancelAnimationFrame(rq); rq = requestAnimationFrame(renderCard); };
  const legend0 = renderLegend;
  renderLegend = function () { legend0.apply(this, arguments); refresh(); };       // eslint-disable-line no-func-assign
  const rank0 = renderDealRank;
  renderDealRank = function () { rank0.apply(this, arguments); refresh(); };       // eslint-disable-line no-func-assign
  const pipe0 = renderPipeline;
  renderPipeline = function () { pipe0.apply(this, arguments); refresh(); };       // eslint-disable-line no-func-assign

  window.addEventListener('gridq:change', refresh);

  /* ── mode hint ─────────────────────────────────────────── */
  const HINT = {
    explore: 'Raw data: every published layer, switched on per market in the matrix below.',
    deal: 'Neura funnel: every demand node ≥5 MW in loaded markets, scored for the target load and battery below. Layer toggles are ignored in this mode.',
  };
  const setMode0 = setMode;
  setMode = function (mode) {                                                       // eslint-disable-line no-func-assign
    setMode0.apply(this, arguments);
    $('modeHint').textContent = HINT[mode] || '';
  };
  document.querySelectorAll('#modeSeg button').forEach(b => { b.onclick = () => setMode(b.dataset.mode); });
  const toFunnel = $('methToFunnel');
  if (toFunnel) toFunnel.onclick = () => { $('methClose').click(); setMode('deal'); };

  /* ── collapsed capacity section: keep its headline figure visible in the header ── */
  const kpis = $('kpis'), kpiSum = $('kpiSum');
  const sum = () => {
    const b = kpis.querySelector('.kpi b'), s = kpis.querySelector('.kpi span:not(.unit)');
    kpiSum.textContent = b ? `· ${b.textContent.replace(/([0-9.,]+)\s*/, '$1 ')}${s ? ', ' + s.textContent.replace(/^new load · /, '') : ''}` : '';
  };
  new MutationObserver(sum).observe(kpis, { childList: true, subtree: true });
  sum();

  /* ── legend show / hide ────────────────────────────────── */
  const lgBtn = $('legendToggle');
  const setLegend = on => {
    area.classList.toggle('legend-off', !on);
    lgBtn.setAttribute('aria-expanded', on ? 'true' : 'false');
    lgBtn.textContent = on ? 'Hide legend' : 'Legend';
  };
  let lgPref = null;
  try { lgPref = localStorage.getItem('nm_legend'); } catch (e) { /* storage blocked */ }
  setLegend(lgPref ? lgPref === 'on' : !window.matchMedia('(max-width:760px)').matches);
  lgBtn.onclick = () => {
    const on = area.classList.contains('legend-off');
    setLegend(on);
    try { localStorage.setItem('nm_legend', on ? 'on' : 'off'); } catch (e) { /* not remembered */ }
  };

  /* ── keep substations clickable ──
     Node markers share one canvas with the Atlas DNO area polygons, and on a canvas the last-drawn shape
     takes the click. atlas.js sinks its polygons only when they are already on the map, so depending on
     the order layers are switched on, an area could sit over the nodes and swallow every node click.
     After any polygon is added, bring the visible node markers back to the top (debounced). */
  // Layers drawn without an explicit renderer (atlas.js's DNO GSP areas and a few Atlas overlays) otherwise
  // make Leaflet create a second, default canvas stacked above the shared one; that canvas swallows every
  // click inside a GSP area, nodes included. atlas.js already assumes one shared renderer, so make it so.
  if (typeof CANVAS !== 'undefined' && !map.options.renderer) map.options.renderer = CANVAS;
  let raiseT = 0;
  function raiseNodes() {
    clearTimeout(raiseT);
    raiseT = setTimeout(() => { nodeMarkers.forEach(x => { if (x.marker.bringToFront && map.hasLayer(x.marker)) x.marker.bringToFront(); }); }, 150);
  }
  map.on('layeradd', e => { if (e.layer instanceof L.Polygon) raiseNodes(); });

  /* ── views from the hash, and the nav's same-page links ── */
  const GB_BOUNDS = [[49.8, -8.7], [60.9, 1.8]];
  async function gbView() {
    toast('Opening GB screening…', { spin: true });
    try { await marketsReady; } catch (e) { /* carry on with what loaded */ }
    if (!COUNTRIES.GB) {
      const mf = MANIFEST.find(m => m.cc === 'GB');
      if (mf) await loadCountry('GB', mf.data_url, { quiet: true });
    }
    // GB demand nodes (so substations are clickable) and the Neura Atlas constraint layers
    ['row_GB_transmission', 'row_GB_distribution', 'row_GB_atlas'].forEach(id => {
      const box = $(id);
      if (box && !box.checked) box.click();
    });
    if (dealMode) setMode('explore');
    map.flyToBounds(GB_BOUNDS, { padding: [24, 24], duration: 1.0 });
    const acc = $('accLayers'); if (acc && !acc.classList.contains('open')) acc.querySelector('.acc-head').click();
    // scroll the side panel only (scrollIntoView would also nudge the page and shift the map under the cursor)
    setTimeout(() => {
      const a = $('atlasCard'), pnl = $('panel');
      if (a && !a.hidden && pnl) pnl.scrollBy({ top: a.getBoundingClientRect().top - pnl.getBoundingClientRect().top - 8, behavior: 'smooth' });
    }, 400);
    toast('GB screening: demand nodes and Atlas constraint layers on. Click a substation for its site card.', { ttl: 5200 });
  }
  const meth = $('methModal');
  function openMethodology() {
    if (meth.hidden) $('methBtn').click();
    NeuraShell.setActive('method');
  }
  // the dialog closes through app.js; when it does, the highlight goes back and the hash is dropped so the link works again
  new MutationObserver(() => {
    if (meth.hidden && NeuraShell.active === 'method') {
      NeuraShell.setActive(viewKey());
      if (location.hash === '#methodology') { try { history.replaceState(null, '', location.pathname + location.search); } catch (e) { /* ignore */ } }
    }
  }).observe(meth, { attributes: true, attributeFilter: ['hidden'] });
  let lastView = 'map';
  const viewKey = () => lastView;
  function applyHash(hash) {
    const h = (hash || '').replace(/^#/, '');
    if (h === 'methodology') { openMethodology(); return; }
    const hp = new URLSearchParams(h), v = hp.get('view'), q = hp.get('q');
    if (q) {   // #q=… (from the command palette on another page): run the map's own search
      const se = $('search');
      if (se) { se.value = q; se.dispatchEvent(new Event('input')); se.focus(); }
      try { history.replaceState(null, '', location.pathname); } catch (er) { /* ignore */ }
      return;
    }
    if (v === 'gb') { lastView = 'gb'; NeuraShell.setActive('gb'); gbView(); }
    else if (v === 'funnel') { lastView = 'map'; NeuraShell.setActive('map'); setMode('deal'); }
    else { NeuraShell.setActive(lastView); }
  }
  window.addEventListener('hashchange', () => applyHash(location.hash));
  // same-page nav links: handle them here so a repeat click works and the map never reloads
  // go(href): handle an index.html link in place; returns false for anything else (caller navigates)
  function go(href) {
    if (!/^index\.html(#|$)/.test(href)) return false;
    const hash = href.slice('index.html'.length);
    if (!meth.hidden && hash !== '#methodology') $('methClose').click();
    if (!hash) { lastView = 'map'; NeuraShell.setActive('map'); try { history.replaceState(null, '', location.pathname); } catch (er) { /* ignore */ } return true; }
    try { history.replaceState(null, '', hash); } catch (er) { /* ignore */ }
    applyHash(hash);
    return true;
  }
  document.querySelectorAll('#nmBar .nm-nav a').forEach(a => {
    const href = a.getAttribute('href');
    if (!/^index\.html(#|$)/.test(href)) return;
    a.addEventListener('click', e => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button === 1) return;
      e.preventDefault();
      go(href);
    });
  });
  // initial: app.js already opens #methodology itself; set the highlight and run view hashes
  if (location.hash === '#methodology') NeuraShell.setActive('method');
  else if (/(view|q)=/.test(location.hash)) applyHash(location.hash);

  window.NeuraWorkbench = { openCard, closeCard, gridqParams, go };
})();

/* ═══════════════════════════════════════════════════════════════
   NeuraMap workbench shell — renders the app bar into <header id="nmBar"> on every page.
   Load it synchronously straight after the placeholder so the bar paints with the page:
     <header id="nmBar" class="nm-bar" data-active="map" data-main="panel"></header>
     <script src="js/shell.js"></script>
   data-active: which nav item is current · data-main: id of the element "Skip to content" jumps to.
   window.NeuraShell.setActive(key) lets a page move the highlight (the map page does it for
   #view=gb and the methodology dialog).
   ═══════════════════════════════════════════════════════════════ */
(function () {
  'use strict';
  const I = p => `<svg class="nm-ico" viewBox="0 0 16 16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
  const NAV = [
    { key: 'overview', href: 'overview.html', label: 'Overview', ico: I('<path d="M2.5 7.2 8 2.8l5.5 4.4V13a.5.5 0 0 1-.5.5H3a.5.5 0 0 1-.5-.5Z"/><path d="M6.3 13.5V9.6h3.4v3.9"/>') },
    { key: 'map', href: 'index.html', label: 'Map', ico: I('<path d="M1.8 4 6 2.5l4 1.5 4.2-1.5V12L10 13.5 6 12l-4.2 1.5Z"/><path d="M6 2.5V12M10 4v9.5"/>') },
    { key: 'gb', href: 'index.html#view=gb', label: 'GB screening', ico: I('<circle cx="8" cy="8" r="5.5"/><circle cx="8" cy="8" r="2"/><path d="M8 1v2M8 13v2M1 8h2M13 8h2"/>') },
    { key: 'sizing', href: 'sizing.html', label: 'Battery sizing', ico: I('<rect x="2" y="4.5" width="10.5" height="7" rx="1"/><path d="M14.2 6.8v2.4"/><path d="M5 8h4.5M7.2 5.9v4.2"/>') },
    { key: 'results', href: 'results.html', label: 'Results', ico: I('<rect x="2" y="2.5" width="12" height="11" rx="1"/><path d="M2 6h12M2 9.5h12M6 6v7.5"/>') },
    { key: 'progress', href: 'progress.html', label: 'Build progress', ico: I('<path d="M2 13.5h12"/><path d="M3.5 13.5V9M6.5 13.5V6.5M9.5 13.5V8M12.5 13.5V3.5"/>') },
    { key: 'method', href: 'index.html#methodology', label: 'Methodology', ico: I('<path d="M3 2.5h7.5L13 5v8.5H3Z"/><path d="M5.5 7h5M5.5 9.5h5M5.5 12h3"/>') },
  ];
  const bar = document.getElementById('nmBar');
  if (!bar) return;
  bar.classList.add('nm-bar');
  let active = bar.dataset.active || '';
  const main = bar.dataset.main || 'main';

  bar.innerHTML =
    `<a class="nm-skip" href="#${main}">Skip to content</a>` +
    `<div class="nm-bar-in">` +
    `<a class="nm-brand" href="overview.html" title="NeuraMap internal workbench: overview">` +
    `<img src="assets/neura-mark.png" alt="" width="22" height="22"><span class="nm-brand-name">NeuraMap</span><span class="nm-brand-tag">internal</span></a>` +
    `<span class="nm-cur" id="nmCur"></span>` +
    `<nav class="nm-nav" id="nmNav" aria-label="Workbench"><ul>` +
    NAV.map(n => `<li><a href="${n.href}" data-key="${n.key}">${n.ico}<span>${n.label}</span></a></li>`).join('') +
    `</ul></nav>` +
    `<button class="nm-jump" id="nmJump" type="button" aria-haspopup="dialog" title="Jump to a page, task, briefing section or map node">` +
    `<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="m10.5 10.5 3.5 3.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>` +
    `<span class="nm-jump-l">Jump to</span><kbd class="nm-kbd" id="nmJumpKbd"></kbd></button>` +
    `<button class="nm-menu" id="nmMenu" type="button" aria-expanded="false" aria-controls="nmNav">` +
    `<svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M2.5 4.5h11M2.5 8h11M2.5 11.5h11" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/></svg>Menu</button>` +
    `</div>`;

  const links = [...bar.querySelectorAll('.nm-nav a')];
  const menu = bar.querySelector('#nmMenu');
  const cur = bar.querySelector('#nmCur');

  function setActive(key) {
    active = key;
    let label = '';
    links.forEach(a => {
      const on = a.dataset.key === key;
      if (on) { a.setAttribute('aria-current', 'page'); label = a.textContent; } else a.removeAttribute('aria-current');
    });
    cur.textContent = label;
  }
  setActive(active);

  // GridQ isn't hosted by default: flag the nav item so nobody expects a live app behind it
  function gridqPill() {
    try {
      let url = (window.NEURA_GRIDQ_URL || '').trim();
      try { url = (localStorage.getItem('neura_gridq_url') || '').trim() || url; } catch (e) { /* storage blocked */ }
      const a = links.find(x => x.dataset.key === 'sizing');
      if (!a) return;
      const pill = a.querySelector('.nm-pill');
      if (!url && !pill) a.insertAdjacentHTML('beforeend', '<span class="nm-pill" title="GridQ is not hosted yet: it runs locally">local</span>');
      else if (url && pill) pill.remove();
    } catch (e) { /* cosmetic only */ }
  }
  gridqPill();
  window.addEventListener('gridq:change', gridqPill);

  function openMenu(on, focusFirst) {
    bar.classList.toggle('menu-open', on);
    menu.setAttribute('aria-expanded', on ? 'true' : 'false');
    if (on && focusFirst) (links.find(a => a.getAttribute('aria-current')) || links[0]).focus();
  }
  menu.addEventListener('click', () => openMenu(!bar.classList.contains('menu-open'), true));
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && bar.classList.contains('menu-open')) { openMenu(false); menu.focus(); }
  });
  document.addEventListener('click', e => { if (bar.classList.contains('menu-open') && !bar.contains(e.target)) openMenu(false); });
  // arrow keys move along the nav (left/right on the bar, up/down in the phone menu); Home/End jump
  bar.querySelector('.nm-nav').addEventListener('keydown', e => {
    const i = links.indexOf(document.activeElement);
    if (i < 0) return;
    const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
    if (step) { e.preventDefault(); links[(i + step + links.length) % links.length].focus(); }
    else if (e.key === 'Home') { e.preventDefault(); links[0].focus(); }
    else if (e.key === 'End') { e.preventDefault(); links[links.length - 1].focus(); }
  });
  // a same-page hash link (map page: GB screening, Methodology) should still close the phone menu
  links.forEach(a => a.addEventListener('click', () => openMenu(false)));

  /* ── Command palette (Ctrl/⌘+K, or the "Jump to" button) ─────────────
     One keyboard-first way into everything: pages, the four tasks, briefing sections, a few
     actions, and on the map page every indexed substation and line (the map's own search index).
     Elsewhere a typed name becomes "Search the map for …" → index.html#q=… */
  const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
  bar.querySelector('#nmJumpKbd').textContent = IS_MAC ? '⌘K' : 'Ctrl K';
  const STATIC = [
    ...NAV.map(n => ({ g: 'Go to', label: n.label, href: n.href, ico: n.ico, kw: n.key })),
    { g: 'Tasks', label: 'Find where a large load can connect', href: 'index.html#view=funnel', kw: 'funnel screen headroom shortlist deal fit score' },
    { g: 'Tasks', label: 'Look at a GB node', href: 'index.html#view=gb', kw: 'great britain uk dno atlas curtailment neso substation' },
    { g: 'Tasks', label: 'Size a battery', href: 'sizing.html', kw: 'gridq bess sizing quote underwriting' },
    { g: 'Tasks', label: 'See build progress', href: 'progress.html', kw: 'roadmap build map gates critical path' },
    { g: 'Briefing', label: 'Read the briefing', href: 'story.html', kw: 'start here story intro' },
    { g: 'Briefing', label: '01 The grid is sized for a few hours a year', href: 'story.html#s-peak', kw: 'peak' },
    { g: 'Briefing', label: '02 Country by country', href: 'story.html#s-map', kw: 'countries markets' },
    { g: 'Briefing', label: '03 Add a battery and the load becomes firm', href: 'story.html#s-battery', kw: 'battery firm' },
    { g: 'Briefing', label: '04 It lands in thousands of small pockets', href: 'story.html#s-pockets', kw: 'pockets' },
    { g: 'Briefing', label: '05 Who will say yes', href: 'story.html#s-rules', kw: 'rules regulators' },
    { g: 'Briefing', label: '06 One substation, three answers', href: 'story.html#s-node', kw: 'node substation' },
    { g: 'Actions', label: 'Copy a link to this view', run: () => copyText(location.href), kw: 'share permalink url' },
    { g: 'Actions', label: 'Run GridQ locally / set its URL', href: 'sizing.html', kw: 'gridq localhost uvicorn' },
    { g: 'Actions', label: 'Open the build map on its own', href: 'build-map.html', kw: 'standalone' },
  ];
  function copyText(t) {
    const done = ok => {
      const msg = ok ? 'Link copied' : 'Copy failed';
      if (typeof window.toast === 'function') { window.toast(msg); return; }
      const t = document.createElement('div'); t.className = 'nm-toast'; t.setAttribute('role', 'status'); t.textContent = msg;
      document.body.appendChild(t); setTimeout(() => t.remove(), 1800);
    };
    try { navigator.clipboard.writeText(t).then(() => done(true), () => done(false)); } catch (e) { done(false); }
  }
  const pal = document.createElement('div');
  pal.className = 'nm-pal'; pal.id = 'nmPal'; pal.hidden = true;
  pal.innerHTML =
    `<div class="nm-pal-back"></div>` +
    `<div class="nm-pal-box" role="dialog" aria-modal="true" aria-label="Jump to">` +
    `<div class="nm-pal-in"><svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="m10.5 10.5 3.5 3.5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>` +
    `<input id="nmPalQ" type="text" role="combobox" aria-expanded="true" aria-controls="nmPalList" aria-autocomplete="list" autocomplete="off" spellcheck="false" placeholder="Jump to a page, task, briefing section or substation…">` +
    `<kbd class="nm-kbd">Esc</kbd></div>` +
    `<ul class="nm-pal-list" id="nmPalList" role="listbox" aria-label="Results"></ul>` +
    `<div class="nm-pal-foot"><span><kbd class="nm-kbd">↑</kbd><kbd class="nm-kbd">↓</kbd> move</span><span><kbd class="nm-kbd">Enter</kbd> open</span><span><kbd class="nm-kbd">Esc</kbd> close</span></div>` +
    `</div>`;
  document.body.appendChild(pal);
  const palQ = pal.querySelector('#nmPalQ'), palList = pal.querySelector('#nmPalList');
  let palItems = [], palSel = 0, palReturn = null;
  const escH = t => String(t ?? '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const onMap = () => typeof window.NeuraWorkbench === 'object' && typeof openSearchResult === 'function' && typeof searchIndex !== 'undefined';
  function score(it, q) {
    if (!q) return it.g === 'Go to' || it.g === 'Tasks' ? 1 : -1;
    const l = it.label.toLowerCase(), hay = l + ' ' + (it.kw || '') + ' ' + it.g.toLowerCase();
    const i = l.indexOf(q);
    if (i === 0) return 100; if (i > 0) return 80 - Math.min(i, 40);
    const words = q.split(/\s+/).filter(Boolean);
    return words.every(w => hay.includes(w)) ? 30 : -1;
  }
  function palRender() {
    const q = palQ.value.trim().toLowerCase();
    let items = STATIC.map(it => ({ it, s: score(it, q) })).filter(x => x.s >= 0).sort((a, b) => b.s - a.s).map(x => x.it);
    if (q.length >= 2) {
      if (onMap()) {
        /* global searchIndex, openSearchResult (js/app.js) */
        const hits = searchIndex.filter(h => h.label && h.label.toLowerCase().includes(q)).slice(0, 8);
        items = items.concat(hits.map(h => ({ g: 'On the map', label: h.label, sub: h.sub, hit: h, kind: h.kind })));
      } else {
        items.push({ g: 'On the map', label: `Search the map for “${palQ.value.trim()}”`, href: 'index.html#q=' + encodeURIComponent(palQ.value.trim()), kind: 'search' });
      }
    }
    palItems = items.slice(0, 40); palSel = 0;
    if (!palItems.length) { palList.innerHTML = `<li class="nm-pal-none">Nothing matches. Try a page name, a task, or a substation.</li>`; palQ.removeAttribute('aria-activedescendant'); return; }
    let g = '', h = '';
    palItems.forEach((it, i) => {
      if (it.g !== g) { g = it.g; h += `<li class="nm-pal-g" role="presentation">${escH(g)}</li>`; }
      const ico = it.ico || (it.kind === 'line' ? '<span class="nm-pal-dot">⚡</span>' : it.kind ? '<span class="nm-pal-dot">●</span>' : '<span class="nm-pal-dot">›</span>');
      h += `<li class="nm-pal-it" id="nmPalI${i}" role="option" data-i="${i}" aria-selected="${i === palSel}">${ico}<span class="nm-pal-l">${escH(it.label)}</span>${it.sub ? `<span class="nm-pal-s">${escH(it.sub)}</span>` : ''}</li>`;
    });
    palList.innerHTML = h;
    palMark();
  }
  function palMark() {
    palList.querySelectorAll('.nm-pal-it').forEach(el => el.setAttribute('aria-selected', String(+el.dataset.i === palSel)));
    const el = palList.querySelector(`#nmPalI${palSel}`);
    if (el) { palQ.setAttribute('aria-activedescendant', el.id); el.scrollIntoView({ block: 'nearest' }); }
  }
  function palOpen() {
    if (!pal.hidden) return;
    openMenu(false);
    palReturn = document.activeElement;
    pal.hidden = false; palQ.value = ''; palRender();
    document.documentElement.classList.add('nm-pal-on');
    palQ.focus();
  }
  function palClose(restore) {
    if (pal.hidden) return;
    pal.hidden = true;
    document.documentElement.classList.remove('nm-pal-on');
    if (restore !== false && palReturn && palReturn.focus) palReturn.focus();
  }
  function palGo(i) {
    const it = palItems[i]; if (!it) return;
    palClose(false);
    if (it.run) { it.run(); return; }
    if (it.hit) { openSearchResult(it.hit); return; }
    if (window.NeuraWorkbench && window.NeuraWorkbench.go && window.NeuraWorkbench.go(it.href)) return;
    location.href = it.href;
  }
  bar.querySelector('#nmJump').addEventListener('click', palOpen);
  palQ.addEventListener('input', palRender);
  palQ.addEventListener('keydown', e => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      if (!palItems.length) return;
      palSel = (palSel + (e.key === 'ArrowDown' ? 1 : -1) + palItems.length) % palItems.length; palMark();
    } else if (e.key === 'Enter') { e.preventDefault(); palGo(palSel); }
    else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); palClose(); }
    else if (e.key === 'Tab') e.preventDefault();   // the input is the dialog's only stop
  });
  palList.addEventListener('mousemove', e => { const li = e.target.closest('.nm-pal-it'); if (li && +li.dataset.i !== palSel) { palSel = +li.dataset.i; palMark(); } });
  palList.addEventListener('click', e => { const li = e.target.closest('.nm-pal-it'); if (li) palGo(+li.dataset.i); });
  pal.querySelector('.nm-pal-back').addEventListener('click', () => palClose());
  document.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && !e.altKey && (e.key === 'k' || e.key === 'K')) { e.preventDefault(); pal.hidden ? palOpen() : palClose(); }
  }, true);

  window.NeuraShell = { setActive, openPalette: palOpen, get active() { return active; } };
})();

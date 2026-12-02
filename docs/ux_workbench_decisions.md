# UX workbench: design decisions

Branch `neura/ux-workbench`. This pass turns the public-facing OpportunityMap into an internal workbench. It does not repitch anything: product claims, figures and who each product is aimed at are unchanged. It also keeps every one of Karim's map features. Standing instruction (2026-11-30): choose the option that favours growth and innovation over the safest one, and write down why. Each entry below gives the option chosen, the safer option passed over, the reason, and the risk accepted.

## 1. A task-first Overview as the landing page

- **Chosen:** a new `overview.html` that opens on "What do you need to do?", followed by four task cards (find where a large load can connect, look at a GB node, size a battery, see build progress), the briefing as a "Start here" banner, and a status strip. A first-time visitor to `index.html` with no hash and no same-origin referrer is redirected to it once. A localStorage flag remembers that they have seen it.
- **Safer option passed over:** keep the map as the landing page and add a nav bar on top.
- **Why:** an internal tool is used by people with a job to do. A full-screen map with fifteen panels makes them hunt. Routing by task also leaves room for new tools (GridQ, build progress, later CRM) without crowding the map.
- **Risk accepted:** someone with a bare `index.html` bookmark sees the Overview once. Every deep link (`#cc=..&n=..`, `#cc=..&line=..`, `#methodology`, `#view=..`) bypasses the redirect, and after the first visit the redirect never fires again.

## 2. Keep the map at `index.html`

- **Chosen:** leave the map at `index.html`.
- **Safer option passed over:** none, really. Moving the map to `map.html` would have been the "cleaner" option.
- **Why:** `deploy/atlas_patches.py` and `deploy/opportunity_patches.py` anchor on exact `index.html` markup. `deploy/sync.sh` and the README ship it, and Karim's links point at it. Both patch sets were checked and stay idempotent on the new `index.html`.
- **Risk accepted:** the URL name ("index") doesn't match its role ("Map"). The nav hides that.

## 3. A command palette on every page (Ctrl/⌘+K)

- **Chosen:** a keyboard-first "Jump to" palette in the shared bar. It searches pages, tasks, briefing sections and actions. On the map it also searches the map's own index of substations and lines and opens a hit straight into the site card. On other pages, a typed name becomes "Search the map for …", which deep-links to `index.html#q=…`.
- **Safer option passed over:** nav links only, plus the existing map-only `/` search.
- **Why:** this is how internal tools get fast. One shortcut reaches any node in ten markets from any page. It reuses the existing search index, so it adds no data and no new source of truth.
- **Risk accepted:** about 150 lines of extra shell code and a capture-phase Ctrl/⌘+K listener. Inside a browser that binds Ctrl+K itself, the in-page shortcut wins. The "Jump to" button is always there as a fallback.

## 4. Node click opens a docked site card, not a popup

- **Chosen:** node popups are intercepted. The node's details render in a docked card (a right-hand panel on desktop, a bottom sheet on phones) with a sticky footer of next actions: Size a battery here, Screen in funnel, ★ Pipeline, Zoom, Copy link. The node is marked with a pulse ring, and the URL hash becomes a shareable permalink.
- **Safer option passed over:** leave Leaflet popups alone and add a button inside them.
- **Why:** the popup is where the work starts, and a popup can't hold next steps without covering the map. The card keeps the full popup content (`popup()` output, unchanged) and makes the follow-up obvious.
- **Risk accepted:** the card wraps `popup()` and listens for `popupopen`. If app.js's popup code is restructured later, the wrapper (`js/workbench.js`) needs a look. Line and other non-node popups are unchanged.

## 5. GridQ hand-off now, with an honest unhosted state

- **Chosen:** "Size a battery here" builds a link to GridQ's New Quote page. Its query parameters use GridQ's own field names (`site_name`, `latitude`, `longitude`, `dno_region`) plus `nm_*` context fields. The base URL comes from `window.NEURA_GRIDQ_URL` in `js/config.js` (empty by default), or from a per-browser override. With no URL set, the card says so plainly, shows the run-locally command, and lets the user point the browser at `http://localhost:8000`.
- **Safer option passed over:** hide the action until GridQ is hosted.
- **Why:** it puts the map-to-sizing handover in front of people now, so the flow gets exercised and the gaps show up early. The page states those gaps itself: GridQ's wizard doesn't read the fields yet, and it still needs postcode, connection capacity (MIC) and load data.
- **Risk accepted:** a visible "not hosted" state in the product. It is labelled clearly, and GridQ itself is untouched.

## 6. Progressive disclosure on the map panel

- **Chosen:**
  - The panel follows a fixed order: brand with a three-step how-to, search, mode switch with a hint, then Layers (open).
  - An "Analysis" group holds the Europe-wide capacity tiles, load growth, corridor, Spain and measurement panels, all collapsed.
  - A "Reference" group holds freshness and methodology.
  - The legend has a toggle and starts hidden on phones.
  - Nothing is deleted.
- **Safer option passed over:** keep Karim's order and only restyle.
- **Why:** the first screen should show one primary control (what to show, and the mode), not every analytic at once.
- **Risk accepted:** returning users find the analytics panels one click deeper.

## 7. Briefing, results and build progress inside the shell

- **Chosen:**
  - The story page gets the bar, and its section nav becomes a sub-nav under it.
  - Results gets the bar, and its header becomes a page toolbar (Export CSV and CRM kept).
  - Build progress embeds the generated `build-map.html` in a frame, with an "Open standalone" link.
- **Safer option passed over:** link out to each page as it was.
- **Why:** one consistent bar is what makes these pages feel like one tool.
- **Risk accepted:** `build-map.html` is generated elsewhere and must not be hand-edited, so inside the frame it keeps its own chrome.

## 8. Accessibility tightened along the way

- **Chosen:** raised `--faint` and `--mut` to pass contrast on cards. Added visible focus rings, a skip link, arrow, Home and End keys on the nav, an Escape-closable phone menu, and a labelled palette dialog with combobox semantics.
- **Risk accepted:** muted text is slightly brighter than before.

## Left alone on purpose

- Karim's default of node layers off.
- The CRM teaser.
- Methodology stays a modal.
- The original brand-links span stays in the markup, hidden by CSS, because `deploy/opportunity_patches.py` anchors on it.
- The external analytics script (its timeout on local runs predates this work).
- GridQ itself.
- `build-map.html`.
- Everything under `data/`.

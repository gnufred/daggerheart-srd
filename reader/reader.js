(() => {
  'use strict';

  const root = document.documentElement;
  const body = document.body;
  const pane = document.getElementById('reading-pane');
  const doc = document.getElementById('srd-document');
  const index = document.getElementById('index-panel');
  const nav = document.getElementById('index-nav');
  const indexToggle = document.getElementById('index-toggle');
  const scrim = document.getElementById('index-scrim');
  const themeToggle = document.getElementById('theme-toggle');
  const themeLabel = document.getElementById('theme-label');
  const fontMinus = document.getElementById('font-minus');
  const fontPlus = document.getElementById('font-plus');
  const fontValue = document.getElementById('font-value');
  const fullscreenToggle = document.getElementById('fullscreen-toggle');
  const fullscreenLabel = document.getElementById('fullscreen-label');
  const status = document.getElementById('status');
  const mobile = window.matchMedia('(max-width: 760px)');
  const headings = [...doc.querySelectorAll('[data-index-heading]')];
  const indexLinks = new Map([...nav.querySelectorAll('[data-section]')].map(link => [link.dataset.section, link]));
  const tables = [...doc.querySelectorAll('.table-wrap')];
  const preferencesKey = 'daggerheart-srd-reader-preferences';
  const minScale = 80;
  const maxScale = 200;
  let preferences = {};
  let theme = 'light';
  let scale = 100;
  let indexOpen = !mobile.matches;
  let activeId = '';
  let lastScrollTop = pane.scrollTop;
  let scrollFrame = 0;
  let resizeFrame = 0;
  let statusTimer;

  // Browsers differ in how they store preferences for file:// documents.
  // Every control works even when persistent storage is disabled.
  try { preferences = JSON.parse(localStorage.getItem(preferencesKey) || '{}') || {}; } catch { preferences = {}; }

  function savePreferences() {
    preferences = { theme, scale, desktopIndex: !mobile.matches ? indexOpen : preferences.desktopIndex };
    try { localStorage.setItem(preferencesKey, JSON.stringify(preferences)); } catch { /* local file storage is optional */ }
  }

  function showStatus(message) {
    status.textContent = message;
    status.hidden = !message;
    clearTimeout(statusTimer);
    if (message) statusTimer = setTimeout(() => { status.hidden = true; }, 4500);
  }

  function updateTables() {
    const fontSize = parseFloat(getComputedStyle(doc).fontSize);
    const layouts = tables.map(table => ({ table, emWidth: table.clientWidth / fontSize }));
    for (const { table, emWidth } of layouts) {
      table.classList.toggle('is-stacked', emWidth < Number(table.dataset.minEm));
      table.classList.toggle('is-compact', emWidth < 23);
    }
  }

  function getReadingAnchor() {
    const rect = pane.getBoundingClientRect();
    const article = doc.getBoundingClientRect();
    const x = Math.min(rect.right - 20, Math.max(rect.left + 20, article.left + article.width / 2));
    for (const offset of [24, 55, 96]) {
      const element = document.elementFromPoint(x, rect.top + offset);
      const anchor = element?.closest('[data-source-unit]');
      if (anchor && doc.contains(anchor)) return { element: anchor, top: anchor.getBoundingClientRect().top };
    }
    return null;
  }

  function preserveReadingPosition(change) {
    const anchor = getReadingAnchor();
    change();
    updateTables();
    if (anchor) pane.scrollTop += anchor.element.getBoundingClientRect().top - anchor.top;
    lastScrollTop = pane.scrollTop;
    scheduleActive();
  }

  function applyTheme(value, persist = true) {
    theme = value === 'dark' ? 'dark' : 'light';
    root.dataset.theme = theme;
    const dark = theme === 'dark';
    themeToggle.setAttribute('aria-pressed', String(dark));
    themeLabel.textContent = dark ? 'Light' : 'Dark';
    themeToggle.title = dark ? 'Switch to light reading mode' : 'Switch to dark reading mode';
    themeToggle.setAttribute('aria-label', themeToggle.title);
    if (persist) savePreferences();
  }

  function applyFont(value, persist = true) {
    scale = Math.max(minScale, Math.min(maxScale, value));
    const update = () => {
      root.style.setProperty('--reader-scale', String(scale / 100));
      fontValue.value = `${scale}%`;
      fontValue.textContent = `${scale}%`;
      fontMinus.disabled = scale <= minScale;
      fontPlus.disabled = scale >= maxScale;
    };
    if (persist) preserveReadingPosition(update);
    else update();
    if (persist) savePreferences();
  }

  function applyIndex(value, persist = true) {
    indexOpen = Boolean(value);
    const update = () => {
      body.dataset.indexOpen = String(indexOpen);
      index.hidden = !indexOpen;
      scrim.hidden = !indexOpen || !mobile.matches;
      indexToggle.setAttribute('aria-expanded', String(indexOpen));
      indexToggle.title = indexOpen ? 'Hide contents' : 'Show contents';
    };
    if (persist) preserveReadingPosition(update);
    else update();
    if (persist) savePreferences();
  }

  function revealIndex(id) {
    const link = indexLinks.get(id);
    if (!link || id === activeId) return;
    if (activeId) indexLinks.get(activeId)?.removeAttribute('aria-current');
    activeId = id;
    link.setAttribute('aria-current', 'location');
    let parent = link.parentElement;
    while (parent && parent !== nav) {
      if (parent.tagName === 'DETAILS') parent.open = true;
      parent = parent.parentElement;
    }
    if (!index.hidden) {
      const rect = link.getBoundingClientRect();
      const frame = nav.getBoundingClientRect();
      if (rect.top < frame.top || rect.bottom > frame.bottom) {
        nav.scrollTop += rect.top - frame.top - frame.height * 0.3;
      }
    }
  }

  function updateActive() {
    scrollFrame = 0;
    if (!headings.length) return;
    const top = pane.getBoundingClientRect().top + 35;
    let low = 0;
    let high = headings.length - 1;
    let current = 0;
    // The full SRD is a long continuous document. Binary search avoids reading
    // the layout of every heading on every scroll event.
    while (low <= high) {
      const mid = Math.floor((low + high) / 2);
      if (headings[mid].getBoundingClientRect().top <= top) {
        current = mid;
        low = mid + 1;
      } else {
        high = mid - 1;
      }
    }
    const id = headings[current].id;
    revealIndex(id);
    if (pane.scrollTop !== lastScrollTop && location.hash !== `#${id}`) {
      try { history.replaceState(history.state, '', `#${id}`); } catch { /* Leave the fragment alone if history is unavailable. */ }
    }
    lastScrollTop = pane.scrollTop;
  }

  function scheduleActive() {
    if (!scrollFrame) scrollFrame = requestAnimationFrame(updateActive);
  }

  function navigate(id, recordHistory = true) {
    const target = document.getElementById(id);
    if (!target || !doc.contains(target)) return;
    if (mobile.matches && indexOpen) applyIndex(false);
    // Scroll only the reading pane. Scrolling every ancestor can move the
    // toolbar out of view when a long local document is opened at a fragment.
    pane.scrollTop += target.getBoundingClientRect().top - pane.getBoundingClientRect().top - 16;
    lastScrollTop = pane.scrollTop;
    if (recordHistory && location.hash !== `#${id}`) {
      try { history.pushState(null, '', `#${id}`); } catch { location.hash = id; }
    }
    if (target.hasAttribute('data-index-heading')) revealIndex(id);
    scheduleActive();
  }

  function navigateHash() {
    if (!location.hash) return;
    try { navigate(decodeURIComponent(location.hash.slice(1)), false); } catch { /* Ignore malformed fragments. */ }
  }

  document.addEventListener('click', event => {
    const link = event.target.closest('a[href^="#"]');
    if (!link || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0) return;
    const id = link.getAttribute('href').slice(1);
    if (document.getElementById(id)) {
      event.preventDefault();
      navigate(id);
    }
  });

  indexToggle.addEventListener('click', () => applyIndex(!indexOpen));
  scrim.addEventListener('click', () => { applyIndex(false); indexToggle.focus(); });
  document.getElementById('collapse-index').addEventListener('click', () => {
    for (const group of nav.querySelectorAll('details')) group.open = false;
  });
  themeToggle.addEventListener('click', () => applyTheme(theme === 'light' ? 'dark' : 'light'));
  fontMinus.addEventListener('click', () => applyFont(scale - 10));
  fontPlus.addEventListener('click', () => applyFont(scale + 10));

  function syncFullscreen() {
    const full = Boolean(document.fullscreenElement);
    fullscreenToggle.setAttribute('aria-pressed', String(full));
    fullscreenLabel.textContent = full ? 'Exit fullscreen' : 'Fullscreen';
    fullscreenToggle.title = full ? 'Exit fullscreen' : 'Enter fullscreen';
    fullscreenToggle.setAttribute('aria-label', fullscreenToggle.title);
  }

  fullscreenToggle.addEventListener('click', async () => {
    try {
      if (document.fullscreenElement) await document.exitFullscreen();
      else if (root.requestFullscreen) await root.requestFullscreen();
      else showStatus('Fullscreen is unavailable in this browser.');
    } catch { showStatus('Fullscreen could not be activated.'); }
    syncFullscreen();
  });
  document.addEventListener('fullscreenchange', () => { syncFullscreen(); updateTables(); scheduleActive(); });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && mobile.matches && indexOpen && !document.fullscreenElement) {
      applyIndex(false);
      indexToggle.focus();
    }
  });

  pane.addEventListener('scroll', scheduleActive, { passive: true });
  window.addEventListener('hashchange', navigateHash);
  window.addEventListener('popstate', navigateHash);
  const resizeObserver = new ResizeObserver(() => {
    if (resizeFrame) return;
    resizeFrame = requestAnimationFrame(() => { resizeFrame = 0; updateTables(); scheduleActive(); });
  });
  resizeObserver.observe(pane);
  mobile.addEventListener('change', () => {
    applyIndex(mobile.matches ? false : preferences.desktopIndex !== false, false);
    updateTables();
    scheduleActive();
  });

  applyTheme(preferences.theme, false);
  applyFont(Number.isFinite(preferences.scale) ? preferences.scale : 100, false);
  applyIndex(!mobile.matches && preferences.desktopIndex !== false, false);
  updateTables();
  syncFullscreen();
  requestAnimationFrame(() => { navigateHash(); updateActive(); });
})();

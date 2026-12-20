(() => {
  'use strict';

  const storage = {
    get(key, fallback) {
      try {
        const value = window.localStorage.getItem(key);
        return value === null ? fallback : JSON.parse(value);
      } catch (_error) {
        return fallback;
      }
    },
    set(key, value) {
      try { window.localStorage.setItem(key, JSON.stringify(value)); } catch (_error) { /* stockage indisponible */ }
    },
  };

  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (character) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', "'": '&#39;', '"': '&quot;',
  }[character]));

  const filterScrollKey = 'encheres-radar-filter-scroll';
  let restoredFilterState = null;
  const rememberFilterScroll = () => {
    try {
      window.sessionStorage.setItem(filterScrollKey, JSON.stringify({
        y: window.scrollY, savedAt: Date.now(),
        field: document.activeElement?.closest('.search-panel') ? document.activeElement.name : '',
        advancedOpen: !!document.querySelector('.search-advanced')?.open,
        view: document.querySelector('[data-view-button="map"][aria-pressed="true"]') ? 'map' : 'list',
      }));
    } catch (_error) { /* stockage indisponible */ }
  };
  try {
    const saved = JSON.parse(window.sessionStorage.getItem(filterScrollKey) || 'null');
    window.sessionStorage.removeItem(filterScrollKey);
    if (document.querySelector('.search-panel') && saved && Number.isFinite(saved.y) && Date.now() - saved.savedAt < 60000) {
      restoredFilterState = saved;
      const advanced = document.querySelector('.search-advanced');
      if (advanced && typeof saved.advancedOpen === 'boolean') advanced.open = saved.advancedOpen;
      const previousRestoration = window.history.scrollRestoration;
      if ('scrollRestoration' in window.history) window.history.scrollRestoration = 'manual';
      window.requestAnimationFrame(() => window.requestAnimationFrame(() => {
        const field = document.querySelector('.search-panel')?.elements.namedItem(saved.field);
        if (field?.tagName === 'SELECT') field.focus({ preventScroll: true });
        window.scrollTo({ top: saved.y, left: 0, behavior: 'instant' });
        if ('scrollRestoration' in window.history) window.history.scrollRestoration = previousRestoration;
      }));
    }
  } catch (_error) { /* stockage indisponible */ }

  const toggle = document.querySelector('.nav-toggle');
  const nav = document.querySelector('#main-nav');
  if (toggle && nav) {
    const closeMenu = () => {
      toggle.setAttribute('aria-expanded', 'false');
      nav.classList.remove('is-open');
    };
    toggle.addEventListener('click', () => {
      const expanded = toggle.getAttribute('aria-expanded') === 'true';
      toggle.setAttribute('aria-expanded', String(!expanded));
      nav.classList.toggle('is-open', !expanded);
    });
    document.addEventListener('keydown', (event) => {
      if (event.key === 'Escape' && toggle.getAttribute('aria-expanded') === 'true') {
        closeMenu();
        toggle.focus({ preventScroll: true });
      }
    });
    document.addEventListener('click', (event) => {
      if (!nav.contains(event.target) && !toggle.contains(event.target)) closeMenu();
    });
    nav.addEventListener('click', (event) => {
      if (event.target.closest('a, button')) closeMenu();
    });
  }

  const notice = document.querySelector('#interactionNotice');
  let noticeTimer;
  const announce = (message) => {
    if (!notice) return;
    window.clearTimeout(noticeTimer);
    notice.textContent = message;
    notice.classList.add('is-visible');
    noticeTimer = window.setTimeout(() => {
      notice.classList.remove('is-visible');
      notice.textContent = '';
    }, 3500);
  };

  const searchForm = document.querySelector('.search-panel');
  if (searchForm) {
    const placeInput = searchForm.querySelector('[name="near"]');
    const locateButton = document.querySelector('[data-locate-me]');
    if (locateButton && placeInput) {
      locateButton.hidden = false;
      locateButton.addEventListener('click', () => {
        const hint = document.querySelector('#geolocationHint');
        const fail = () => {
          locateButton.disabled = false;
          hint.textContent = 'Localisation indisponible. Saisissez une ville ou un code postal.';
          placeInput.focus({ preventScroll: true });
        };
        if (!navigator.geolocation) return fail();
        locateButton.disabled = true;
        hint.textContent = 'Recherche de votre commune… Position non conservée.';
        navigator.geolocation.getCurrentPosition(async ({ coords }) => {
          try {
            const response = await fetch('/api/cities/nearest', {
              method: 'POST', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ latitude: coords.latitude, longitude: coords.longitude }),
            });
            if (!response.ok) return fail();
            const data = await response.json();
            placeInput.value = data.label;
            searchForm.querySelector('[name="region"]').value = '';
            searchForm.requestSubmit();
          } catch (_error) { fail(); }
        }, fail, { enableHighAccuracy: false, timeout: 10000, maximumAge: 300000 });
      });
    }
    const placeOptions = document.querySelector('#citySuggestions');
    let placeTimer;
    let placeRequest;
    placeInput?.addEventListener('input', () => {
      window.clearTimeout(placeTimer);
      placeRequest?.abort();
      if (Array.from(placeOptions.options).some((item) => item.value === placeInput.value)) {
        searchForm.requestSubmit();
        return;
      }
      placeOptions.replaceChildren();
      if (placeInput.value.trim().length < 2) return;
      placeTimer = window.setTimeout(async () => {
        placeRequest = new AbortController();
        try {
          const query = placeInput.value.trim();
          const response = await fetch(`/api/cities?q=${encodeURIComponent(query)}`, { signal: placeRequest.signal });
          if (!response.ok) return;
          const data = await response.json();
          if (placeInput.value.trim() !== query) return;
          placeOptions.replaceChildren(...data.items.map((item) => {
            const option = document.createElement('option');
            option.value = item.label;
            return option;
          }));
        } catch (_error) { /* La saisie et le bouton Rechercher restent disponibles. */ }
      }, 220);
    });
    searchForm.addEventListener('submit', () => {
      if (placeInput?.value.trim()) searchForm.querySelector('input[name="city"]')?.remove();
    });
    searchForm.addEventListener('submit', () => {
      rememberFilterScroll();
      searchForm.setAttribute('aria-busy', 'true');
      searchForm.querySelector('[data-search-label]').textContent = 'Recherche…';
      announce('Mise à jour des résultats…');
    });
    window.addEventListener('pageshow', () => {
      searchForm.removeAttribute('aria-busy');
      searchForm.querySelector('[data-search-label]').textContent = 'Rechercher';
      if (notice) { notice.classList.remove('is-visible'); notice.textContent = ''; }
    });
    searchForm.querySelectorAll('select').forEach((select) => {
      select.addEventListener('change', () => {
        if (select.name === 'region') searchForm.querySelector('input[name="department"]')?.remove();
        if (select.name === 'date') {
          searchForm.querySelectorAll('input[name="day"], input[name="horizon"]').forEach((input) => input.remove());
        }
        searchForm.requestSubmit();
      });
    });
  }
  document.querySelectorAll('.active-filter-list a, .clear-filters, .search-alternatives a, .location-error a, .quick-search a').forEach((link) => {
    link.addEventListener('click', rememberFilterScroll);
  });

  document.querySelectorAll('a[target="_blank"]').forEach((link) => {
    link.addEventListener('click', () => { link.dataset.opened = 'true'; });
  });

  document.querySelectorAll('[data-share-url]').forEach((button) => {
    button.addEventListener('click', async () => {
      const url = button.dataset.shareUrl || window.location.href;
      const title = button.dataset.shareTitle || document.title;
      try {
        if (navigator.share) {
          await navigator.share({ title, url });
        } else {
          await navigator.clipboard.writeText(url);
          button.textContent = 'Lien copié';
          window.setTimeout(() => { button.textContent = 'Partager'; }, 1800);
        }
      } catch (_error) { /* partage annulé ou indisponible */ }
    });
  });

  // Liste conservée localement. Lecture des fiches par IDs, sans compte.
  const favoriteKey = 'encheres-radar-favorites-v1';
  const savedFavorites = storage.get(favoriteKey, []);
  const favoriteIds = new Set((Array.isArray(savedFavorites) ? savedFavorites : []).map(String));
  const favoriteCountNodes = [...document.querySelectorAll('[data-favorite-count]')];
  const cards = [...document.querySelectorAll('[data-auction-card]')];
  const favoritesEmpty = document.querySelector('#favoritesEmpty');
  const visibleResultCount = document.querySelector('#visibleResultCount');
  let favoritesOnly = new URLSearchParams(window.location.search).get('favoris') === '1';

  function persistFavorites() {
    storage.set(favoriteKey, [...favoriteIds]);
  }

  function updateFavoriteButtons() {
    document.querySelectorAll('[data-favorite-id]').forEach((button) => {
      const active = favoriteIds.has(String(button.dataset.favoriteId));
      button.setAttribute('aria-pressed', String(active));
      button.setAttribute('aria-label', active ? 'Retirer des favoris' : 'Ajouter aux favoris');
      button.textContent = active ? '♥' : '♡';
    });
    favoriteCountNodes.forEach((node) => { node.textContent = String(favoriteIds.size); });
  }

  function setFavoritesMode(enabled) {
    favoritesOnly = enabled;
    let visible = 0;
    cards.forEach((card) => {
      const show = !enabled || favoriteIds.has(String(card.dataset.auctionId));
      card.hidden = !show;
      if (show) visible += 1;
    });
    document.querySelectorAll('#auctionList .ad-slot').forEach((slot) => { slot.hidden = enabled; });
    if (favoritesEmpty) favoritesEmpty.hidden = !enabled || visible > 0;
    if (visibleResultCount && enabled) visibleResultCount.textContent = String(visible);
    if (visibleResultCount && !enabled) visibleResultCount.textContent = visibleResultCount.dataset.total || visibleResultCount.textContent;
    document.querySelectorAll('[data-show-favorites]').forEach((button) => {
      button.classList.toggle('is-active', enabled);
      button.setAttribute('aria-pressed', String(enabled));
    });
    const listButton = document.querySelector('[data-view-button="list"]');
    const mapButton = document.querySelector('[data-view-button="map"]');
    const listView = document.querySelector('#listView');
    const mapView = document.querySelector('#auctionMap');
    if (enabled && listView && mapView) {
      listView.hidden = false;
      mapView.hidden = true;
      listButton?.classList.add('is-active');
      listButton?.setAttribute('aria-pressed', 'true');
      mapButton?.classList.remove('is-active');
      mapButton?.setAttribute('aria-pressed', 'false');
    }
  }

  if (visibleResultCount) visibleResultCount.dataset.total = visibleResultCount.textContent.trim();
  document.addEventListener('click', (event) => {
      const button = event.target.closest('[data-favorite-id]');
      if (!button) return;
      const id = String(button.dataset.favoriteId);
      if (favoriteIds.has(id)) favoriteIds.delete(id); else favoriteIds.add(id);
      persistFavorites();
      updateFavoriteButtons();
      announce(favoriteIds.has(id) ? 'Vente ajoutée aux favoris sur cet appareil.' : 'Vente retirée des favoris.');
      if (favoritesOnly) setFavoritesMode(true);
      if (document.querySelector('[data-favorites-page]')) loadGlobalFavorites();
  });
  document.querySelectorAll('[data-show-favorites]').forEach((button) => {
    button.addEventListener('click', () => { window.location.href = '/favoris'; });
  });
  document.querySelectorAll('[data-show-all-results]').forEach((button) => {
    button.addEventListener('click', () => setFavoritesMode(false));
  });
  document.querySelectorAll('[data-favorites-nav]').forEach((button) => {
    button.addEventListener('click', () => {
      window.location.href = '/favoris';
    });
  });
  updateFavoriteButtons();
  if (cards.length) setFavoritesMode(favoritesOnly);

  let favoritesRequest;
  let unavailableFavorites = [];
  async function loadGlobalFavorites() {
    const root = document.querySelector('[data-favorites-page]');
    if (!root) return;
    favoritesRequest?.abort();
    const controller = new AbortController();
    favoritesRequest = controller;
    const list = root.querySelector('[data-favorites-list]');
    const status = root.querySelector('[data-favorites-status]');
    const retry = root.querySelector('[data-favorites-retry]');
    const clean = root.querySelector('[data-favorites-clean]');
    retry.hidden = clean.hidden = true;
    list.setAttribute('aria-busy', 'true');
    status.textContent = 'Chargement de votre sélection…';
    const ids = [...favoriteIds].filter((id) => /^\d+$/.test(id) && Number(id) > 0 && Number(id) <= 2147483647).map(Number);
    try {
      const items = [];
      for (let offset = 0; offset < ids.length; offset += 100) {
        const response = await fetch('/api/favorites', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(ids.slice(offset, offset + 100)), signal: controller.signal,
          cache: 'no-store',
        });
        if (!response.ok) throw new Error('Lecture indisponible');
        items.push(...(await response.json()).items);
      }
      if (controller.signal.aborted) return;
      items.sort((a, b) => a.date.localeCompare(b.date) || a.id - b.id);
      list.innerHTML = items.map((item) => item.html).join('');
      const available = new Set(items.map((item) => String(item.id)));
      unavailableFavorites = [...favoriteIds].filter((id) => !available.has(id));
      const missing = unavailableFavorites.length;
      status.textContent = items.length ? `${items.length} vente(s) disponible(s) dans vos favoris.` : 'Aucune vente disponible dans vos favoris. Utilisez le cœur sur une fiche pour l’ajouter.';
      if (missing) status.textContent += ` ${missing} vente(s) indisponible(s) : terminées, retirées ou en cours de vérification.`;
      clean.hidden = missing === 0;
      updateFavoriteButtons();
    } catch (error) {
      if (error.name === 'AbortError') return;
      status.textContent = 'Impossible de charger la sélection. Vos favoris sont toujours enregistrés sur cet appareil.';
      retry.hidden = false;
    } finally {
      if (!controller.signal.aborted) list.setAttribute('aria-busy', 'false');
    }
  }
  document.querySelector('[data-favorites-retry]')?.addEventListener('click', loadGlobalFavorites);
  document.querySelector('[data-favorites-clean]')?.addEventListener('click', () => {
    unavailableFavorites.forEach((id) => favoriteIds.delete(id));
    persistFavorites();
    updateFavoriteButtons();
    loadGlobalFavorites();
  });
  window.addEventListener('storage', (event) => {
    if (event.key !== favoriteKey && event.key !== null) return;
    favoriteIds.clear();
    const saved = storage.get(favoriteKey, []);
    if (Array.isArray(saved)) saved.forEach((id) => favoriteIds.add(String(id)));
    updateFavoriteButtons();
    loadGlobalFavorites();
  });
  loadGlobalFavorites();

  const clearFavoritesButton = document.querySelector('[data-clear-favorites]');
  const clearFavoritesResult = document.querySelector('[data-clear-favorites-result]');
  if (clearFavoritesButton) {
    clearFavoritesButton.addEventListener('click', () => {
      try { window.localStorage.removeItem(favoriteKey); } catch (_error) { /* stockage indisponible */ }
      favoriteIds.clear();
      updateFavoriteButtons();
      if (favoritesOnly) setFavoritesMode(true);
      if (clearFavoritesResult) clearFavoritesResult.textContent = 'Favoris supprimés sur cet appareil.';
    });
  }

  // Load the detailed map only after the visitor selects the map view.
  const mapData = document.querySelector('#mapData');
  const mapCanvas = document.querySelector('#mapCanvas');
  const mapNonce = document.currentScript?.nonce || '';
  let mapInstance;
  let mapInitPromise;
  function renderMap() {
    if (!mapData || !mapCanvas) return;
    if (mapInstance) { requestAnimationFrame(() => mapInstance.invalidateSize()); return; }
    if (mapInitPromise) return;
    mapCanvas.setAttribute('aria-busy', 'true');
    mapInitPromise = import('/static/js/map.js?v=20261028-detailed-map')
      .then(({ createRadarMap }) => createRadarMap(mapCanvas, mapData, mapNonce))
      .then((instance) => { mapInstance = instance; mapCanvas.removeAttribute('aria-busy'); })
      .catch(() => {
        mapCanvas.removeAttribute('aria-busy');
        const message = mapCanvas.querySelector('.map-loading');
        message.textContent = 'La carte est indisponible. Retrouvez les événements dans la liste.';
        message.hidden = false;
        mapInitPromise = null;
      });
  }

  const listView = document.querySelector('#listView');
  const mapView = document.querySelector('#auctionMap');
  document.querySelectorAll('[data-view-button]').forEach((button) => {
    button.addEventListener('click', () => {
      const view = button.dataset.viewButton;
      document.querySelectorAll('[data-view-button]').forEach((candidate) => {
        const active = candidate === button;
        candidate.classList.toggle('is-active', active);
        candidate.setAttribute('aria-pressed', String(active));
      });
      document.querySelectorAll('[data-show-favorites]').forEach((candidate) => {
        candidate.classList.remove('is-active');
        candidate.setAttribute('aria-pressed', 'false');
      });
      favoritesOnly = false;
      cards.forEach((card) => { card.hidden = false; });
      if (favoritesEmpty) favoritesEmpty.hidden = true;
      if (visibleResultCount) visibleResultCount.textContent = visibleResultCount.dataset.total || visibleResultCount.textContent;
      if (listView && mapView) {
        listView.hidden = view === 'map';
        mapView.hidden = view !== 'map';
      }
      if (view === 'map') renderMap();
    });
  });
  if (window.location.hash === '#ventes-map') {
    document.querySelector('[data-view-button="map"]')?.click();
    document.querySelector('#ventes')?.scrollIntoView({ block: 'start' });
  } else if (restoredFilterState?.view === 'map' && !favoritesOnly) {
    document.querySelector('[data-view-button="map"]')?.click();
  }

  if (window.location.hash === '#brocantes-map') {
    document.querySelector('[data-view-button="map"]')?.click();
    document.querySelector('#brocantes')?.scrollIntoView({ block: 'start' });
  }

  const brocanteFavoriteKey = 'encheres-radar-brocante-favorites-v1';
  const brocanteFavoriteIds = new Set((storage.get(brocanteFavoriteKey, []) || []).map(String));
  const brocanteCards = [...document.querySelectorAll('[data-brocante-card]')];
  const updateBrocanteFavorites = () => {
    document.querySelectorAll('[data-brocante-favorite-id]').forEach((button) => {
      const active = brocanteFavoriteIds.has(String(button.dataset.brocanteFavoriteId));
      button.setAttribute('aria-pressed', String(active));
      button.setAttribute('aria-label', active ? 'Retirer des favoris' : 'Ajouter aux favoris');
      button.textContent = active ? '♥' : '♡';
    });
    document.querySelectorAll('[data-brocante-favorite-count]').forEach((node) => { node.textContent = String(brocanteFavoriteIds.size); });
  };
  document.addEventListener('click', (event) => {
    const button = event.target.closest('[data-brocante-favorite-id]');
    if (!button) return;
    const id = String(button.dataset.brocanteFavoriteId);
    if (brocanteFavoriteIds.has(id)) brocanteFavoriteIds.delete(id); else brocanteFavoriteIds.add(id);
    storage.set(brocanteFavoriteKey, [...brocanteFavoriteIds]);
    updateBrocanteFavorites();
    announce(brocanteFavoriteIds.has(id) ? 'Événement ajouté aux favoris.' : 'Événement retiré des favoris.');
  });
  document.querySelector('[data-brocante-favorites-only]')?.addEventListener('click', (event) => {
    const enabled = event.currentTarget.getAttribute('aria-pressed') !== 'true';
    event.currentTarget.setAttribute('aria-pressed', String(enabled));
    event.currentTarget.classList.toggle('is-active', enabled);
    let visible = 0;
    brocanteCards.forEach((card) => {
      const show = !enabled || brocanteFavoriteIds.has(String(card.dataset.brocanteId));
      card.hidden = !show;
      if (show) visible += 1;
    });
    const empty = document.querySelector('[data-brocante-favorites-empty]');
    if (empty) empty.hidden = !enabled || visible > 0;
  });
  updateBrocanteFavorites();

  // Administration : le jeton reste uniquement pendant la session du navigateur.
  const adminRoot = document.querySelector('[data-admin-page]');
  if (adminRoot) {
    const tokenInput = document.querySelector('#adminToken');
    const connectButton = document.querySelector('#adminConnect');
    const runAllButton = document.querySelector('#adminRunAll');
    const message = document.querySelector('#adminMessage');
    const sourcesRoot = document.querySelector('#adminSources');
    const systemPanel = document.querySelector('#adminSystemPanel');
    const systemHealth = document.querySelector('#adminSystemHealth');
    const systemUpdated = document.querySelector('#adminSystemUpdated');
    const healthPanel = document.querySelector('#adminHealthPanel');
    const healthSummary = document.querySelector('#adminHealthSummary');
    const healthUpdated = document.querySelector('#adminHealthUpdated');
    const alertsPanel = document.querySelector('#adminAlertsPanel');
    const alertsRoot = document.querySelector('#adminAlerts');
    const runsRoot = document.querySelector('#adminRuns');
    const submissionsRoot = document.querySelector('#adminSubmissions');
    const correctionsRoot = document.querySelector('#adminCorrections');
    const privacyRequestsRoot = document.querySelector('#adminPrivacyRequests');
    const adminTokenKey = 'encheres-radar-admin-token';
    let adminRefreshTimer = null;
    try { tokenInput.value = window.sessionStorage.getItem(adminTokenKey) || ''; } catch (_error) { tokenInput.value = ''; }

    const headers = () => ({ Authorization: `Bearer ${tokenInput.value.trim()}` });
    const setMessage = (text, type = '') => {
      message.textContent = text;
      message.className = `admin-message${type ? ` is-${type}` : ''}`;
    };
    async function adminFetch(path, options = {}) {
      const response = await fetch(path, { ...options, headers: { ...headers(), ...(options.headers || {}) } });
      if (!response.ok) {
        let detail = `Erreur ${response.status}`;
        try { detail = (await response.json()).detail || detail; } catch (_error) { /* réponse non JSON */ }
        throw new Error(detail);
      }
      return response.json();
    }
    const moderationLabel = (status) => ({
      pending: 'En attente', approved: 'Publiée', rejected: 'Refusée',
      processed: 'Traitée', dismissed: 'Classée sans suite',
    }[status] || status);
    function formatAge(minutes) {
      if (minutes === null || minutes === undefined) return 'jamais';
      if (minutes < 2) return 'à l’instant';
      if (minutes < 60) return `il y a ${minutes} min`;
      const hours = Math.floor(minutes / 60);
      return `il y a ${hours} h`;
    }
    function renderHealth(summary) {
      const cards = [
        ['healthy', 'Opérationnelles', summary.healthy || 0],
        ['empty', 'Sans vente actuellement', summary.empty || 0],
        ['running', 'En cours', summary.running || 0],
        ['attention', 'À contrôler', summary.attention || 0],
      ];
      healthSummary.innerHTML = cards.map(([status, label, count]) => `
        <article class="admin-health-card health-${status}"><span>${escapeHtml(label)}</span><strong>${Number(count)}</strong></article>
      `).join('');
      healthUpdated.textContent = `Actualisé ${new Date().toLocaleTimeString('fr-FR', { hour: '2-digit', minute: '2-digit' })}`;
      healthPanel.hidden = false;
    }
    function renderSystem(payload) {
      const labels = { ok: 'Opérationnel', error: 'À contrôler', unknown: 'En attente' };
      systemHealth.innerHTML = (payload.checks || []).map((item) => `
        <article class="admin-health-card system-health-card health-${escapeHtml(item.status || 'unknown')}">
          <span>${escapeHtml(item.label || 'Contrôle')}</span>
          <strong>${escapeHtml(labels[item.status] || labels.unknown)}</strong>
          <small>${escapeHtml(item.message || '')}</small>
        </article>
      `).join('');
      systemUpdated.textContent = payload.checked_at
        ? `Contrôlé ${new Date(payload.checked_at).toLocaleString('fr-FR')}`
        : 'Premier contrôle en attente';
      systemPanel.hidden = false;
    }
    function renderAlerts(items, emailAlerts = {}) {
      const emailState = emailAlerts.status === 'active'
        ? '<span class="admin-email-state is-active">Courriels actifs</span>'
        : '<span class="admin-email-state">Courriels prêts, configuration en attente</span>';
      if (!items.length) {
        alertsRoot.innerHTML = `<div class="admin-alert-empty"><div><strong>Aucune alerte active</strong><span>Les collectes automatiques fonctionnent normalement.</span></div>${emailState}</div>`;
      } else {
        alertsRoot.innerHTML = `<div class="admin-alert-toolbar">${emailState}</div>` + items.map((alert) => `
          <article class="admin-alert admin-alert-${escapeHtml(alert.severity || 'warning')}">
            <div><span class="admin-alert-level">${alert.severity === 'critical' ? 'Prioritaire' : 'Attention'}</span><h3>${escapeHtml(alert.source_name || alert.source_key)}</h3></div>
            <p><strong>${escapeHtml(alert.title)}</strong> — ${escapeHtml(alert.message)}</p>
            ${alert.last_error ? `<p class="admin-alert-error">${escapeHtml(alert.last_error)}</p>` : ''}
            ${alert.source_url ? `<p><a href="${escapeHtml(alert.source_url)}" target="_blank" rel="noopener noreferrer nofollow">Vérifier le lien bloqué →</a></p>` : ''}
            <button class="admin-source-run" type="button" data-alert-run-source="${escapeHtml(alert.source_key)}">Relancer cette source</button>
          </article>`).join('');
        alertsRoot.querySelectorAll('[data-alert-run-source]').forEach((button) => {
          button.addEventListener('click', () => runIngestion(button.dataset.alertRunSource));
        });
      }
      alertsPanel.hidden = false;
    }
    function renderSources(items) {
      sourcesRoot.innerHTML = items.map((source) => `
        <article class="admin-item admin-source-item health-${escapeHtml(source.health_status || 'never')}">
          <div class="admin-item-head"><h3><i class="admin-health-dot" aria-hidden="true"></i>${escapeHtml(source.name || source.key)}</h3><button class="admin-source-run" type="button" data-run-source="${escapeHtml(source.key)}" ${source.enabled ? '' : 'disabled'}>Synchroniser</button></div>
          <div class="admin-item-meta"><span class="admin-pill health-badge ${escapeHtml(source.health_status || 'never')}">${escapeHtml(source.health_label || 'À contrôler')}</span><span class="admin-pill">dernier passage : ${formatAge(source.age_minutes)}</span><span class="admin-pill">lus : ${Number(source.fetched || 0)}</span><span class="admin-pill">ventes actives : ${Number(source.active_listings || 0)}</span>${source.validation_issues ? `<span class="admin-pill">liens bloqués : ${Number(source.validation_issues)}</span>` : ''}${source.duration_seconds !== null ? `<span class="admin-pill">durée : ${Number(source.duration_seconds)} s</span>` : ''}</div>
          ${source.last_error ? `<p class="admin-source-error"><strong>Erreur :</strong> ${escapeHtml(source.last_error)}</p>` : ''}
          ${source.note ? `<details class="admin-source-details"><summary>Règle de collecte</summary><p>${escapeHtml(source.note)}</p></details>` : ''}
        </article>`).join('') || '<p class="muted">Aucune source configurée.</p>';
      sourcesRoot.querySelectorAll('[data-run-source]').forEach((button) => {
        button.addEventListener('click', () => runIngestion(button.dataset.runSource));
      });
    }
    function renderRuns(items) {
      runsRoot.innerHTML = items.map((run) => `
        <article class="admin-item">
          <div class="admin-item-head"><h3>${escapeHtml(run.source)}</h3><span class="admin-pill ${escapeHtml(run.status)}">${escapeHtml(run.status)}</span></div>
          <div class="admin-item-meta"><span class="admin-pill">lus : ${Number(run.fetched || 0)}</span><span class="admin-pill">ajoutés : ${Number(run.inserted || 0)}</span><span class="admin-pill">mis à jour : ${Number(run.updated || 0)}</span></div>
          <p>${run.started_at ? new Date(run.started_at).toLocaleString('fr-FR') : 'Date inconnue'}${run.error ? ` — ${escapeHtml(run.error)}` : ''}</p>
        </article>`).join('') || '<p class="muted">Aucune collecte enregistrée.</p>';
    }
    function renderSubmissions(items) {
      submissionsRoot.innerHTML = items.map((item) => `
        <article class="admin-item moderation-item status-${escapeHtml(item.status)}">
          <div class="admin-item-head"><h3>${escapeHtml(item.title)}</h3><span class="admin-pill moderation-status ${escapeHtml(item.status)}">${escapeHtml(moderationLabel(item.status))}</span></div>
          <div class="admin-item-meta"><span class="admin-pill">${escapeHtml(item.organizer)}</span><span class="admin-pill">${escapeHtml(item.city)}</span><span class="admin-pill">${escapeHtml(item.type)}</span><span class="admin-pill">${escapeHtml(item.start_at)}</span></div>
          <p>Contact : <a href="mailto:${escapeHtml(item.contact_email)}">${escapeHtml(item.contact_name)} — ${escapeHtml(item.contact_email)}</a></p>
          <p><a href="${escapeHtml(item.source_url)}" target="_blank" rel="noopener noreferrer nofollow">Vérifier le lien officiel →</a></p>
          ${item.published_url ? `<p><a href="${escapeHtml(item.published_url)}" target="_blank" rel="noopener noreferrer">Voir la fiche publiée →</a></p>` : ''}
          ${item.status === 'pending' ? `<div class="admin-item-actions"><button type="button" class="admin-action approve" data-submission-status="approved" data-item-id="${Number(item.id)}">Accepter et publier</button><button type="button" class="admin-action reject" data-submission-status="rejected" data-item-id="${Number(item.id)}">Refuser</button></div>` : ''}
        </article>`).join('') || '<p class="muted">Aucune proposition reçue.</p>';
      submissionsRoot.querySelectorAll('[data-submission-status]').forEach((button) => {
        button.addEventListener('click', () => updateModeration('submissions', button.dataset.itemId, button.dataset.submissionStatus, button));
      });
    }
    function renderCorrections(items) {
      correctionsRoot.innerHTML = items.map((item) => `
        <article class="admin-item moderation-item status-${escapeHtml(item.status)}">
          <div class="admin-item-head"><h3>${item.type === 'removal' ? 'Demande de retrait' : 'Demande de correction'}</h3><span class="admin-pill moderation-status ${escapeHtml(item.status)}">${escapeHtml(moderationLabel(item.status))}</span></div>
          <p>${escapeHtml(item.details)}</p>
          <p>Contact : <a href="mailto:${escapeHtml(item.contact_email)}">${escapeHtml(item.contact_email)}</a></p>
          <p><a href="${escapeHtml(item.auction_url)}" target="_blank" rel="noopener noreferrer nofollow">Voir la vente concernée →</a></p>
          ${item.status === 'pending' ? `<div class="admin-item-actions"><button type="button" class="admin-action approve" data-correction-status="processed" data-item-id="${Number(item.id)}">Marquer comme traitée</button><button type="button" class="admin-action neutral" data-correction-status="dismissed" data-item-id="${Number(item.id)}">Classer sans suite</button></div>` : ''}
        </article>`).join('') || '<p class="muted">Aucune demande reçue.</p>';
      correctionsRoot.querySelectorAll('[data-correction-status]').forEach((button) => {
        button.addEventListener('click', () => updateModeration('corrections', button.dataset.itemId, button.dataset.correctionStatus, button));
      });
    }
    function renderPrivacyRequests(items) {
      const typeLabels = { access: 'Accès', rectification: 'Rectification', deletion: 'Effacement', restriction: 'Limitation', opposition: 'Opposition', other: 'Autre demande' };
      privacyRequestsRoot.innerHTML = items.map((item) => `
        <article class="admin-item moderation-item status-${escapeHtml(item.status)}">
          <div class="admin-item-head"><h3>${escapeHtml(typeLabels[item.type] || item.type)}</h3><span class="admin-pill moderation-status ${escapeHtml(item.status)}">${escapeHtml(moderationLabel(item.status))}</span></div>
          <p>${escapeHtml(item.details)}</p>
          <p>Contact : <a href="mailto:${escapeHtml(item.contact_email)}">${escapeHtml(item.contact_email)}</a></p>
          <p class="muted">Reçue le ${new Date(item.created_at).toLocaleString('fr-FR')}</p>
          ${item.status === 'pending' ? `<div class="admin-item-actions"><button type="button" class="admin-action approve" data-privacy-status="processed" data-item-id="${Number(item.id)}">Marquer comme traitée</button><button type="button" class="admin-action neutral" data-privacy-status="dismissed" data-item-id="${Number(item.id)}">Classer sans suite</button></div>` : ''}
        </article>`).join('') || '<p class="muted">Aucune demande reçue.</p>';
      privacyRequestsRoot.querySelectorAll('[data-privacy-status]').forEach((button) => {
        button.addEventListener('click', () => updateModeration('privacy-requests', button.dataset.itemId, button.dataset.privacyStatus, button));
      });
    }
    async function updateModeration(kind, itemId, status, button) {
      const publishes = kind === 'submissions' && status === 'approved';
      const question = publishes
        ? 'Publier cette vente sur Enchères Radar ?'
        : 'Confirmer cette action ?';
      if (!window.confirm(question)) return;
      button.disabled = true;
      setMessage(publishes ? 'Publication de la vente…' : 'Mise à jour…');
      try {
        await adminFetch(`/api/admin/${kind}/${encodeURIComponent(itemId)}/status?status=${encodeURIComponent(status)}`, { method: 'POST' });
        await loadAdmin(true);
        setMessage(publishes ? 'Vente publiée.' : 'Action enregistrée.', 'success');
      } catch (error) {
        setMessage(error.message || 'Impossible d’enregistrer cette action.', 'error');
        button.disabled = false;
      }
    }
    async function loadAdmin(silent = false) {
      const token = tokenInput.value.trim();
      if (!token) { setMessage('Renseignez le jeton ADMIN_TOKEN.', 'error'); return; }
      try { window.sessionStorage.setItem(adminTokenKey, token); } catch (_error) { /* stockage indisponible */ }
      if (!silent) {
        setMessage('Chargement…');
        connectButton.disabled = true;
      }
      try {
        const [system, sources, runs, submissions, corrections, privacyRequests] = await Promise.all([adminFetch('/api/admin/system-health'), adminFetch('/api/admin/sources'), adminFetch('/api/admin/runs'), adminFetch('/api/admin/submissions'), adminFetch('/api/admin/corrections'), adminFetch('/api/admin/privacy-requests')]);
        renderSystem(system);
        renderHealth(sources.summary || {});
        renderAlerts(sources.alerts || [], sources.email_alerts || {});
        renderSources(sources.items || []);
        renderRuns(runs.items || []);
        renderSubmissions(submissions.items || []);
        renderCorrections(corrections.items || []);
        renderPrivacyRequests(privacyRequests.items || []);
        runAllButton.disabled = false;
        if (!silent) setMessage('État chargé.', 'success');
        if (!adminRefreshTimer) {
          adminRefreshTimer = window.setInterval(() => {
            if (!document.hidden && tokenInput.value.trim()) loadAdmin(true);
          }, 60000);
        }
      } catch (error) {
        runAllButton.disabled = true;
        if (!silent) setMessage(error.message || 'Impossible de charger l’administration.', 'error');
      } finally {
        if (!silent) connectButton.disabled = false;
      }
    }
    async function runIngestion(source = '') {
      setMessage(source ? `Synchronisation de ${source}…` : 'Synchronisation de toutes les sources…');
      runAllButton.disabled = true;
      try {
        const path = source ? `/api/admin/ingest?source=${encodeURIComponent(source)}` : '/api/admin/ingest';
        const result = await adminFetch(path, { method: 'POST' });
        const failures = (result.results || []).filter((item) => item.status !== 'success');
        setMessage(failures.length ? `${failures.length} source(s) en erreur. Consultez l’historique.` : 'Synchronisation terminée.', failures.length ? 'error' : 'success');
        await loadAdmin();
      } catch (error) {
        setMessage(error.message || 'Échec de la synchronisation.', 'error');
      } finally {
        runAllButton.disabled = false;
      }
    }
    connectButton.addEventListener('click', () => loadAdmin(false));
    runAllButton.addEventListener('click', () => runIngestion(''));
    tokenInput.addEventListener('keydown', (event) => { if (event.key === 'Enter') loadAdmin(false); });
  }
})();

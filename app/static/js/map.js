// Loaded only when the visitor opens the map.
let leafletReady;

function loadLeaflet(nonce) {
  if (leafletReady) return leafletReady;
  const stylesheet = (href) => new Promise((resolve, reject) => {
    const link = document.createElement('link');
    link.rel = 'stylesheet'; link.href = href;
    link.onload = resolve; link.onerror = reject; document.head.appendChild(link);
  });
  const script = (src) => new Promise((resolve, reject) => {
    const element = document.createElement('script');
    element.src = src; element.nonce = nonce;
    element.onload = resolve; element.onerror = reject; document.head.appendChild(element);
  });
  leafletReady = Promise.all([
    stylesheet('/static/vendor/leaflet-1.9.4/leaflet.css'),
    stylesheet('/static/vendor/leaflet-markercluster-1.5.3/MarkerCluster.css'),
  ]).then(() => script('/static/vendor/leaflet-1.9.4/leaflet.js'))
    .then(() => script('/static/vendor/leaflet-markercluster-1.5.3/leaflet.markercluster.js'))
    .then(() => window.L).catch((error) => { leafletReady = null; throw error; });
  return leafletReady;
}

export async function createRadarMap(canvas, dataElement, nonce) {
  const L = await loadLeaflet(nonce);
  const surface = canvas.querySelector('.map-surface');
  const status = canvas.querySelector('.map-loading');
  const points = JSON.parse(dataElement.textContent || '[]');
  const prefix = dataElement.dataset.detailPrefix || '/encheres/';
  const listPath = dataElement.dataset.listPath || '/';
  const label = dataElement.dataset.itemLabel || 'ventes';
  const groups = new Map();
  points.forEach((point) => {
    if (point.latitude == null || point.longitude == null) return;
    const lat = Number(point.latitude), lon = Number(point.longitude);
    if (!Number.isFinite(lat) || !Number.isFinite(lon) || Math.abs(lat) > 85 || Math.abs(lon) > 180) return;
    const key = `${lat.toFixed(5)}|${lon.toFixed(5)}|${point.city || ''}`;
    if (!groups.has(key)) groups.set(key, { lat, lon, city: point.city, items: [], types: new Set() });
    const group = groups.get(key);
    group.items.push(point); group.types.add(point.type || 'physical');
  });
  const map = L.map(surface, { zoomControl: false, attributionControl: false, minZoom: 3, maxZoom: 19, zoomSnap: .5, zoomDelta: 1,
    scrollWheelZoom: false, worldCopyJump: false, maxBounds: [[-85, -180], [85, 180]], maxBoundsViscosity: 1 }).setView([46.6, 2.5], 5);
  L.control.attribution({ position: 'bottomleft', prefix: false }).addTo(map);
  L.control.scale({ position: 'topleft', imperial: false, maxWidth: 100 }).addTo(map);
  const tiles = L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {
    maxZoom: 19, noWrap: true, keepBuffer: 1, updateWhenIdle: true,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer">OpenStreetMap</a>',
    referrerPolicy: 'strict-origin-when-cross-origin',
  }).addTo(map);
  let tilesLoaded = 0, tilesFailed = 0;
  tiles.on('tileload', () => { tilesLoaded += 1; if (groups.size) status.hidden = true; });
  tiles.on('tileerror', () => { tilesFailed += 1; });
  tiles.on('load', () => {
    if (!tilesLoaded && tilesFailed) {
      status.textContent = 'Fond de carte indisponible. Vous pouvez toujours consulter les événements dans la liste.';
      status.hidden = false;
    }
  });
  const allGroups = [...groups.values()];
  const filtered = window.location.search.length > 1;
  const france = L.latLngBounds([[41.2, -5.7], [51.4, 9.8]]);
  const initialBounds = filtered && allGroups.length
    ? L.latLngBounds(allGroups.map((g) => [g.lat, g.lon])) : france;
  const reset = () => map.fitBounds(initialBounds, { padding: [24, 24], maxZoom: filtered ? 11 : 7, animate: false });
  function cityUrl(city) {
    const query = new URLSearchParams(window.location.search);
    query.set('city', city || '');
    ['page', 'near', 'radius'].forEach((key) => query.delete(key));
    return `${listPath}?${query.toString()}`;
  }
  function popupContent(group) {
    const content = document.createElement('div');
    content.className = 'map-popup-content';
    const title = document.createElement('strong');
    title.textContent = group.items.length > 1 ? `${group.city || 'Ce lieu'} · ${group.items.length} ${label}` : group.items[0].title;
    const city = document.createElement('p');
    city.textContent = group.city || '';
    const link = document.createElement('a');
    const point = group.items[0];
    link.href = group.items.length > 1 ? cityUrl(group.city) : `${prefix}${encodeURIComponent(point.id)}/${encodeURIComponent(point.slug)}`;
    link.textContent = group.items.length > 1 ? `Voir les ${group.items.length} ${label} →` : 'Voir la fiche →';
    content.append(title, city, link);
    return content;
  }
  const icon = (count, type = 'mixed') => {
    const dot = document.createElement('span');
    dot.className = 'map-dot'; dot.dataset.type = type;
    dot.textContent = count > 1 ? String(count) : '•';
    dot.setAttribute('aria-label', `${count} ${label}. Touchez pour consulter ou zoomer.`);
    return L.divIcon({ html: dot, className: 'radar-map-marker', iconSize: [44, 44], iconAnchor: [22, 22] });
  };
  const clusters = L.markerClusterGroup({
    maxClusterRadius: 60, showCoverageOnHover: false, spiderfyOnMaxZoom: true,
    spiderfyDistanceMultiplier: 1.4, chunkedLoading: true, animate: false,
    iconCreateFunction: (cluster) => icon(cluster.getAllChildMarkers().reduce((sum, marker) => sum + marker.options.radarCount, 0)),
  });
  const markers = allGroups.map((group) => {
    const title = `${group.city || 'Ce lieu'} · ${group.items.length} ${label}`;
    const type = group.types.size === 1 ? [...group.types][0] : 'mixed';
    return L.marker([group.lat, group.lon], { title, alt: title, keyboard: true, radarCount: group.items.length,
      icon: icon(group.items.length, type) }).bindPopup(() => popupContent(group), {
      maxWidth: Math.min(300, canvas.clientWidth - 100), minWidth: 160,
      autoPanPaddingTopLeft: [15, 60], autoPanPaddingBottomRight: [75, 30],
    });
  });
  clusters.addLayers(markers);
  clusters.addTo(map);
  map.on('popupopen', (event) => {
    event.popup.getElement()?.querySelector('.leaflet-popup-close-button')?.setAttribute('aria-label', 'Fermer les informations');
  });
  const zoomIn = canvas.querySelector('[data-map-zoom-in]');
  const zoomOut = canvas.querySelector('[data-map-zoom-out]');
  zoomIn.addEventListener('click', () => map.zoomIn());
  zoomOut.addEventListener('click', () => map.zoomOut());
  canvas.querySelector('[data-map-zoom-reset]').addEventListener('click', () => { map.closePopup(); reset(); });
  const locateButton = canvas.querySelector('[data-map-locate]');
  const locationStatus = canvas.closest('#auctionMap').querySelector('.map-location-status');
  let userPosition, userAccuracy;
  const locationMessage = (message) => { locationStatus.textContent = message; locationStatus.hidden = false; };
  locateButton.addEventListener('click', () => {
    if (!navigator.geolocation) { locationMessage('La localisation n’est pas disponible. Vous pouvez saisir une ville dans la recherche.'); return; }
    locateButton.disabled = true;
    locateButton.textContent = 'Localisation…';
    locationMessage('Recherche de votre position…');
    navigator.geolocation.getCurrentPosition((position) => {
      const point = [position.coords.latitude, position.coords.longitude];
      userPosition?.remove(); userAccuracy?.remove();
      const accuracy = Number(position.coords.accuracy);
      if (Number.isFinite(accuracy) && accuracy > 0) {
        userAccuracy = L.circle(point, { radius: accuracy, color: '#1769aa', weight: 1, fillOpacity: .12, interactive: false }).addTo(map);
      }
      userPosition = L.circleMarker(point, { radius: 7, color: '#fff', weight: 3, fillColor: '#1769aa', fillOpacity: 1, interactive: false }).addTo(map);
      map.setView(point, 12);
      locationMessage(`Votre position est indiquée en bleu${Number.isFinite(accuracy) ? ` · précision estimée : ${Math.max(1, Math.round(accuracy))} m` : ''}.`);
      locateButton.disabled = false; locateButton.textContent = 'Me localiser';
    }, (error) => {
      locationMessage(error.code === 1 ? 'Localisation refusée. Vous pouvez saisir une ville dans la recherche.'
        : 'Position indisponible. Réessayez ou saisissez une ville dans la recherche.');
      locateButton.disabled = false; locateButton.textContent = 'Me localiser';
    }, { enableHighAccuracy: true, timeout: 12000, maximumAge: 60000 });
  });
  map.on('zoomend', () => { zoomIn.disabled = map.getZoom() >= 19; zoomOut.disabled = map.getZoom() <= 3; });
  let initialViewSet = false;
  if (!allGroups.length) { status.textContent = 'Aucun événement de cette sélection ne comporte de coordonnées.'; status.hidden = false; }
  const resize = () => {
    if (!canvas.clientWidth) return;
    map.invalidateSize({ pan: false });
    if (!initialViewSet) { initialViewSet = true; reset(); }
  };
  resize();
  new ResizeObserver(resize).observe(canvas);
  return map;
}

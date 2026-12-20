// Optional browser regression: NODE_PATH=<playwright modules> node tests/browser/mobile_map.cjs
const assert = require('node:assert/strict');
const { chromium } = require('playwright');
const base = process.env.MAP_TEST_BASE_URL || 'http://127.0.0.1:8768';
const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE;
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function ready(page) {
  await page.waitForFunction(() => window.L && !document.querySelector('#mapCanvas').hasAttribute('aria-busy'));
  await page.waitForFunction(() => document.querySelectorAll('.radar-map-marker').length > 0);
  await delay(300);
}
async function tileZoom(page) {
  return page.evaluate(() => Math.max(...[...document.querySelectorAll('.leaflet-tile')]
    .map((tile) => Number(new URL(tile.src).pathname.split('/')[1]))));
}
async function dimensions(page) {
  return page.evaluate(() => {
    const canvas = document.querySelector('#mapCanvas').getBoundingClientRect();
    const controls = document.querySelector('.map-zoom-controls').getBoundingClientRect();
    const marker = document.querySelector('.radar-map-marker')?.getBoundingClientRect();
    return { width: innerWidth, overflow: document.documentElement.scrollWidth > innerWidth,
      canvas: { left: canvas.left, right: canvas.right, width: canvas.width },
      controls: { left: controls.left, right: controls.right }, marker: marker?.width, scale: visualViewport.scale };
  });
}

(async () => {
  const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
  try {
    for (const width of [320, 390]) for (const path of ['/', '/brocantes']) {
      const context = await browser.newContext({ viewport: { width, height: 844 }, isMobile: true, hasTouch: true, deviceScaleFactor: 2,
        permissions: ['geolocation'], geolocation: { latitude: 48.8566, longitude: 2.3522, accuracy: 25 } });
      const page = await context.newPage();
      await page.addInitScript(() => {
        window.geoCalls = 0;
        const locate = navigator.geolocation.getCurrentPosition.bind(navigator.geolocation);
        navigator.geolocation.getCurrentPosition = (...args) => { window.geoCalls += 1; locate(...args); };
      });
      const errors = [], requests = [];
      page.on('pageerror', (error) => errors.push(error.message));
      page.on('request', (request) => requests.push(request.url()));
      await page.goto(base + path);
      assert(!requests.some((url) => url.includes('tile.openstreetmap.org') || url.includes('/vendor/leaflet')), 'List view must not load maps');
      await page.locator('[data-view-button="map"]').click();
      await ready(page);
      await page.locator('#mapCanvas').scrollIntoViewIfNeeded();
      const before = await dimensions(page);
      assert(!before.overflow && before.canvas.right <= width, 'Map fits the screen');
      assert(before.controls.right <= width && before.controls.left >= 0, 'Zoom controls stay on screen');
      const z0 = await tileZoom(page);
      await page.getByRole('button', { name: 'Zoomer', exact: true }).click();
      await delay(300);
      await page.getByRole('button', { name: 'Zoomer', exact: true }).click();
      await delay(450);
      assert((await tileZoom(page)) > z0, 'Zoom loads a more detailed cartographic level');
      assert(Math.abs((await dimensions(page)).marker - before.marker) < 1, 'Markers stay the same size');
      const cdp = await context.newCDPSession(page);
      const box = await page.locator('#mapSurface').boundingBox();
      const x = box.x + box.width / 2, y = box.y + box.height / 2;
      const z1 = await tileZoom(page);
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x: x - 35, y, id: 1 }, { x: x + 35, y, id: 2 }] });
      for (let gap = 42; gap <= 91; gap += 7) {
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x - gap, y, id: 1 }, { x: x + gap, y, id: 2 }] });
        await delay(25);
      }
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      await delay(450);
      assert((await tileZoom(page)) > z1, 'Real two-finger pinch zooms the map');
      assert.equal((await dimensions(page)).scale, 1, 'Pinch does not zoom the web page');
      const pan0 = await page.locator('.leaflet-map-pane').getAttribute('style');
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: [{ x, y, id: 1 }] });
      for (let dx = 10; dx <= 60; dx += 10) {
        await cdp.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: x + dx, y: y + 20, id: 1 }] });
        await delay(25);
      }
      await cdp.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] });
      await delay(350);
      assert.notEqual(await page.locator('.leaflet-map-pane').getAttribute('style'), pan0, 'Finger drag pans the map');
      await page.getByRole('button', { name: 'Recentrer la carte' }).click();
      await delay(350);
      // Drill into a geographic group, then open one city's information.
      for (let step = 0; step < 8 && !(await page.locator('.leaflet-popup').count()); step++) {
        const index = await page.evaluate(() => {
          const map = document.querySelector('#mapSurface').getBoundingClientRect();
          return [...document.querySelectorAll('.radar-map-marker')].findIndex((marker) => {
            const r = marker.getBoundingClientRect();
            return r.left > map.left + 5 && r.right < map.right - 70 && r.top > map.top + 40 && r.bottom < map.bottom - 30;
          });
        });
        assert(index >= 0, 'There is a reachable marker');
        await page.locator('.radar-map-marker').nth(index).tap();
        await delay(400);
      }
      const link = page.locator('.map-popup-content a');
      await link.waitFor({ state: 'visible' });
      const href = await link.getAttribute('href');
      assert(href.startsWith(path === '/' ? '/' : '/brocantes'), 'Popup uses the correct catalog');
      const response = await page.request.get(base + href);
      assert.equal(response.status(), 200, 'Popup link opens a working result or detail page');
      await page.getByRole('button', { name: 'Fermer les informations' }).click();
      assert.equal(await page.evaluate(() => window.geoCalls), 0, 'No automatic geolocation request');
      await page.getByRole('button', { name: 'Me localiser', exact: true }).click();
      await page.waitForFunction(() => document.querySelector('.map-location-status').textContent.includes('indiquée en bleu'));
      assert.equal(await page.evaluate(() => window.geoCalls), 1);
      assert((await page.locator('.map-location-status').textContent()).includes('25 m'));
      assert(await page.locator('path[fill="#1769aa"]').count(), 'Location point is displayed');
      await page.evaluate(() => { navigator.geolocation.getCurrentPosition = (_ok, fail) => fail({ code: 1 }); });
      await page.getByRole('button', { name: 'Me localiser', exact: true }).click();
      assert((await page.locator('.map-location-status').textContent()).includes('refusée'));
      assert(await page.getByRole('button', { name: 'Me localiser', exact: true }).isEnabled());
      await page.setViewportSize({ width: 844, height: 390 });
      await delay(300);
      const rotated = await dimensions(page);
      assert(!rotated.overflow && rotated.controls.right <= 844, 'Map survives rotation');
      assert.equal(errors.length, 0, errors.join('\n'));
      console.log(JSON.stringify({ path, width, pinch: true, pan: true, fixedMarkerSize: true, popup: true, rotation: true, geolocation: true, geolocationDenied: true }));
      await context.close();
    }
  } finally { await browser.close(); }
})().catch((error) => { console.error(error); process.exitCode = 1; });

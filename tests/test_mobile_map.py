from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from app.main import app


def test_both_catalogs_have_one_shared_accessible_map_and_visible_controls():
    with TestClient(app) as client:
        for path in ('/', '/brocantes'):
            soup = BeautifulSoup(client.get(path).text, 'html.parser')
            maps = soup.select('#mapCanvas')
            assert len(maps) == 1
            assert maps[0]['aria-describedby'] == 'mapHelp'
            assert maps[0].select_one('.map-surface')
            assert len(maps[0].select('.map-zoom-controls button[aria-label]')) == 3
            assert maps[0].select_one('button[data-map-locate]').text == 'Me localiser'
            assert not soup.select('script[src*="leaflet"]')
            assert soup.select_one('#auctionMap').has_attr('hidden')
            assert not soup.select('.france-shape')


def test_local_cartographic_assets_are_served_without_a_cdn_dependency():
    with TestClient(app) as client:
        for path in ('/static/js/map.js', '/static/vendor/leaflet-1.9.4/leaflet.js', '/static/vendor/leaflet-markercluster-1.5.3/leaflet.markercluster.js'):
            response = client.get(path)
            assert response.status_code == 200
            assert 'javascript' in response.headers['content-type']
        assert client.get('/static/vendor/leaflet-1.9.4/leaflet.css').headers['content-type'].startswith('text/css')
        assert 'Copyright' in client.get('/static/vendor/leaflet-1.9.4/LICENSE').text

import re
from datetime import datetime

from fastapi.testclient import TestClient

from app.main import app, STYLESHEET_VERSION


def form_token(client: TestClient, path: str) -> str:
    response = client.get(path)
    match = re.search(r'name="form_token" value="([^"]+)"', response.text)
    assert match
    return match.group(1)


def test_public_pages_and_feeds_render():
    with TestClient(app) as client:
        paths = [
            "/", "/api/health", "/api/auctions", "/observatoire", "/sources",
            "/guides/acheter-aux-encheres", "/mentions-legales", "/confidentialite",
            "/guides", "/guides/encherir-en-ligne", "/guides/acheter-vehicule",
            "/guides/ventes-judiciaires-et-publiques",
            "/guides/comment-fonctionne-vente-encheres",
            "/guides/frais-adjudicataire",
            "/guides/encheres-en-ligne-ou-en-salle",
            "/guides/frais-vente-encheres",
            "/guides/vente-judiciaire-ou-volontaire",
            "/guides/acheter-art-mobilier-encheres",
            "/guides/acheter-bijoux-montres-encheres",
            "/guides/acheter-cheval-encheres",
            "/guides/glossaire-encheres",
            "/outils/calculateur-cout", "/static/js/calculator.js",
            "/cookies", "/rss.xml", "/sitemap.xml", "/robots.txt", "/ads.txt",
            "/static/css/app.css", "/static/js/app.js", "/administration",
            "/static/images/categories/art-et-mobilier.webp",
            "/static/logo-mark.svg", "/static/favicon.svg", "/static/apple-touch-icon.png",
            "/static/social-card.png",
            "/proposer-une-vente",
            "/signaler-une-vente",
            "/alertes-email",
            "/kit-partenaires", "/static/badges/vu-sur-encheres-radar.svg",
        ]
        for path in paths:
            response = client.get(path)
            assert response.status_code == 200, path
        assert client.get("/static/images/categories/art-et-mobilier.webp").headers["content-type"] == "image/webp"
        assert client.get("/static/badges/vu-sur-encheres-radar.svg").headers["content-type"] == "image/svg+xml"
        home = client.get("/").text
        assert 'rel="icon" href="http://testserver/static/logo-mark.svg?v=20260821-logo-officiel"' in home
        assert 'href="http://testserver/static/apple-touch-icon.png?v=20260821-logo-officiel"' in home
        assert home.count('src="http://testserver/static/logo-mark.svg?v=20260821-logo-officiel"') == 2
        assert '<meta property="og:image" content="http://testserver/static/social-card.png?v=20260827">' in home
        assert '<meta name="twitter:card" content="summary_large_image">' in home
        assert 'href="/administration"' not in home


def test_monthly_observatory_keeps_only_aggregate_figures():
    with TestClient(app) as client:
        month = datetime.now().strftime("%Y-%m")
        response = client.get(f"/observatoire/mois/{month}")
        assert response.status_code == 200
        assert "Photographies mensuelles du calendrier" in client.get("/observatoire").text
        assert "Aucune vente terminée n’est archivée" in client.get("/observatoire").text
        assert "seulement des totaux" in response.text
        assert f"/observatoire/mois/{month}" in client.get("/sitemap.xml").text


def test_csp_uses_a_fresh_nonce_and_all_scripts_are_authorized():
    with TestClient(app) as client:
        first = client.get("/")
        second = client.get("/")
        first_csp = first.headers["content-security-policy"]
        second_csp = second.headers["content-security-policy"]
        first_nonce = re.search(r"'nonce-([^']+)'", first_csp).group(1)
        second_nonce = re.search(r"'nonce-([^']+)'", second_csp).group(1)
        assert first_nonce != second_nonce
        assert "object-src 'none'" in first_csp
        assert "base-uri 'none'" in first_csp
        assert "'strict-dynamic'" in first_csp
        scripts = re.findall(r"<script\b([^>]*)>", first.text)
        assert scripts
        assert all(f'nonce="{first_nonce}"' in attributes for attributes in scripts)
        assert "onsubmit=" not in client.get("/outils/calculateur-cout").text


def test_untrusted_host_is_rejected_before_routing():
    with TestClient(app) as client:
        response = client.get("/api/admin/runs", headers={"Host": "attacker.invalid"})
        assert response.status_code == 400
        assert response.text == "Invalid host header"


def test_html_preloads_the_exact_stylesheet_used_by_the_page():
    with TestClient(app) as client:
        for path in ("/", "/?type=online", "/observatoire", "/guides", "/administration"):
            response = client.get(path)
            stylesheets = re.findall(r'<link rel="stylesheet" href="([^"]+)"', response.text)
            assert len(stylesheets) == 1
            stylesheet_url = stylesheets[0]
            assert response.headers["link"] == f"<{stylesheet_url}>; rel=preload; as=style"
            assert client.get(stylesheet_url).status_code == 200
            assert response.text.index('rel="stylesheet"') < response.text.index('property="og:site_name"')
        assert client.get("/administration").headers["cache-control"] == "no-store"


def test_non_page_responses_do_not_preload_css():
    with TestClient(app) as client:
        for path in (
            "/api/health", "/api/auctions", "/api/admin/sources", "/rss.xml",
            "/static/css/app.css", "/google35947779e611caa8.html", "/page-inexistante",
        ):
            assert "link" not in client.get(path).headers, path


def test_home_uses_light_radar_hero_without_old_diagonal_pattern():
    with TestClient(app) as client:
        page = client.get("/")
        css = client.get("/static/css/app.css")
        assert "/static/js/app.js?v=20261028-mobile-map" in page.text
        assert "linear-gradient(90deg, #102b24" in css.text
        assert "background-size: 46px 46px" not in css.text


def test_filtered_map_can_reset_all_results():
    with TestClient(app) as client:
        filtered = client.get("/?city=Lyon")
        unfiltered = client.get("/")
        assert filtered.status_code == 200
        assert 'href="/#ventes-map"' in filtered.text
        assert "Réinitialiser la recherche" in filtered.text
        assert 'href="/#ventes-map"' not in unfiltered.text
        assert "window.location.hash === '#ventes-map'" in client.get("/static/js/app.js").text


def test_filters_are_visible_removable_and_selects_auto_submit():
    with TestClient(app) as client:
        page = client.get("/?q=montre&type=online&date=7")
        assert page.status_code == 200
        assert "Filtres actifs" in page.text
        assert "Recherche : montre" in page.text
        assert "En ligne" in page.text
        assert "Dans les 7 jours" in page.text
        assert 'href="/?type=online&amp;date=7"' in page.text
        assert 'href="/">Tout effacer</a>' in page.text
        assert 'action="/"' in page.text
        assert 'action="/#ventes"' not in page.text
        javascript = client.get("/static/js/app.js").text
        assert "searchForm.requestSubmit()" in javascript
        assert "rememberFilterScroll" in javascript
        assert "window.scrollTo" in javascript
        assert "input[name=\"day\"], input[name=\"horizon\"]" in javascript
        assert 'class="map-scroll"' in page.text


def test_pagination_has_direct_page_numbers(monkeypatch):
    from dataclasses import replace
    import app.main as main_module
    monkeypatch.setattr(main_module, "settings", replace(main_module.settings, items_per_page=3))
    with TestClient(app) as client:
        page = client.get("/?page=2")
        assert page.status_code == 200
        assert 'class="pagination-pages"' in page.text
        assert 'aria-current="page">2</a>' in page.text
        assert 'href="/#ventes"' in page.text
        assert "page=3#ventes" in page.text


def test_listing_counters_match_the_selection_not_the_page_or_global_totals(monkeypatch):
    from bs4 import BeautifulSoup
    from dataclasses import replace
    import app.main as main_module

    monkeypatch.setattr(main_module, "settings", replace(main_module.settings, items_per_page=2))
    with TestClient(app) as client:
        all_items = client.get("/api/auctions?limit=200").json()["items"]
        assert len(all_items) > 2
        queries = [
            {}, {"type": "online"}, {"type": "physical"}, {"type": "hybrid"},
            {"category": all_items[0]["category"]}, {"near": "Lyon", "radius": "50"},
            {"q": "aucun-resultat-test-xyz"}, {"day": "2000-01-01"},
        ]
        for query in queries:
            expected = client.get("/api/auctions", params={**query, "limit": 200}).json()["items"]
            soup = BeautifulSoup(client.get("/", params=query).text, "html.parser")
            actual = {node["data-selection-count"]: int(node.strong.text) for node in soup.select("[data-selection-count]")}
            assert actual["total"] == len(expected), query
            for mode in ("online", "physical", "hybrid"):
                assert actual[mode] == sum(item["type"] == mode for item in expected), query
            assert sum(actual[mode] for mode in ("online", "physical", "hybrid")) == actual["total"]
            assert int(soup.select_one(".hero-stat strong").text) == len(all_items)
            assert len(soup.select("[data-auction-card]")) <= 2
        assert not BeautifulSoup(client.get("/?day=2000-01-01").text, "html.parser").select(".discovery-section")


def test_search_accessibility_and_continuity_hooks():
    from bs4 import BeautifulSoup

    with TestClient(app) as client:
        soup = BeautifulSoup(client.get("/").text, "html.parser")
        form = soup.select_one('form[role="search"]')
        assert form["method"] == "get"
        assert form.select_one("button[type=submit]").find_previous("input")["name"] == "near"
        assert soup.select_one('#interactionNotice[role="status"][aria-live="polite"]')
        javascript = client.get("/static/js/app.js").text
        assert "restoredFilterState?.view === 'map'" in javascript
        assert "field.focus({ preventScroll: true })" in javascript
        assert "event.key === 'Escape'" in javascript
        assert "previousRestoration" in javascript
        assert "pageshow" in javascript
        assert "Vente ajoutée aux favoris" in javascript
        assert "prefers-reduced-motion: reduce" in client.get("/static/css/app.css").text


def test_public_sources_page_hides_disabled_sources(monkeypatch):
    import app.main as main_module
    monkeypatch.setattr(main_module, "load_sources", lambda: [
        {"key": "active", "name": "Source active", "connector": "html", "enabled": True, "rights_basis": "public_metadata", "note": ""},
        {"key": "disabled", "name": "Source désactivée", "connector": "html", "enabled": False, "rights_basis": "permission", "note": ""},
    ])
    with TestClient(app) as client:
        response = client.get("/sources")
        assert response.status_code == 200
        assert "Source active" in response.text
        assert "Source désactivée" not in response.text


def test_partner_kit_contains_local_badge_and_backlink_code():
    with TestClient(app) as client:
        response = client.get("/kit-partenaires")
        assert response.status_code == 200
        assert "Vu sur Enchères Radar" in response.text
        assert "https://encheresradar.fr/static/badges/vu-sur-encheres-radar.svg" in response.text
        assert "Demande de lien retour" in response.text
        assert '<meta name="robots" content="noindex,nofollow">' in response.text
        assert 'href="/kit-partenaires"' in client.get("/sources").text
        assert 'href="/kit-partenaires">Kit partenaires</a>' in client.get("/").text


def test_cookie_page_describes_only_real_storage_and_hides_dev_configuration():
    with TestClient(app) as client:
        response = client.get("/cookies")
        assert response.status_code == 200
        assert "Aucun cookie publicitaire actuellement" in response.text
        assert "encheres-radar-favorites-v1" in response.text
        assert "encheres-radar-admin-token" in response.text
        assert "encheres-radar-filter-scroll" in response.text
        assert "cf_clearance" in response.text
        assert "14 septembre 2026" in response.text
        assert "data-clear-favorites" in response.text
        assert "cookie-layout" in response.text
        assert 'data-label="Consentement"' in response.text
        assert "ADS_ENABLED=false" not in response.text
        assert "version livrée" not in response.text
        assert "Cookies et stockages locaux utilisés" in response.text


def test_privacy_page_is_complete_and_accepts_private_requests():
    with TestClient(app) as client:
        page = client.get("/confidentialite")
        assert page.status_code == 200
        assert "Cardoso Jean-Marie" in page.text
        assert "Exercer mes droits" in page.text
        assert "12 mois maximum" in page.text
        assert "3 ans maximum" in page.text
        assert "Modèle à adapter" not in page.text
        assert "example.invalid" not in page.text
        response = client.post("/confidentialite", data={
            "form_token": form_token(client, "/confidentialite"),
            "request_type": "access",
            "contact_email": "privacy-test@example.fr",
            "details": "Je souhaite recevoir les données me concernant.",
            "privacy_notice": "yes",
        })
        assert response.status_code == 200
        assert "Demande envoyée" in response.text
        assert client.get("/api/admin/privacy-requests").status_code == 401
        admin = client.get("/api/admin/privacy-requests", headers={"Authorization": "Bearer test-admin-token-0123456789abcdef"})
        assert admin.status_code == 200
        assert any(item["contact_email"] == "privacy-test@example.fr" for item in admin.json()["items"])


def test_legal_notice_identifies_publisher_and_real_providers_without_placeholders():
    with TestClient(app) as client:
        response = client.get("/mentions-legales")
        assert response.status_code == 200
        assert "Cardoso Jean-Marie" in response.text
        assert "Directeur de la publication" in response.text
        assert "OVH SAS" in response.text
        assert "2 rue Kellermann" in response.text
        assert "Cloudflare, Inc." in response.text
        assert 'href="/confidentialite#exercer-mes-droits"' in response.text
        assert 'href="/signaler-une-vente"' in response.text
        assert response.text.count('href="https://softetudes.fr"') == 1
        assert "Autre projet de l’éditeur" in response.text
        assert "Conception et maintenance technique" not in response.text
        assert "partenaire Soft Études" not in response.text
        assert "À compléter" not in response.text
        assert "example.invalid" not in response.text


def test_interior_pages_share_radar_header_styles():
    with TestClient(app) as client:
        for path in ('/observatoire', '/guides', '/sources', '/proposer-une-vente',
                     '/signaler-une-vente', '/favoris', '/mentions-legales',
                     '/confidentialite', '/cookies', '/outils/calculateur-cout'):
            page = client.get(path)
            assert page.status_code == 200
            assert 'page-hero' in page.text
            assert STYLESHEET_VERSION in page.text
            assert page.text.count('<h1') == 1
        css = client.get('/static/css/app.css').text
        assert '.hero::before, .page-hero::before, .detail-hero::before' in css
        assert '.hero::after, .page-hero::after, .detail-hero::after' in css


def test_guides_form_a_complete_internal_content_hub():
    with TestClient(app) as client:
        index = client.get("/guides")
        assert 'class="page-section guides-index-content"' in index.text
        assert "Les bons réflexes pour préparer votre achat" in index.text
        assert STYLESHEET_VERSION in index.text
        assert index.status_code == 200
        assert "Bien préparer une vente aux enchères" in index.text
        assert "Acheter un véhicule aux enchères" in index.text
        assert 'type="application/ld+json"' in index.text

        guide = client.get("/guides/encherir-en-ligne")
        assert guide.status_code == 200
        assert "Dans ce guide" in guide.text
        assert "Sources utiles" in guide.text
        assert "Rédaction Enchères Radar" in guide.text
        assert "DGCCRF" in guide.text
        assert "Questions fréquentes" in guide.text
        assert '"@type": "FAQPage"' in guide.text
        sitemap = client.get("/sitemap.xml").text
        assert "/guides/encherir-en-ligne" in sitemap
        assert "/guides/acheter-vehicule" in sitemap


def test_specialized_guides_and_email_alert_waiting_page():
    with TestClient(app) as client:
        sitemap = client.get("/sitemap.xml").text
        for slug in (
            "acheter-art-mobilier-encheres", "acheter-bijoux-montres-encheres",
            "acheter-cheval-encheres", "glossaire-encheres",
        ):
            response = client.get(f"/guides/{slug}")
            assert response.status_code == 200
            assert '"@type": "FAQPage"' in response.text
            assert f"/guides/{slug}" in sitemap
        alert_page = client.get("/alertes-email")
        assert alert_page.status_code == 200
        assert "Service préparé, pas encore activé" in alert_page.text
        assert "/alertes-email" in sitemap


def test_email_alert_requires_confirmation(monkeypatch):
    captured = {}
    monkeypatch.setattr("app.main.email_alerts_configured", lambda: True)
    monkeypatch.setattr(
        "app.main.send_confirmation_email",
        lambda email, token, filters: captured.update(email=email, token=token, filters=filters),
    )
    with TestClient(app) as client:
        token = form_token(client, "/alertes-email")
        response = client.post("/alertes-email", data={
            "form_token": token,
            "email": "alerte-test@example.fr",
            "category": "",
            "region": "",
            "auction_type": "",
            "consent": "yes",
        })
        assert response.status_code == 200
        assert "Vérifiez votre boîte email" in response.text
        assert captured["email"] == "alerte-test@example.fr"
        confirmation = client.get("/alertes-email/confirmer", params={"token": captured["token"]})
        assert confirmation.status_code == 200
        assert "Alerte activée" in confirmation.text
        reused = client.get("/alertes-email/confirmer", params={"token": captured["token"]})
        assert "Lien invalide ou déjà utilisé" in reused.text


def test_five_priority_guides_are_complete_indexable_articles():
    expected = {
        "comment-fonctionne-vente-encheres": ("Comment fonctionne une vente aux enchères ?", "Identifier l’organisateur et le type de vente"),
        "frais-adjudicataire": ("Frais adjudicataire : que paie réellement l’acheteur ?", "Taux TTC et assiette de calcul"),
        "encheres-en-ligne-ou-en-salle": ("Enchères en ligne ou en salle : comment choisir ?", "Live et enchères chronométrées"),
        "frais-vente-encheres": ("Quels frais faut-il prévoir lors d’une vente aux enchères ?", "Transport, manutention et stockage"),
        "vente-judiciaire-ou-volontaire": ("Vente judiciaire et vente volontaire : comprendre la différence", "Information et garanties"),
    }
    with TestClient(app) as client:
        index = client.get("/guides").text
        sitemap = client.get("/sitemap.xml").text
        for slug, (h1, h3) in expected.items():
            response = client.get(f"/guides/{slug}")
            assert response.status_code == 200
            assert f"<h1>{h1}</h1>" in response.text
            assert f"<h3>{h3}</h3>" in response.text
            assert '"@type": "FAQPage"' in response.text
            assert "Pour aller plus loin" in response.text
            assert "Conseil des maisons de vente" in response.text or "Service-Public.fr" in response.text
            assert f'href="/guides/{slug}"' in index
            assert f"/guides/{slug}" in sitemap


def test_cost_calculator_is_private_by_design_and_indexable():
    with TestClient(app) as client:
        response = client.get("/outils/calculateur-cout")
        assert response.status_code == 200
        assert "Calculez le vrai coût avant d’enchérir" in response.text
        assert "Aucune donnée envoyée" in response.text
        assert 'data-cost-calculator' in response.text
        assert 'value="10000"' in response.text
        assert "Exemple modifiable" in response.text
        assert "Recharger l’exemple" in response.text
        assert 'type="application/ld+json"' in response.text
        assert "/static/js/calculator.js" in response.text
        assert "/outils/calculateur-cout" in client.get("/sitemap.xml").text


def test_home_contains_map_and_favorites_controls():
    with TestClient(app) as client:
        response = client.get("/")
        assert "Enchères Radar" in response.text
        assert 'id="mapData"' in response.text
        assert "Montélimar" in response.text
        assert "data-favorite-id" in response.text
        assert "Alerte RSS" in response.text
        assert "Dernière mise à jour :" in response.text
        assert "Ventes aux enchères</a>" in response.text
        assert "Brocantes et vide-greniers</a>" in response.text
        assert "Trouvez votre prochaine vente" in response.text
        assert "Voir le calendrier complet" in response.text
        assert "/static/images/categories/art-et-mobilier.webp" in response.text
        assert "Espace publicitaire" not in response.text
        assert 'class="ad-slot' not in response.text
        assert "pagead2.googlesyndication.com" not in response.text


def test_observatory_has_original_upcoming_activity_views():
    with TestClient(app) as client:
        response = client.get("/observatoire")
        assert response.status_code == 200
        assert "Calendrier des prochaines ventes" in response.text
        assert "Répartition dans le temps" in response.text
        assert "Villes les plus actives" in response.text
        assert "Répartition par format" in response.text
        assert "statistique officielle" in response.text
        assert "/ville/" in response.text
        assert 'href="/villes"' in response.text
        assert 'href="/regions"' in response.text
        assert "Voir la sélection" in response.text
        assert "<span>aujourd’hui</span>" in response.text
        assert "dans les 24 heures" not in response.text
        assert "calendar-row-link" in response.text
        assert '/?type=' in response.text
        assert "Ce qui vient d’apparaître" in response.text
        assert "durant les 7 derniers jours" in response.text
        assert "Le calendrier progresse-t-il ?" in response.text


def test_observatory_directories_link_to_filtered_sales():
    with TestClient(app) as client:
        cities = client.get("/villes")
        regions = client.get("/regions")
        assert cities.status_code == 200
        assert regions.status_code == 200
        assert "Toutes les villes représentées" in cities.text
        assert "Toutes les régions couvertes" in regions.text
        assert 'href="/ville/montelimar"' in cities.text
        assert 'href="/region/auvergne-rhone-alpes"' in regions.text
        assert client.get("/ville/montelimar").status_code == 200
        assert client.get("/?date=7").status_code == 200
        assert client.get("/?horizon=8-14").status_code == 200
        assert "/villes" in client.get("/sitemap.xml").text


def test_observatory_region_and_category_pages_are_dynamic_and_indexable():
    with TestClient(app) as client:
        observatory = client.get("/observatoire")
        assert '/observatoire/region/auvergne-rhone-alpes' in observatory.text
        assert '/observatoire/categorie/art-et-mobilier' in observatory.text

        region = client.get("/observatoire/region/auvergne-rhone-alpes")
        assert region.status_code == 200
        assert "Synthèse automatique" in region.text
        assert "sont actuellement référencées" in region.text
        assert '<meta name="robots" content="index,follow,max-image-preview:large">' in region.text
        assert '"dateModified"' in region.text

        category = client.get("/observatoire/categorie/art-et-mobilier")
        assert category.status_code == 200
        assert "Régions les plus représentées" in category.text
        sitemap = client.get("/sitemap.xml").text
        assert "/observatoire/region/auvergne-rhone-alpes" in sitemap
        assert "/observatoire/categorie/art-et-mobilier" not in sitemap
        assert '<meta name="robots" content="noindex,nofollow">' in category.text


def test_one_sale_city_is_indexable_and_search_queries_are_noindex():
    with TestClient(app) as client:
        city = client.get("/ville/montelimar")
        assert city.status_code == 200
        assert "Ventes aux enchères à Montélimar" in city.text
        assert '<link rel="canonical" href="http://testserver/ville/montelimar">' in city.text
        assert '<meta name="robots" content="index,follow,max-image-preview:large">' in city.text
        assert 'type="application/ld+json"' in city.text
        assert "/ville/montelimar" in client.get("/sitemap.xml").text

        filtered = client.get("/?city=Mont%C3%A9limar")
        assert filtered.status_code == 200
        assert '<meta name="robots" content="noindex,nofollow">' in filtered.text


def test_region_and_category_pages_are_seo_landing_pages():
    with TestClient(app) as client:
        region = client.get("/region/auvergne-rhone-alpes")
        assert region.status_code == 200
        assert "calendrier à venir" in region.text
        assert "Villes actuellement représentées" in region.text
        assert 'href="/ville/montelimar"' in region.text
        assert "Questions sur les ventes en Auvergne-Rhône-Alpes" in region.text
        assert '"@type": "FAQPage"' in region.text

        category = client.get("/categorie/art-et-mobilier")
        assert category.status_code == 200
        assert "Ventes aux enchères art et mobilier en France" in category.text
        assert "Régions où cette catégorie est représentée" in category.text
        assert "Guides utiles" in category.text
        assert '"@type": "FAQPage"' in category.text


def test_exact_city_filter_for_map_clusters():
    with TestClient(app) as client:
        response = client.get("/?city=Nantes")
        assert response.status_code == 200
        assert 'id="visibleResultCount">1</span> vente' in response.text


def test_api_returns_active_auctions_with_sources_and_minimal_fields():
    with TestClient(app) as client:
        response = client.get("/api/auctions")
        assert response.status_code == 200
        payload = response.json()
        assert payload["count"] == 12
        assert payload["items"][0]["sources"]
        assert "summary" not in payload["items"][0]
        assert "lots_count" not in payload["items"][0]
        detail_path = payload["items"][0]["url"].replace("http://testserver", "")
        detail = client.get(detail_path)
        assert detail.status_code == 200
        assert "Ajouter au calendrier" in detail.text
        assert "data-share-url" in detail.text
        assert "Sources vérifiées le" in detail.text
        auction_id = re.search(r"/encheres/(\d+)/", detail_path).group(1)
        calendar = client.get(f"/calendrier/encheres/{auction_id}.ics")
        assert calendar.status_code == 200
        assert calendar.headers["content-type"].startswith("text/calendar")
        assert "BEGIN:VEVENT" in calendar.text and "URL:http://testserver/encheres/" in calendar.text


def test_admin_requires_bearer_token_and_can_sync():
    with TestClient(app) as client:
        unauthorized = client.get("/api/admin/sources")
        assert unauthorized.status_code == 401
        assert unauthorized.headers["cache-control"] == "no-store"
        assert unauthorized.headers["x-robots-tag"] == "noindex, nofollow"
        administration = client.get("/administration")
        assert administration.headers["cache-control"] == "no-store"
        headers = {"Authorization": "Bearer test-admin-token-0123456789abcdef"}
        sources = client.get("/api/admin/sources", headers=headers)
        assert sources.status_code == 200
        source_payload = sources.json()
        assert source_payload["summary"]["total"] == 1
        assert source_payload["summary"]["active"] == 1
        assert source_payload["summary"]["alerts"] == 0
        assert source_payload["alerts"] == []
        assert any(item["key"] == "test-source" for item in source_payload["items"])
        assert source_payload["items"][0]["health_status"] in {"healthy", "empty"}
        assert "active_listings" in source_payload["items"][0]
        assert "validation_issues" in source_payload["items"][0]
        run = client.post("/api/admin/ingest?source=test-source", headers=headers)
        assert run.status_code == 200
        assert run.json()["results"][0]["status"] == "success"
        assert client.get("/api/admin/runs", headers=headers).json()["items"]
        system = client.get("/api/admin/system-health", headers=headers)
        assert system.status_code == 200
        assert system.json()["status"] in {"ok", "error", "unknown"}
        assert client.get("/api/admin/system-health").status_code == 401
        assert client.post("/api/admin/ingest?source=inconnue", headers=headers).status_code == 404
        assert "Santé des sources" in administration.text
        assert "Alertes automatiques" in administration.text
        assert "État général" in administration.text


def test_admin_api_rate_limits_repeated_invalid_tokens():
    import app.main as main_module
    main_module._admin_auth_failures.clear()
    with TestClient(app, client=("198.51.100.55", 50000)) as client:
        for _ in range(main_module.ADMIN_AUTH_MAX_FAILURES):
            assert client.get("/api/admin/runs", headers={"Authorization": "Bearer incorrect"}).status_code == 401
        blocked = client.get("/api/admin/runs", headers={"Authorization": "Bearer incorrect"})
        assert blocked.status_code == 429
        assert blocked.headers["retry-after"] == str(main_module.ADMIN_AUTH_WINDOW_SECONDS)
    main_module._admin_auth_failures.clear()


def test_administration_page_is_unavailable_with_default_token(monkeypatch):
    from dataclasses import replace
    import app.main as main_module
    monkeypatch.setattr(main_module, "settings", replace(main_module.settings, admin_token="change-me"))
    with TestClient(app) as client:
        assert client.get("/administration").status_code == 503
        assert client.get("/api/admin/runs").status_code == 503


def test_admin_alerts_after_two_consecutive_source_errors():
    from datetime import timedelta

    from app.database import SessionLocal
    from app.models import SourceRun
    from app.utils import utcnow

    now = utcnow()
    with SessionLocal() as db:
        failures = [
            SourceRun(
                source_key="test-source", source_name="Source de test interne",
                started_at=now + timedelta(seconds=index),
                finished_at=now + timedelta(seconds=index + 1),
                status="error", error_message="Erreur de test",
            )
            for index in (1, 3)
        ]
        db.add_all(failures)
        db.commit()
        failure_ids = [failure.id for failure in failures]

    try:
        with TestClient(app) as client:
            response = client.get("/api/admin/sources", headers={
                "Authorization": "Bearer test-admin-token-0123456789abcdef"
            })
            assert response.status_code == 200
            payload = response.json()
            assert payload["summary"]["alerts"] == 1
            assert payload["alerts"][0]["source_key"] == "test-source"
            assert payload["alerts"][0]["severity"] == "critical"
            assert payload["items"][0]["consecutive_errors"] == 2
    finally:
        with SessionLocal() as db:
            for failure_id in failure_ids:
                failure = db.get(SourceRun, failure_id)
                if failure:
                    db.delete(failure)
            db.commit()


def test_sale_submission_is_validated_and_visible_only_to_admin():
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer test-admin-token-0123456789abcdef"}
        invalid = client.post("/proposer-une-vente", data={})
        assert invalid.status_code == 400
        payload = {
            "organizer": "Maison Exemple", "contact_name": "Contact",
            "contact_email": "contact@example.fr", "title": "Vente de matériel",
                "start_at_text": "2099-09-15T14:00", "city": "Lyon",
            "category": "Matériel", "auction_type": "online",
            "source_url": "https://example.fr/vente/42", "accept_rules": "yes",
        }
        unsigned = client.post("/proposer-une-vente", data=payload)
        assert unsigned.status_code == 400
        assert "formulaire a expiré" in unsigned.text
        payload["form_token"] = form_token(client, "/proposer-une-vente")
        valid = client.post("/proposer-une-vente", data=payload)
        assert valid.status_code == 200
        assert "Proposition reçue" in valid.text
        payload["form_token"] = form_token(client, "/proposer-une-vente")
        duplicate = client.post("/proposer-une-vente", data=payload)
        assert duplicate.status_code == 200
        bot = client.post("/proposer-une-vente", data={"website": "spam.example"})
        assert bot.status_code == 200
        assert client.get("/api/admin/submissions").status_code == 401
        admin = client.get("/api/admin/submissions", headers=headers)
        assert admin.status_code == 200
        assert sum(item["source_url"] == "https://example.fr/vente/42" for item in admin.json()["items"]) == 1
        submission = next(item for item in admin.json()["items"] if item["source_url"] == "https://example.fr/vente/42")
        assert submission["status"] == "pending"
        assert client.post(f"/api/admin/submissions/{submission['id']}/status?status=approved").status_code == 401
        assert client.post(f"/api/admin/submissions/{submission['id']}/status?status=invalid", headers=headers).status_code == 400
        approved = client.post(f"/api/admin/submissions/{submission['id']}/status?status=approved", headers=headers)
        assert approved.status_code == 200
        assert approved.json()["status"] == "approved"
        assert approved.json()["published_url"]
        published_path = approved.json()["published_url"].replace("http://testserver", "")
        public_page = client.get(published_path)
        assert public_page.status_code == 200
        assert "Proposition validée par Enchères Radar" in public_page.text
        assert client.post(f"/api/admin/submissions/{submission['id']}/status?status=rejected", headers=headers).status_code == 409


def test_public_submission_rate_limit():
    with TestClient(app) as client:
        for index in range(5):
            response = client.post("/proposer-une-vente", data={
                "organizer": "Maison Limite", "contact_name": "Contact",
                "contact_email": "rate-limit@example.fr", "title": f"Vente {index}",
                "start_at_text": "2026-10-15T14:00", "city": "Paris",
                "category": "Art", "auction_type": "physical",
                "source_url": f"https://example.fr/limite/{index}", "accept_rules": "yes",
                "form_token": form_token(client, "/proposer-une-vente"),
            })
            assert response.status_code == 200
        limited = client.post("/proposer-une-vente", data={
            "organizer": "Maison Limite", "contact_name": "Contact",
            "contact_email": "rate-limit@example.fr", "title": "Vente 6",
            "start_at_text": "2026-10-16T14:00", "city": "Paris",
            "category": "Art", "auction_type": "physical",
            "source_url": "https://example.fr/limite/6", "accept_rules": "yes",
            "form_token": form_token(client, "/proposer-une-vente"),
        })
        assert limited.status_code == 429
        assert "Trop d’envois récents" in limited.text


def test_production_sources_have_no_demo_and_only_reviewed_sources():
    import json
    from pathlib import Path
    sources = json.loads((Path(__file__).parents[1] / "config" / "sources.json").read_text())
    assert all(source["key"] != "demo" for source in sources)
    enabled = [source for source in sources if source.get("enabled")]
    assert [source["key"] for source in enabled] == [
        "agrasc-official-sales",
        "agrasc-official-real-estate",
        "bodacc-official-auctions",
        "dufreche-public-calendar",
        "ivoire-france-public-calendar",
        "etude-taquet-public-calendar",
        "credit-municipal-nantes-public-calendar",
        "suduca-public-calendar",
        "arqana-trot-public-calendar",
        "arqana-public-calendar",
        "encheres-113-public-calendar",
        "stock-encheres-public-calendar",
        "only-encheres-public-calendar",
        "ave-public-calendar",
        "credit-municipal-paris-public-calendar",
        "briscadieu-public-calendar",
            "lyon-encheres-public-calendar",
            "farran-montpellier-public-calendar",
            "nice-encheres-public-calendar",
            "roanne-encheres-public-calendar",
            "credit-municipal-lille-public-calendar",
            "credit-municipal-marseille-public-calendar",
        "gauducheau-rennes-public-calendar",
        "credit-municipal-strasbourg-public-calendar",
        "aisne-soissons-public-calendar",
        "metz-public-calendar",
        "caen-public-calendar",
        "graves-public-calendar",
        "rudi-corse-public-calendar",
        "rouillac-public-calendar",
        "vpauto-public-calendar",
        "occitanes-public-calendar",
        "idfacto-professional-calendar",
        "arras-judicial-calendar",
    ]
    assert all(source["rights_basis"] in {"open_data", "public_metadata"} for source in enabled)
    assert all(source.get("respect_robots") is True for source in enabled if source["key"] != "bodacc-official-auctions")
    assert all(source.get("commercial_use_status") in {"allowed", "unknown", "prohibited"} for source in enabled)
    assert all(source.get("commercial_use_status") != "prohibited" for source in enabled)


def test_correction_request_is_private_and_validated():
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer test-admin-token-0123456789abcdef"}
        invalid = client.post("/signaler-une-vente", data={})
        assert invalid.status_code == 400
        valid = client.post("/signaler-une-vente", data={
            "request_type": "removal", "auction_url": "https://example.fr/vente/42",
            "contact_email": "contact@example.fr",
            "details": "Cette vente est annulée et doit être retirée.",
            "accept_rules": "yes", "form_token": form_token(client, "/signaler-une-vente"),
        })
        assert valid.status_code == 200
        assert "Demande reçue" in valid.text
        assert client.get("/api/admin/corrections").status_code == 401
        admin = client.get("/api/admin/corrections", headers=headers)
        assert admin.status_code == 200
        correction = next(item for item in admin.json()["items"] if item["type"] == "removal")
        assert correction["status"] == "pending"
        assert client.post(f"/api/admin/corrections/{correction['id']}/status?status=processed").status_code == 401
        processed = client.post(f"/api/admin/corrections/{correction['id']}/status?status=processed", headers=headers)
        assert processed.status_code == 200
        assert processed.json()["status"] == "processed"
        assert client.post(f"/api/admin/corrections/{correction['id']}/status?status=dismissed", headers=headers).status_code == 409


def test_rss_sitemap_and_robots_are_not_shadowed_by_legal_routes():
    with TestClient(app) as client:
        assert client.get("/rss.xml").headers["content-type"].startswith("application/rss+xml")
        assert client.get("/sitemap.xml").headers["content-type"].startswith("application/xml")
        assert "Sitemap:" in client.get("/robots.txt").text

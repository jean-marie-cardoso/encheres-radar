"""Compare un export Pages Search Console au site public et à son sitemap."""

import argparse
import csv
import json
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup


def read_pages(path, base):
    rows = {}
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream)
        header = next(reader, [])
        if len(header) < 2 or header[1] not in {"Clics", "Clicks"}:
            raise ValueError("Utilisez l’export Pages de Search Console.")
        for url, clicks, *_ in reader:
            if urlsplit(url).netloc != urlsplit(base).netloc or not int(clicks):
                continue
            rows[url] = int(clicks)
    return rows


def inspect(client, url):
    try:
        response = client.get(url)
    except httpx.RequestError as exc:
        return {"url": url, "error": type(exc).__name__}, set()
    result = {"url": url, "status": response.status_code}
    if response.is_redirect:
        result["location"] = response.headers.get("location")
    if not response.is_success or "text/html" not in response.headers.get("content-type", ""):
        return result, set()
    soup = BeautifulSoup(response.content, "html.parser")
    canonical = soup.select_one('link[rel="canonical"]')
    robots = soup.select_one('meta[name="robots"]')
    result["canonical"] = canonical.get("href") if canonical else None
    result["noindex"] = "noindex" in (
        response.headers.get("x-robots-tag", "") + "," + (robots.get("content", "") if robots else "")
    ).lower()
    return result, {urljoin(url, link["href"]).split("#", 1)[0] for link in soup.select("a[href]")}


def run(pages_csv, base):
    clicks = read_pages(pages_csv, base)
    with httpx.Client(headers={"User-Agent": "EncheresRadar-Verification/1.0"}, timeout=15) as client:
        sitemap = ET.fromstring(client.get(base + "/sitemap.xml").raise_for_status().content)
        urls = {node.text for node in sitemap.findall(".//{*}url/{*}loc") if node.text}
        if not urls:
            raise ValueError("Le sitemap ne contient aucune URL exploitable.")
        hubs = {url for url in urls if not urlsplit(url).path.startswith("/encheres/")
                and not (urlsplit(url).path.startswith("/brocantes/")
                         and urlsplit(url).path.split("/")[2].isdigit())}
        scanned = sorted(hubs | clicks.keys())
        with ThreadPoolExecutor(max_workers=4) as pool:
            inspected = list(pool.map(lambda url: inspect(client, url), scanned))

    linked_from = defaultdict(list)
    for page, links in inspected:
        for link in links & clicks.keys():
            linked_from[link].append(page["url"])

    findings = []
    for page, _ in inspected:
        url = page["url"]
        status = page.get("status")
        local = urlsplit(url).path.startswith(("/ville/", "/region/", "/brocantes/departement/", "/brocantes/region/"))
        issue = None
        if status is None or status >= 500 or status == 429:
            issue = "controle_incomplet"
        elif url in urls and (status != 200 or page.get("noindex") or page.get("canonical") != url):
            issue = "sitemap_a_corriger"
        elif status in {404, 410} and linked_from[url]:
            issue = "lien_interne_casse"
        elif local and (status in {404, 410} or page.get("noindex") or url not in urls):
            issue = "calendrier_local_a_verifier"
        elif status in {404, 410}:
            issue = "ancienne_url_avec_clics"
        if issue:
            findings.append({**page, "motif": issue, "clics_export": clicks.get(url, 0),
                             "sitemap": url in urls, "liee_depuis": linked_from[url]})
    return {
        "pages_controlees": len(scanned),
        "pages_avec_clics": len(clicks),
        "pages_hors_fiches_du_sitemap": len(hubs),
        "constats_par_motif": dict(Counter(item["motif"] for item in findings)),
        "constats": findings,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pages_csv", type=Path)
    parser.add_argument("--site", default="https://encheresradar.fr")
    args = parser.parse_args()
    report = run(args.pages_csv, args.site.rstrip("/"))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    failures = {"controle_incomplet", "sitemap_a_corriger", "lien_interne_casse"}
    raise SystemExit(int(bool(failures & report["constats_par_motif"].keys())))

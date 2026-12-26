"""Two small public calendars. No catalogue, lot or image is downloaded."""
import re

from bs4 import BeautifulSoup

from app.auction_times import has_explicit_time
from app.ingestion.http_client import RespectfulHttpClient
from app.ingestion.types import AuctionPayload
from app.geography import search_places
from app.utils import absolute_url, parse_datetime, slugify, utcnow


def idfacto_professional_calendar(source):
    with RespectfulHttpClient(source) as client:
        response = client.get(source["url"])
    soup = BeautifulSoup(response.text, "html.parser")
    cards = soup.select("div.comp-md76ypbm.wixui-repeater__item")
    if not cards:
        raise ValueError("Calendrier professionnel ID FACTO introuvable : structure à vérifier.")
    result = []
    for card in cards[:20]:
        date = card.select_one('[id^="comp-md76ypc7__"]')
        heading = card.select_one('[id^="comp-md76ypcb1__"]')
        # The first image can link to an unrelated old lot: use the labelled
        # catalogue link only to identify the general category, never fetch it.
        catalog = next((a for a in card.select("a[href]") if a.get_text(strip=True) == "CATALOGUE"), None)
        if not date or not heading or not catalog or not card.get("id"):
            continue
        title = heading.get_text(" ", strip=True)
        clue = slugify(title + " " + catalog["href"])
        if re.search(r"informatique|ordinateurs|telephonie", clue):
            category = "Informatique"
        elif re.search(r"materiels?|machines?|outillage|equipement|btp|garage|atelier", clue):
            category = "Matériel professionnel"
        else:
            continue
        raw_date = date.get_text(" ", strip=True)
        if not re.search(r"\b20\d{2}\b", raw_date):
            continue
        start = parse_datetime(raw_date)
        if start is None or start < utcnow():
            continue
        # Only a location actually printed in this card is used.
        city, postal = "", ""
        # Heading and location may share a text node; require a separate
        # location paragraph to avoid treating a sale title as a town.
        for paragraph in heading.select("p"):
            match = re.fullmatch(r"([A-ZÀ-Ÿ][A-ZÀ-Ÿ '\-]+)\s*\((\d{2,3})\)", paragraph.get_text(" ", strip=True))
            if match:
                city = match[1].strip().title()
                candidates = [place for place in search_places(city) if slugify(place["name"]) == slugify(city)
                              and place["code"].startswith(match[2])]
                if len(candidates) == 1 and candidates[0]["postal"]:
                    postal = candidates[0]["postal"][0]
                break
        else:
            city = ""
        external_id = card["id"]
        result.append(AuctionPayload(source_key=source["key"], source_name=source["name"],
            title="Vente de matériel professionnel", category=category, city=city, postal_code=postal,
            house_name="ID FACTO Enchères", start_at=start, start_time_known=has_explicit_time(raw_date),
            end_is_estimated=True, auction_type="physical", external_id=external_id, dedup_hint=external_id,
            source_url=absolute_url(str(response.url), "#" + external_id)))
    return result


def arras_judicial_calendar(source):
    with RespectfulHttpClient(source) as client:
        response = client.get(source["url"])
    soup = BeautifulSoup(response.text, "html.parser")
    if not soup.select(".et_pb_row h3"):
        raise ValueError("Calendrier judiciaire d’Arras introuvable : structure à vérifier.")
    result = []
    dated_entries = 0
    for heading in soup.select(".et_pb_row h3"):
        month_year = re.fullmatch(r"([A-Za-zÀ-ÿ]+)\s+(20\d{2})", heading.get_text(" ", strip=True))
        if not month_year:
            continue
        row = heading.find_parent("div", class_="et_pb_row")
        for paragraph in row.select("p"):
            value = paragraph.get_text(" ", strip=True)
            match = re.search(r"\ble\s+(?:\w+\s+)?(\d{1,2})\s+([A-Za-zÀ-ÿ]+)\s+à\s+(\d{1,2}[hH](?:\s*\d{2})?)", value)
            if not match or slugify(match[2]) != slugify(month_year[1]):
                continue
            raw_date = f"{match[1]} {match[2]} {month_year[2]} {match[3]}"
            start = parse_datetime(raw_date)
            if start is None:
                raise ValueError("Date judiciaire d’Arras illisible : structure à vérifier.")
            dated_entries += 1
            if start < utcnow():
                continue
            # Link to the actual official notice, without downloading the PDF.
            block = paragraph.find_parent("div", class_="et_pb_text_inner")
            link = block.select_one('a[href$=".pdf"]') if block else None
            if not link:
                raise ValueError("Avis judiciaire d’Arras introuvable : structure à vérifier.")
            url = absolute_url(str(response.url), link["href"])
            property_match = re.search(r"Commune de\s+([A-ZÀ-Ÿ '\-]+)", value)
            property_city = property_match[1].strip().title() if property_match else ""
            result.append(AuctionPayload(source_key=source["key"], source_name=source["name"],
                title="Vente judiciaire immobilière", category="Immobilier", city="Arras",
                display_title=f"Vente immobilière à Arras — bien à {property_city}" if property_city else "",
                house_name="Ventes judiciaires d’Arras", start_at=start, start_time_known=True,
                date_role="start", end_is_estimated=True, auction_type="physical",
                external_id=url, dedup_hint=url, source_url=url))
    if not dated_entries:
        # À vide, le barreau laisse uniquement l'introduction avant la FAQ.
        rows = soup.select(".et_pb_row")
        if (len(rows) == 5
                and rows[0].get_text(" ", strip=True) == "Les Adjudications / Ventes aux enchères"
                and rows[1].get_text(" ", strip=True) == (
                    "Les ventes à Arras Vous trouverez ci-dessous la liste des biens faisant "
                    "actuellement l’objet de ventes sur adjudications."
                )
                and rows[2].get_text(" ", strip=True).replace("\xa0", " ").startswith("Qu’est-ce que c’est ?")
                and rows[3].get_text(" ", strip=True).startswith("Faut-il un avocat pour cette procédure ?")
                and rows[4].get_text(" ", strip=True).startswith("POUR PLUS D’INFORMATIONS, CONSULTEZ VOTRE AVOCAT.")
                and len(soup.select(".et_pb_row h3")) == 1
                and not soup.select_one('a[href*=".pdf" i]')
                and not re.search(r"\b20\d{2}\b", " ".join(row.get_text(" ", strip=True) for row in rows))):
            return []
        raise ValueError("Dates du calendrier judiciaire d’Arras introuvables : structure à vérifier.")
    return result

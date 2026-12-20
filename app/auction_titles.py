"""Titres factuels issus de thèmes explicites, sans conserver le titre source."""
import re

from app.utils import normalize_text


SUBJECTS = {
    "art et mobilier": [
        (r"\btableaux?\b|\bpeintures?\b", "Tableaux"),
        (r"\bmobilier ancien\b|\bmeubles anciens\b", "Mobilier ancien"),
        (r"\bmobilier design\b|\bdesign\b", "Design"),
        (r"\bsculptures?\b|\bbronzes?\b", "Sculptures"),
        (r"\bargenterie\b", "Argenterie"),
        (r"\bceramiques?\b|\bporcelaines?\b|\bfaiences?\b", "Céramiques"),
        (r"\btapis\b", "Tapis"),
        (r"\binstruments de musique\b", "Instruments de musique"),
    ],
    "bijoux et montres": [
        (r"\bbijoux\b|\bjoaillerie\b", "Bijoux"),
        (r"\bmontres?\b|\bhorlogerie\b", "Horlogerie"),
        (r"\bdiamants?\b", "Diamants"),
        (r"\bmaroquinerie\b|\bsacs\b", "Maroquinerie"),
    ],
    "collections": [
        (r"\blivres?\b|\bbibliotheque\b", "Livres"),
        (r"\bbandes dessinees\b|\bbd\b", "Bandes dessinées"),
        (r"\bmonnaies?\b|\bnumismatique\b", "Monnaies"),
        (r"\btimbres?\b|\bphilatelie\b", "Timbres"),
        (r"\bjouets?\b", "Jouets"),
        (r"\bphotographies?\b|\bappareils photos?\b", "Photographie"),
        (r"\baffiches?\b", "Affiches"),
        (r"\bvinyles?\b|\bdisques?\b", "Vinyles"),
    ],
    "vehicules": [
        (r"\butilitaires?\b", "Véhicules utilitaires"),
        (r"\bmotos?\b|\bmotocycles?\b|\bscooters?\b", "Motos"),
        (r"\bvoitures? de collection\b|\bvehicules? de collection\b", "Véhicules de collection"),
        (r"\bpoids lourds\b|\bcamions?\b", "Poids lourds"),
        (r"\bcamping cars?\b", "Camping-cars"),
        (r"\bcaravanes?\b", "Caravanes"),
    ],
    "materiel professionnel": [
        (r"\brestauration\b|\brestaurant\b|\bchr\b", "Matériel de restauration"),
        (r"\btravaux publics\b|\bbtp\b", "Matériel de chantier"),
        (r"\bagricoles?\b|\btracteurs?\b", "Matériel agricole"),
        (r"\binformatique\b|\bordinateurs?\b", "Matériel informatique"),
        (r"\bmachines? outils?\b|\businage\b", "Machines-outils"),
    ],
    "vins et spiritueux": [
        (r"\bchampagnes?\b", "Champagnes"),
        (r"\bwhisk(?:y|ies)\b", "Whiskies"),
        (r"\bcognacs?\b", "Cognacs"),
        (r"\brhums?\b", "Rhums"),
    ],
    "immobilier": [
        (r"\bappartements?\b", "Appartements"),
        (r"\bmaisons?\b|\bvillas?\b", "Maisons"),
        (r"\bterrains?\b", "Terrains"),
        (r"\blocaux commerciaux\b|\blocal commercial\b", "Locaux commerciaux"),
        (r"\bparkings?\b", "Parkings"),
        (r"\bgarages?\b", "Garages"),
    ],
}


def descriptive_auction_title(raw_title, category, city, fallback):
    key = normalize_text(category)
    key = {"art": "art et mobilier", "collection": "collections", "industrie": "materiel professionnel", "liquidations": "materiel professionnel", "vins": "vins et spiritueux"}.get(key, key)
    text = normalize_text(raw_title)
    # Un intitulé négatif ne permet pas d'affirmer la présence d'un thème.
    if re.search(r"\b(?:sans|hors|sauf|exclu\w*)\b", text):
        return fallback
    subjects = [label for pattern, label in SUBJECTS.get(key, []) if re.search(pattern, text)][:3]
    if not subjects:
        return fallback
    reference = re.search(r"n°\s*[^\s—]+", fallback)
    title = "Vente — " + ", ".join(subjects)
    if reference:
        title += " " + reference.group()
    if city:
        title += " — " + city.strip()
    return title

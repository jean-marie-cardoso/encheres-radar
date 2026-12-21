from __future__ import annotations


REGION_DESCRIPTIONS = {
    "Auvergne-Rhône-Alpes": "Le territoire réunit de grandes places de vente comme Lyon, Grenoble, Clermont-Ferrand ou Annecy, mais aussi des maisons actives dans des villes moyennes.",
    "Bourgogne-Franche-Comté": "Les ventes de Dijon, Besançon, Chalon-sur-Saône et des villes voisines couvrent notamment l'art, le mobilier, les collections et le matériel professionnel.",
    "Bretagne": "Les ventes bretonnes se répartissent entre Rennes, Brest, Lorient, Vannes et plusieurs places locales, en salle comme en ligne.",
    "Centre-Val de Loire": "Orléans, Tours, Bourges, Chartres et les villes voisines accueillent des ventes volontaires, judiciaires et spécialisées.",
    "Corse": "Les annonces corses sont moins nombreuses et souvent concentrées autour d'Ajaccio et Bastia ; seules les ventes disposant d'une source exploitable sont affichées.",
    "Grand Est": "Strasbourg, Reims, Nancy, Metz, Troyes et les villes voisines proposent un calendrier varié de ventes en salle et hybrides.",
    "Hauts-de-France": "Lille, Amiens, Arras, Soissons et d'autres villes de la région accueillent des ventes généralistes ou spécialisées.",
    "Île-de-France": "Paris et sa couronne concentrent de nombreuses maisons de ventes et des calendriers couvrant l'art, les bijoux, les véhicules et les ventes publiques.",
    "Normandie": "Rouen, Caen, Le Havre, Deauville et les autres places normandes proposent des ventes d'art, de collections, de chevaux et de biens divers.",
    "Nouvelle-Aquitaine": "Bordeaux, Limoges, Poitiers, Pau, La Rochelle et les villes intermédiaires composent un calendrier régional diversifié.",
    "Occitanie": "Toulouse, Montpellier, Nîmes, Perpignan, Carcassonne et les autres villes d'Occitanie accueillent des ventes généralistes et thématiques.",
    "Pays de la Loire": "Nantes, Angers, Le Mans, Laval et les villes voisines rassemblent des ventes d'art, de bijoux, de collections et de matériel.",
    "Provence-Alpes-Côte d’Azur": "Marseille, Nice, Toulon, Avignon, Cannes et les villes voisines proposent des ventes d'art, de bijoux, de mobilier et d'immobilier.",
}


CATEGORY_DESCRIPTIONS = {
    "Art et mobilier": "Cette rubrique rassemble les ventes annoncées d'objets d'art, tableaux, mobilier et arts décoratifs, sans reprendre les catalogues ni les photographies des organisateurs.",
    "Bijoux et montres": "Cette sélection regroupe les ventes annoncées de bijoux, montres et objets précieux. Les détails, estimations et conditions restent consultables sur le site d'origine.",
    "Chevaux": "Cette page réunit les calendriers de ventes de chevaux accessibles au public, avec la date, le lieu et le lien vers l'organisateur.",
    "Collections": "Cette rubrique aide à repérer les ventes de timbres, monnaies, livres, jouets, affiches et autres objets de collection.",
    "Immobilier": "Cette page référence des ventes immobilières annoncées par leurs sources, sans reproduire les dossiers, diagnostics ou documents de vente.",
    "Matériel professionnel": "Cette sélection couvre le matériel d'entreprise, l'outillage, les machines, les stocks et les équipements issus de ventes professionnelles.",
    "Militaria": "Cette rubrique recense les ventes annoncées de militaria et souvenirs historiques. Les restrictions et conditions sont à vérifier auprès de l'organisateur.",
    "Véhicules": "Cette page regroupe les ventes annoncées de voitures, utilitaires, deux-roues et autres véhicules, avec renvoi vers les informations officielles.",
    "Ventes judiciaires": "Cette rubrique recense des ventes judiciaires identifiées dans les sources publiques ou chez les organisateurs concernés.",
    "Ventes publiques": "Cette rubrique rassemble les ventes domaniales, administratives ou publiques annoncées par des sources identifiées.",
    "Vins et spiritueux": "Cette sélection réunit les ventes annoncées de vins et spiritueux, sans copier les listes de bouteilles ou les catalogues.",
}


def region_description(region: str) -> str:
    return REGION_DESCRIPTIONS.get(
        region,
        f"Cette page rassemble les ventes aux enchères actuellement annoncées en {region}, uniquement lorsqu'une source officielle exploitable est disponible.",
    )


def category_description(category: str) -> str:
    return CATEGORY_DESCRIPTIONS.get(
        category,
        f"Cette page rassemble les ventes classées dans la catégorie {category}, avec les informations factuelles utiles et un lien vers chaque annonce officielle.",
    )


# Pilote Search Console : ces calendriers restent utiles entre deux ventes.
PERMANENT_AUCTION_CITIES = {
    "belfort": ("Belfort", "Bourgogne-Franche-Comté"),
    "nice": ("Nice", "Provence-Alpes-Côte d’Azur"),
    "paris": ("Paris", "Île-de-France"),
    "lorient": ("Lorient", "Bretagne"),
    "lyon": ("Lyon", "Auvergne-Rhône-Alpes"),
    "montpellier": ("Montpellier", "Occitanie"),
    "tours": ("Tours", "Centre-Val de Loire"),
}

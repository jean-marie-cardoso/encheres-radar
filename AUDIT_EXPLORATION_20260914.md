# Exploration des ventes — 14 septembre 2026

## Périmètre publié

Choix utilisateur : 1, 2, 3, 5 et 6. Aucun changement aux alertes email, à la publicité, à Cloudflare ou à Soft Études.

- Favoris globaux sur `/favoris`, indépendants des filtres et de la pagination. Lecture des fiches par POST `/api/favorites`, lots de 100 identifiants maximum, réponse privée non mise en cache. Les identifiants ne sont pas conservés côté serveur. Les favoris indisponibles peuvent être retirés explicitement ; une erreur réseau ne supprime rien. Politiques cookies et confidentialité adaptées à cette lecture.
- Horaires : distinction entre heure connue, date seule, clôture et fin estimée. Quatre colonnes ajoutées sans suppression de données, migration SQLite sérialisée et répétable. Les lignes anciennes restent prudentes jusqu’à leur prochaine collecte. Horaires inconnus signalés « heure à confirmer », durée supposée non affichée comme une fin officielle. JSON-LD, API et export calendrier suivent cette précision. Une date sans heure reste valable jusqu’à la fin de journée à Paris ; une clôture explicite expire à son échéance. Les autres durées estimées restent seulement des règles internes de péremption.
- Bandeau compact pour les recherches, catégories, régions et villes ; grand bandeau conservé sur l’accueil sans filtre.
- Tri global avant pagination : prochaines ventes, ajouts récents, proximité. Proximité disponible après résolution de la ville, distance indicative entre centres-villes. Choix conservé dans les liens et changements de filtres ; position de défilement conservée.

## Sources supplémentaires

Collecte automatique existante : passage au démarrage puis intervalle de 60 minutes. Aucun nouvel ordonnanceur créé. Contrôle du 14 septembre 2026 : les deux connecteurs ont terminé sans erreur ni rejet.

| Source | Données ajoutées | Lien officiel |
|---|---|---|
| ID FACTO | Une vente de matériel professionnel, Roquefort (40120), 17 septembre 2026 à 14 h | https://www.idfacto-encheres.fr/ |
| Barreau d’Arras | Deux ventes immobilières à Arras : 17 septembre et 15 octobre 2026 à 14 h, biens à Gouy-en-Ternois et Avion | https://avocatsarras.com/adjudications/ |

Métadonnées minimales uniquement. Aucun téléchargement ni stockage de catalogue, lot, photo ou PDF. ID FACTO : lien vers l’ancre réellement présente sur le calendrier ; les liens d’images pouvant pointer sur un ancien lot sont ignorés. Arras : lien vers l’avis PDF officiel sans lecture du PDF ; la commune du bien est distinguée du lieu d’adjudication.

Sources déclarées `public_metadata`, usage commercial non confirmé : cela ne constitue ni un partenariat ni une autorisation générale de reproduction. Respect de robots.txt activé, délai de 10 secondes configuré pour Arras. Pas de nouvelle vente informatique vérifiée. OEP n’a pas été activé après un accès HTTP 403 ; info-encheres.com, encheresimmobilieres.fr et Le Mans ont été écartés pour clauses de réutilisation à clarifier. Aucun contournement ni demande de partenariat envoyée.

## Vérifications

- 92 tests locaux, 90 dans l’image Docker de production : tous passent. L’écart de deux tests locaux supplémentaires existait avant ce travail. Vérification syntaxique JavaScript réussie.
- Favoris de deux dates/pages différentes chargés ensemble en production (IDs de test public 47 et 2059). Réponse `private, no-store`. Favoris utilisateur non touchés : navigateur de contrôle isolé.
- Échec réseau puis réessai testés en local : sélection conservée, état d’erreur et bouton de réessai corrects. Ventes indisponibles non effacées automatiquement.
- Mobile 375 × 812 et ordinateur 1365 × 900 : rendu inspecté, pas de débordement horizontal. Le champ ville reste utilisable à 375 px. Aucun message console d’erreur pendant les contrôles.
- Sur le site public, changement de tri : position verticale 400 px avant et 400 px après. Libellé adapté au tri choisi.
- Pages accueil, favoris, Bretagne, informatique, Lyon, observatoire, guides, cookies, confidentialité et sources : HTTP 200. Nouvelles fiches et export ICS contrôlés. Date seule sans minuit inventé, clôture exportée comme fin dans le JSON-LD.
- Collecte terminée à 17:26 UTC : 166 ventes actives, trois nouvelles ventes des deux sources. Le cycle habituel a purgé 32 fiches terminées, dont des anciennes annonces relues par les calendriers. Aucun archivage des ventes terminé ajouté.
- Santé publique Enchères Radar : `ok`. Santé Soft Études : `ok`, service `softetudes-api`. Seuls les services Enchères Radar ont été redéployés.

## Sauvegardes et déploiement

VPS : `/home/debian/apps/encheres-radar`.

- `backups/auctions-2026-09-14_17-18-27.db.gz` : compression, checksum, restauration de contrôle et intégrité SQLite validés ; 163 ventes et 190 références avant publication.
- `backups/code-before-20260914-exploration.tgz` : anciens fichiers applicatifs ciblés et configuration des sources.
- `backups/README-before-20260914-exploration.md` : documentation précédente.

Aucune ancienne sauvegarde supprimée. Synchronisation ciblée sans `--delete`, construction et tests de l’image avant redémarrage. La dernière retouche concerne uniquement le libellé du tri, ses tests et le README ; seul le service web a été redémarré pour cette retouche. Le collecteur conserve le code d’ingestion testé et publié lors du premier redéploiement. Aucune modification du schéma ni des secrets d’un autre site.

Ces mesures constatent le fonctionnement au moment du contrôle ; aucun gain SEO, taux de clic ou performance mesuré n’est revendiqué.

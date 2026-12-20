# Enchères Radar

## Module Brocantes

### Lisibilité dans Google du 28 octobre 2026

- Les titres des fiches précisent la date annoncée (ou la clôture), sans modifier les URL. La ville n'est pas ajoutée une seconde fois lorsqu'elle figure déjà dans le titre d'une brocante.
- Les pages locales affichent trois prochaines fiches avec leurs dates et liens directs, indépendamment de la pagination. Les périodes brocantes sans jours précis sont exclues de cette sélection.
- Les flux RSS restent utilisables et portent `X-Robots-Tag: noindex`. Les pages filtrées gardent leur exclusion volontaire ; les événements expirés ne sont pas redirigés artificiellement vers l'accueil.

### Recherche et pages locales du 18 octobre 2026

- Les périodes courtes affichent leurs deux dates et « En cours » quand la période a commencé. Les périodes de validité longues restent signalées comme un calendrier incomplet.
- Les pages `/brocantes/region/[nom]` et `/brocantes/departement/[nom]` ont une URL stable, une synthèse, une FAQ et des liens internes. Seuls les territoires avec au moins trois événements à dates précises sont liés depuis l’annuaire et ajoutés au sitemap. Les filtres et les territoires moins couverts ne sont pas indexables.
- La recherche commence par le type de sortie, la ville et la période. Les autres champs restent accessibles dans « Plus de filtres ». La position de défilement et l’ouverture de ce panneau sont conservées après changement de filtre.
- Les titres des enchères peuvent préciser jusqu’à trois thèmes explicitement présents dans les métadonnées reçues. Les intitulés source complets ne sont pas conservés et la clé historique de dédoublonnage reste inchangée. Les anciennes URL de fiches redirigent vers le titre actualisé.

### Fiabilité du 7 octobre 2026

- Les « réderies » et « foires à tout » sont reconnues, sans accepter les expositions ou fêtes foraines sans brocante.
- Après fermeture, une récurrence explicite avance vers sa prochaine date réelle, dans la période publiée et à l'heure de Paris. Une heure inconnue reste inconnue.
- La collecte prépare aussi les occurrences nécessaires jusqu'au prochain passage prévu (intervalle brocantes + intervalle du worker + 15 minutes), pour conserver une prochaine date après la purge des événements terminés.
- Chaque catégorie du flux doit fournir toutes les fiches annoncées, avec un UUID unique par fiche. Une réponse malformée, une pagination tronquée ou répétée annule la collecte avant toute modification.
- Un flux vide alors que des événements restent à venir, ou la disparition d'au moins 50 % des identifiants encore à venir (à partir de 20 identifiants), bloque le remplacement et laisse une erreur dans l'historique. Les dates déjà terminées sont exclues de ce contrôle ; les changements de dates d'un même UUID ne sont pas des disparitions.
- En cas d'alerte, contrôler le flux et les éventuels changements d'identifiants du fournisseur avant de relancer. Ne pas vider la base ni contourner le contrôle pour effacer l'alerte.

### Améliorations du 2 octobre 2026

- Classement DATAtourisme confirmé par le titre ou la description : une catégorie fournisseur seule ne suffit plus pour publier une exposition ou une fête sans brocante.
- Prochaine occurrence calculée pour les récurrences hebdomadaires structurées et les phrases françaises explicites reconnues (par exemple « derniers dimanches du mois »). Une période longue sans jours précis reste signalée comme incertaine, en fin de liste et hors des filtres de dates. Aucune ouverture quotidienne n'est déduite d'une période annuelle.
- Doublons stricts regroupés après normalisation du titre ; lieu, producteur, début, fin et précision horaire doivent correspondre. Toutes les références sources sont conservées. Les divergences de lieu ou date empêchent la fusion automatique.
- Raccourcis Aujourd'hui / Ce week-end dans les deux recherches, position de défilement conservée. Autour de moi utilise l'autorisation du navigateur et une recherche locale de commune : coordonnées traitées en mémoire, jamais stockées dans la base, sans géocodeur tiers.
- Fiches brocantes : informations pratiques, itinéraire, partage et calendrier ICS. Pas d'export calendrier des périodes incertaines. L'itinéraire est annoncé « vers la ville » en l'absence d'adresse.
- Accueil commun avec deux entrées : ventes aux enchères et brocantes. Les annonces d'enchères aux titres répétés affichent leur identifiant source pour distinguer les séances.

Le module public `/brocantes` utilise des tables séparées des ventes aux enchères. Il lit uniquement les événements `BricABrac` et `GarageSale` de DATAtourisme, conserve les métadonnées minimales et supprime définitivement les événements terminés.

Configuration serveur :

```env
DATATOURISME_API_KEY=cle-secrete
BROCANTE_INGEST_INTERVAL_MINUTES=360
```

La clé reste dans `.env` et est envoyée à DATAtourisme par l’en-tête `X-API-Key`. Sans clé, la page reste disponible mais vide, sans erreur répétée du collecteur.

Moteur de recherche indépendant qui référence des ventes aux enchères en ligne, en salle et hybrides, puis redirige vers les organisateurs et plateformes d’origine. Le projet vise un hébergement économique sur un seul VPS Debian, avec Docker, SQLite et Cloudflare en frontal.

## Fonctionnalités livrées

- recherche par mot-clé, format, catégorie, région, échéance et état ;
- affichage en liste ou sur une carte indicative ;
- favoris enregistrés localement dans le navigateur ;
- pages de détail indexables avec données structurées `Event` ;
- dédoublonnage transversal : une même vente peut conserver plusieurs liens sources ;
- collecte planifiée dans un conteneur séparé ;
- connecteurs génériques JSON API, CSV, RSS/Atom, JSON-LD, sitemap JSON-LD et HTML configuré ;
- contrôle d’une base d’utilisation déclarée avant activation d’une source ;
- secrets partenaires injectables par variables d’environnement, en-têtes HTTP configurables ;
- respect de `robots.txt`, temporisation et User-Agent identifiable ;
- suppression automatique des ventes terminées et journal des collectes ;
- interface d’administration pour contrôler les sources et lancer une synchronisation ;
- observatoire par catégorie, région et mode de vente ;
- alertes par flux RSS filtrable, sitemap, robots.txt, `ads.txt` et API publique ;
- quatre emplacements publicitaires et branchement prévu pour une CMP ;
- centre de cinq guides pratiques, transparence des sources, mentions légales, confidentialité et cookies ;
- calculateur local du coût total et de l’enchère maximale, sans compte ni transmission de données ;
- interface responsive sans dépendance front externe.
- proposition gratuite d’une vente par une maison de ventes, avec validation avant publication ;
- validation ou refus des propositions et suivi des corrections depuis l’administration privée ;
- protection des formulaires par jeton signé, piège anti-robot, blocage des doublons et limite horaire ;
- aucune conservation de photographie, catalogue, PDF, lot ou description complète.

## Évolution du 6 septembre 2026

- Recherche autour d'une commune : rayons de 25, 50 ou 100 km, à vol d'oiseau entre centres indicatifs. Référentiel local `app/communes.json`, issu de [l'API officielle des communes](https://geo.api.gouv.fr/decoupage-administratif/communes), extrait le 6 septembre 2026 (Licence Ouverte). Aucun service tiers appelé par le navigateur pour cette recherche. Les homonymes nécessitent de choisir la suggestion avec code postal ; les lieux inconnus sont exclus du rayon, sans être supprimés de la liste nationale.
- Filtres conservés dans les liens de navigation, l'API et le RSS ; position verticale conservée lors d'un changement. En cas de résultat vide, les élargissements sont proposés avec leur nombre de ventes et nécessitent un clic.
- Organisateur visible sur chaque carte lorsqu'il est renseigné. Les libellés de lieu manquant ne créent plus de pages ville ni de points de carte. Nettoyage des anciennes fiches au démarrage, sans supprimer les ventes.
- Deux sources ajoutées au collecteur existant : VPauto (séances, pas véhicules individuels) et Enchères Occitanes (calendrier de Montauban). Pour VPauto, chaque année est vérifiée dans le filtre daté de la page officielle, jamais devinée depuis le jour/mois du calendrier. Maximum huit vérifications par passage, cinq secondes entre requêtes ; pas de désactivation par snapshot partiel. Enchères Occitanes : une page par passage.
- Vérifications de réutilisation : [VPauto](https://www.vpauto.fr/mentions-legales) et [Enchères Occitanes](https://www.encheres-occitanes.fr/mentions-legales/) restent déclarées comme métadonnées publiques, usage commercial non confirmé. Ce n'est ni une licence ouverte ni un partenariat. Pas de copie de photos, descriptions, lots ou catalogues.
- Candidats non activés : [Mercier](https://www.mercier.com/p/mentions-legales/), [DPV Toulon](https://www.dpv-huissiers.com/mentions-legales/) et [Crédit Municipal de Bordeaux](https://creditmunicipal-bordeaux.fr/mentions-legales/) : clauses de réutilisation à clarifier avant collecte. DPV publie aussi des dates de publication dans les liens : à distinguer de la date d'adjudication avant tout futur connecteur.
- Alertes email et configuration de messagerie inchangées.

## Ce que « full automatique » signifie réellement

Une fois un connecteur autorisé configuré, le conteneur `worker` collecte les données au démarrage puis toutes les `INGEST_INTERVAL_MINUTES`. Il normalise les champs, rapproche les doublons, met à jour les fiches, supprime définitivement les ventes terminées et journalise les erreurs sans bloquer les autres sources. Un verrou partagé empêche deux collectes de modifier la base simultanément. Un snapshot vide n’efface pas les annonces existantes par défaut. Une clôture explicite expire à son échéance ; une date sans horaire reste valable jusqu’à la fin de journée (Europe/Paris). Pour les autres ventes sans fin publiée, `DEFAULT_EVENT_DURATION_HOURS` reste une règle interne de péremption, jamais un horaire officiel affiché. La suppression intervient au passage du collecteur.

Il n'existe pas de flux universel donnant toutes les ventes françaises. Les calendriers officiels AGRASC (ventes publiques et immobilières) sont contrôlés automatiquement chaque heure, en respectant `robots.txt`. Les dates multiples et les plages de dates sont gérées. L'API open data officielle du BODACC est aussi surveillée pour repérer les rares ventes judiciaires avec une date future explicite. Seules les informations factuelles minimales sont conservées. Les plateformes commerciales restent désactivées tant qu'un flux partenaire, une API, une licence ouverte ou une autorisation n'a pas été obtenu. Le projet ne contourne pas leurs protections.

## Architecture économique

```text
Cloudflare
    ↓
Nginx du VPS
    ↓
127.0.0.1:8010
    ├── conteneur web FastAPI
    ├── conteneur worker de collecte
    └── volume SQLite persistant
```

Aucun service de base de données payant n’est nécessaire au lancement. Un petit VPS avec environ 1 Go de RAM est conseillé. Si votre VPS actuel dispose déjà de la marge nécessaire, le coût d’infrastructure supplémentaire peut rester nul.

Les conteneurs sont exécutés avec un utilisateur non privilégié, un système de fichiers racine en lecture seule, toutes les capacités Linux supprimées et une rotation des journaux Docker.

## Test local

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
./scripts/run-local.sh
```

Le site est disponible sur `http://127.0.0.1:8010`. Les chemins de base de données et de configuration sont automatiquement adaptés au lancement hors Docker.

Tests automatisés :

```bash
pytest -q
```

## Déploiement sur le VPS

```bash
unzip encheres-radar-vps.zip
cd encheres-radar-vps
./scripts/deploy.sh
nano .env
./scripts/deploy.sh
```

Le premier lancement crée `.env`, génère automatiquement un jeton administrateur aléatoire, puis s’arrête pour vous laisser compléter la configuration.

À modifier impérativement dans `.env` :

- `SITE_BASE_URL` ;
- `CONTACT_EMAIL` ;
- `PUBLISHER_NAME` ;
- `SCRAPER_USER_AGENT` ;
- `ADMIN_TOKEN`, avec un secret aléatoire d’au moins 24 caractères.

Les secrets de source peuvent être référencés dans `config/sources.json` sous la forme `${NOM_VARIABLE}` puis définis uniquement dans `.env`.

L’application écoute uniquement sur `127.0.0.1:8010`. Copiez ensuite `nginx/encheres-radar.conf` dans `/etc/nginx/sites-available/`, adaptez le domaine et les certificats, puis activez le site.

```bash
sudo ln -s /etc/nginx/sites-available/encheres-radar.conf /etc/nginx/sites-enabled/encheres-radar.conf
sudo nginx -t
sudo systemctl reload nginx
```

Dans Cloudflare, créez le sous-domaine choisi, conservez SSL/TLS en **Full (strict)** et évitez `Cache Everything` sur les pages dynamiques. Les fichiers `/static/` peuvent être mis en cache longtemps.

## Premier lancement

Le site démarre vide. `SEED_DEMO=false` et aucune source n’est active. Les ventes arrivent uniquement par une source validée ou par le formulaire gratuit destiné aux maisons de ventes.

## Administration

L’interface privée est disponible à l’adresse :

```text
https://encheres.votre-domaine.fr/administration
```

Le jeton n’est conservé que pendant la session du navigateur et est envoyé dans l’en-tête `Authorization` des API privées. La page permet de consulter les sources, l’historique et de déclencher une collecte globale ou ciblée.

Déclenchement en ligne de commande :

```bash
curl -X POST \
  -H "Authorization: Bearer VOTRE_ADMIN_TOKEN" \
  https://encheres.votre-domaine.fr/api/admin/ingest
```

Pour une seule source :

```bash
curl -X POST \
  -H "Authorization: Bearer VOTRE_ADMIN_TOKEN" \
  "https://encheres.votre-domaine.fr/api/admin/ingest?source=identifiant-source"
```

## Ajouter une source

Les exemples sont dans `config/sources.json`. Ordre recommandé :

1. API officielle ou open data ;
2. CSV ou RSS/Atom officiel contenant les dates réelles de vente ;
3. pages contenant du JSON-LD `Event` ;
4. collecteur HTML limité, uniquement après validation des droits.

Une source activée doit déclarer `rights_basis`. Pour un flux sans heure de fin, `default_duration_hours` peut être défini par source ; la valeur générale est `DEFAULT_EVENT_DURATION_HOURS`.

Le champ `commercial_use_status` accepte trois valeurs : `allowed`, `unknown` ou `prohibited`. L'activation de la publicité ne bloque jamais une source au statut `unknown`. Seule une interdiction commerciale explicite, enregistrée avec `prohibited`, bloque sa collecte lorsque la publicité est active.

Le worker peut aussi envoyer un courriel après plusieurs échecs consécutifs d'une source. Renseignez `ALERT_EMAIL_TO`, `ALERT_EMAIL_FROM` et les variables `SMTP_*`, puis activez `ALERT_EMAIL_ENABLED=true`. Un seul message est envoyé par incident ; une nouvelle alerte devient possible après un rétablissement suivi d'une nouvelle série d'erreurs.

Les alertes publiques hebdomadaires utilisent le même serveur SMTP. Renseignez `PUBLIC_EMAIL_ALERTS_FROM`, puis activez `PUBLIC_EMAIL_ALERTS_ENABLED=true`. L'inscription exige une confirmation par email et chaque message contient un lien de suppression immédiate.

Bases acceptées :

- `official_api` ;
- `official_feed` ;
- `open_data` ;
- `permission` ;
- `public_metadata` ;

Le moteur ne conserve pas les descriptions, photographies, catalogues, PDF ou listes de lots des plateformes. Il conserve seulement les métadonnées factuelles nécessaires et le lien officiel.

Les valeurs sensibles peuvent rester hors du fichier JSON :

```json
"headers": {
  "Authorization": "Bearer ${PARTNER_API_TOKEN}"
}
```

Déclarez ensuite `PARTNER_API_TOKEN` dans `.env`. Une variable manquante bloque volontairement une source active au lieu d’envoyer une requête incomplète.

## Publicité

Les emplacements sont intégrés, mais aucun script publicitaire n’est chargé avec `ADS_ENABLED=false`.

Avant d’activer AdSense ou une autre régie :

1. finalisez les pages légales avec vos véritables informations ;
2. installez une CMP certifiée compatible avec la régie et renseignez `CMP_SCRIPT_URL` ;
3. renseignez l’identifiant éditeur, les quatre slots et `ADS_TXT_LINE` ;
4. contrôlez le refus, le retrait du consentement et l’absence de dépôt avant consentement ;
5. passez seulement ensuite `ADS_ENABLED=true`.

La publicité reste autour des résultats. Elle ne doit jamais masquer le nom ou le lien de la source.

## Sauvegarde

```bash
./scripts/backup.sh
```

Le script utilise l'API de sauvegarde SQLite, copie une base cohérente dans `backups/`, la compresse, calcule son empreinte et effectue une restauration d'essai. Exemple de planification quotidienne à 03:20 :

```cron
20 3 * * * cd /chemin/encheres-radar-vps && ./scripts/backup.sh >> /var/log/encheres-radar-backup.log 2>&1
```

Les sauvegardes sont conservées 30 jours par défaut. Cette durée peut être modifiée avec `BACKUP_RETENTION_DAYS` (minimum 7 jours). La base active supprime les ventes terminées ; les anciennes copies sont uniquement temporaires pour permettre une restauration après incident.

Pour revérifier la dernière copie sans toucher à la base active :

```bash
./scripts/verify-backup.sh
```

## Vérifications et maintenance

La surveillance locale contrôle toutes les cinq minutes les conteneurs, la dernière collecte, la dernière sauvegarde et l’accès public. Son état apparaît dans l’administration privée.

```cron
*/5 * * * * cd /chemin/encheres-radar-vps && ./scripts/monitor.py >> logs/monitor.log 2>&1
```

```bash
docker compose ps
docker compose logs --tail=100 web
docker compose logs --tail=100 worker
curl -fsS http://127.0.0.1:8010/api/health
```

Pour mettre à jour l’application après modification :

```bash
docker compose up -d --build
```

## Montée en charge

SQLite convient au lancement et à un trafic modéré. Si le volume ou les écritures augmentent fortement, la couche SQLAlchemy permet de migrer vers PostgreSQL sans refaire l’interface ni les connecteurs.

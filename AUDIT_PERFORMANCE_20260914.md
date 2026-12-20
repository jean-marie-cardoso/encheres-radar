# Contrôle LCP — 14 septembre 2026

## Ce que montre la capture Cloudflare

Période : 24 heures. Quatre visites et quatre pages vues, mais le graphique LCP ne montre que deux observations : une bonne sur `/`, une mauvaise sur `/region/bretagne`. Le chiffre « 50 % mauvais » ne mesure donc pas la moitié des pages du site. LCP P75 : 4 172 ms ; CLS : 100 % bon ; INP : aucune donnée.

La capture ne donne ni l'élément précis ni les conditions réseau du visiteur lent. Son délai de 4,17 s n'a pas été reproduit : sa cause exacte reste indéterminée.

## Mesures du site public

Chrome, réseau Slow 4G et processeur ralenti ×4. Aucun outil de mesure ni protection Cloudflare désactivé.

- Avant modification, Bretagne, mobile 390 × 844 : LCP 1 426, 1 488 et 1 436 ms ; médiane 1 436 ms. CSS effectivement transféré à chaque essai. Élément LCP : le H1. CLS nul.
- Avant modification, accueil : LCP 1 447 ms, CLS nul.
- Origine VPS, une requête Bretagne : premier octet en 33 ms. Aucune saturation observée au contrôle ponctuel.
- Après publication, nouveau contexte navigateur sans cache, Bretagne : LCP 1 580 ms en mobile et 1 728 ms en bureau 1365 × 900 ; CLS nul.
- Des rechargements avec CSS en cache donnent 684–744 ms. Ils sont volontairement exclus de la comparaison sans cache.

Ces essais restent sous le seuil LCP « bon » de 2,5 s, mais ne démontrent pas un gain net après modification et ne remplacent pas les mesures des visiteurs. Ne pas présenter 4,17 → 1,58 s comme un avant/après comparable.

## Modification publiée

- Le serveur annonce la feuille de style via `Link: <URL>; rel=preload; as=style` sur les seules pages HTML rendues avec cette feuille.
- Le lien stylesheet est placé plus tôt dans le head. Son URL est partagée avec l'en-tête pour éviter un double téléchargement lié à deux versions différentes.
- Aucun changement de design, JavaScript, collecte, base, publicité, CSP ou configuration Cloudflare. Les API, flux, fichiers de validation et erreurs ne préchargent pas de CSS. L'administration conserve `no-store`.

## Vérifications

82 tests locaux et 80 tests dans l'image de production passent. L'écart existait déjà avant ce travail : 80 locaux / 78 dans l'image précédente ; seul `tests/test_app.py` a été synchronisé. Pages publiques contrôlées en HTTP 200 ; absence d'erreur console et de débordement horizontal en mobile/bureau. Changement du filtre Format : position conservée exactement à 457 px. Application et collecteur opérationnels ; santé Soft Études inchangée.

Sauvegardes VPS : `backups/auctions-2026-09-14_16-47-53.db.gz` (restauration et intégrité vérifiées) et `backups/code-before-20260914-lcp.tgz`. Aucun ancien backup supprimé pour ce contrôle.

## Suite utile

Comparer des périodes avant/après publication dans Cloudflare, sur 7 ou 28 jours, en regardant le nombre d'observations. Si les mesures lentes se répètent, filtrer par URL, appareil et pays puis relever l'élément LCP dans la vue de débogage avant une modification plus importante. Aucun suivi automatique créé.

Références : [seuils Core Web Vitals](https://web.dev/articles/vitals), [préchargement par l'en-tête HTTP de la réponse](https://developer.chrome.com/docs/web-platform/early-hints).

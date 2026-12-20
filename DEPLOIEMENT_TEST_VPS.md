# Déploiement VPS

État du 15 septembre 2026.

## Installation actuelle

- dossier VPS : `/home/debian/apps/encheres-radar` ;
- application et worker isolés avec Docker dans ce dossier ;
- écoute privée : `127.0.0.1:8010` ;
- accès public : tunnel Cloudflare nommé `encheres-radar` ;
- redémarrage automatique : Docker ;
- données : SQLite dans `data/` ;
- sources réelles et publicités : désactivées ;
- données fictives : absentes.

Docker héberge le site et son worker. Le site Soft Études reste hors de cette composition Docker et n’est pas modifié.

Le Quick Tunnel temporaire est désactivé. Le tunnel nommé est exécuté dans le conteneur `encheres-radar-tunnel` avec un système de fichiers en lecture seule, sans privilèges supplémentaires et avec ses métriques limitées à `127.0.0.1:20242`.

## Commandes utiles

```bash
cd /home/debian/apps/encheres-radar
docker compose ps
docker compose logs --tail=100 web worker
docker ps --filter name=encheres-radar-tunnel
docker compose down
```

## Domaine public

1. `encheresradar.fr` et `www.encheresradar.fr` passent par le tunnel Cloudflare nommé.
2. L'origine reste privée sur `127.0.0.1:8010`.
3. Garder `SITE_BASE_URL`, `CONTACT_EMAIL`, `PUBLISHER_NAME` et le User-Agent à jour.
4. N'activer que des sources autorisées et garder le lien officiel visible.
5. Garder `ADS_ENABLED=false` jusqu'à la conformité légale et la CMP.

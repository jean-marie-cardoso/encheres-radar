# Sauvegarde Enchères Radar

Copie initiale réalisée le 2026-12-20T09:37:20+00:00.

- `main` : code local, tests et configuration du projet.
- `vps-snapshot` : copie des fichiers applicatifs du VPS lors de la sauvegarde initiale. Ce nom ne constitue pas un historique des déploiements ni une preuve de l’image Docker exécutée.
- Dépôt GitHub privé : https://github.com/jean-marie-cardoso/encheres-radar

Les fichiers `.env`, secrets, bases de données, journaux, exports privés, caches et anciennes sauvegardes sont exclus de Git. Les sauvegardes de base restent gérées séparément sur le VPS.

Le contrôle public effectué lors de cette sauvegarde a confirmé : Paris, Bourgogne-Franche-Comté et PACA indexables avec canonical propre et présence dans le sitemap ; filtres et administration toujours exclus. Une vente active suffit désormais pour les pages ville, région et catégorie. La suite locale compte 308 tests réussis.

Une sauvegarde Git ne publie pas le site. Pour sauvegarder les futures modifications : vérifier les fichiers proposés, créer un commit puis pousser vers GitHub. Aucun envoi automatique n’est configuré.

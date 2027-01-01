# RUNBOOK : exploiter SYNOESIS

Pour la personne qui fait tourner la plateforme. Les commandes se lancent depuis la racine du dépôt. Sans `make` ni `uv` dans le PATH, remplacer `make up` par `.venv\Scripts\python.exe -m synoesis.ops up`, et de même pour `down --data`, `status`, `restore-test` et `env-check`.

Règle commune : ces commandes n'agissent que sur les conteneurs `synoesis-*` et sur les programmes lancés par `up`. Elles ne touchent à aucun autre projet Docker de la machine.

## Démarrer

1. Ouvrir Docker Desktop et attendre qu'il soit prêt.
2. `make up` : conteneurs de données, migrations, puis modèles, API, worker, interface et serveur MCP (si `MCP_TOKEN` existe).
3. `make status` : tout doit être « ok ». Interface : <http://127.0.0.1:3200>, écran **Santé** pour le détail.

Une commande déjà faite peut être relancée : ce qui tourne n'est pas relancé. Un seul programme : `python -m synoesis.ops up --only worker`.

Suspendre la collecte et l'analyse sans couper l'application : `python -m synoesis.ops down --only worker`. Les questions, les enquêtes et les écrans restent ouverts sur les données déjà en base ; les alertes, les sauvegardes automatiques et la relecture des articles s'arrêtent aussi.

## Arrêter

- `make down` : programmes, puis conteneurs de données. Rien n'est effacé.
- `python -m synoesis.ops down --only worker,api` : seulement ces programmes. À faire avant de changer leur code ou `.env`, puis `up`.

## Après une coupure de courant ou un redémarrage de la machine

Docker relance seul les conteneurs de données. Le superviseur relance les programmes à l’ouverture de session, si sa tâche est installée ; sinon, faire `make up`. Les files reprennent où elles en étaient : une tâche n'est close qu'une fois finie. Vérifier ensuite `make status`, puis la date de la dernière sauvegarde.

## Superviseur

- Installer : `python -m synoesis.ops supervisor`. Windows le lance à l’ouverture de session, puis toutes les deux minutes. Retirer : ajouter `--remove`.
- Il relance un programme absent ou muet, seulement si Docker et la base répondent. Il ne touche jamais à Docker ni à un autre projet.
- `make down` lui dit de ne rien relancer. Chaque relance est écrite dans `var/restarts.jsonl` et dans Santé, panneau Disponibilité.
- Plusieurs relances « ne bat plus » à la suite : la machine manque de mémoire. Fermer un autre projet plutôt que relancer encore.

## Docker ou la base ne répond plus

1. `docker version` : pas de réponse après une minute (une machine saturée est lente), le moteur est tombé. Le relancer depuis Docker Desktop. Cela arrête aussi les conteneurs des autres projets : le décider, ne pas l'automatiser.
2. Moteur vivant, base muette : `docker compose ps`, puis `docker compose logs --tail 50 postgres` et `docker compose restart postgres`.
3. Les programmes attendent et se reconnectent. Si l'un d'eux reste en erreur dans `make status`, l'arrêter et le relancer seul.
4. Cause la plus fréquente sur 16 Go : mémoire pleine. Fermer un autre projet avant de relancer.

## Sauvegarder et restaurer

- Automatique : une par jour dans `var/backups/`, sept gardées (`BACKUP_KEEP`). Les sauvegardes manuelles ne sont jamais effacées.
- Manuelle : `python -m synoesis.cli backup`. Toujours avant une migration.
- Vérifier une sauvegarde sans risque : `make restore-test`. Elle est restaurée dans une base temporaire, ses lignes sont comptées, la copie est supprimée.

Restaurer pour de vrai (**remplace les données actuelles**) :

```bash
python -m synoesis.cli backup                               # l'état actuel, au cas où
python -m synoesis.ops down                                 # plus personne n'écrit
docker compose cp var/backups/FICHIER.dump postgres:/tmp/r.dump
docker compose exec postgres dropdb -U synoesis --force synoesis
docker compose exec postgres createdb -U synoesis synoesis
docker compose exec postgres pg_restore -U synoesis -d synoesis --no-owner /tmp/r.dump
make up
```

L'index de recherche se remet d'accord avec la base une fois par jour (tâche « reconcile » du worker, lancée aussi à son démarrage). Une restauration ne touche pas aux données brutes de MinIO.

## Changer une clé

1. Modifier la ligne dans `.env`. Jamais ailleurs, jamais dans un message.
2. `make env-check` : « présente », « absente » ou « invalide ». La valeur n'est jamais affichée.
3. `python -m synoesis.ops down --only worker,api`, puis `up` : `.env` est lu au démarrage.

Secrets locaux manquants : `python -m synoesis.ops gen-secrets`. Il remplit les vides et ne touche pas aux autres.

**Mot de passe de Postgres.** Il est enregistré dans la base : changer `.env` seul coupe l'accès.

```bash
python -m synoesis.ops down
docker compose exec postgres psql -U synoesis -d synoesis
\password synoesis          # demande la nouvelle valeur sans l'afficher
\password synoesis_reader   # compte de lecture, si on le change aussi
\q
```

Mettre la même valeur dans `POSTGRES_PASSWORD` **et** `DATABASE_URL` (`SYNOESIS_RO_PASSWORD` et `DATABASE_URL_READONLY` pour le compte de lecture), puis `make up`. Éviter `@ : / # %` dans ces mots de passe : ils font partie d'une adresse.

**Mot de passe de MinIO.** Les données ne dépendent pas de lui : `python -m synoesis.ops down`, puis `python -m synoesis.ops gen-secrets --replace-examples` (seulement si la valeur est celle de l'exemple ; sinon modifier `.env`), puis `docker compose up -d minio` et `make up`.

## Débloquer une file

`make status` donne la longueur des files et la tâche lourde en cours.

| Ce qu'on voit | Ce que c'est | Que faire |
|---|---|---|
| `heavy` reste sur la même tâche des heures | un programme lourd est bloqué | trouver le programme dans `var/heavy.holder`, l'arrêter : le système libère la place aussitôt. Ne pas effacer `var/heavy.lock` |
| « mémoire disponible insuffisante » dans `var/logs/worker.log` | une tâche attend de la mémoire | fermer un autre programme ; elle part seule |
| `llm` : beaucoup de `claims` ou `retitle` en attente | quota gratuit du jour épuisé | attendre ; il se recharge au fil des 24 h. `python -m synoesis.cli llm status` montre ce qui reste |
| `translate` élevé | traductions locales en retard | `python -m synoesis.cli translate-missing --minutes 60` |
| beaucoup de documents sans entités | lecture en retard | `python -m synoesis.enrich.cli run --limit 500 --max-minutes 60` |
| `index` ne descend pas | Weaviate ne répond pas | `docker compose restart weaviate` ; rien n'est perdu, la file est dans la base |

Des tâches restées « running » après une coupure sont remises en attente par le passage suivant de la file.

## Une source en échec

Écran **Sources**, ou `python -m synoesis.ingest.cli health`. Trois échecs de suite : état `degraded`, essai toutes les 24 h. Une erreur 403 ou une interdiction de `robots.txt` est un refus : remplacer la source, ne pas la contourner.

## Changements et cache

- Santé, panneau Fraîcheur : articles modifiés, retirés, délais par étape. Un retard crée une alerte.
- Vider le cache des réponses : changer une version suffit (modèle, prompt). Une seule réponse : bouton « Recalculer ».
- Le flux n’avance plus : `docker exec synoesis-redis-1 redis-cli xinfo groups synoesis:changes`. La colonne `pending` doit redescendre ; un message échoué est repris, puis abandonné et noté dans le journal du worker.
- Désactiver la relecture des articles : `RECHECK_PER_RUN=0`, puis relancer le worker.

## Contrôle avant commit

`make hooks` une fois, puis rien : le contrôle part seul quand un commit touche les prompts, les modèles, le routage ou le cache. Il demande la base et le service des modèles. Après une baisse voulue et expliquée : `python scripts/gate.py --update`, dans le même commit.

## Disque

`python -m synoesis.ops clean` applique les plafonds (le worker le fait chaque jour) : journaux de 10 Mo tournants, traces, réponses en cache, positions d'avions et de navires (48 h). `var/quant/` ne sert qu'à construire les modèles locaux et peut être effacé.

## Alertes d'exploitation

Le worker surveille les services, les sources, les quotas, la mémoire, le disque et l'âge de la sauvegarde. Un problème crée une alerte dans l'écran **Alertes**. L'envoi sur téléphone demande `NTFY_ENABLED=true` : le message dit seulement qu'il y a une alerte, sans contenu.

## Essai d'endurance

`make up`, puis `make soak HOURS=24`. La commande observe la plateforme sans rien démarrer ni redémarrer. Elle s'arrête en erreur si le worker disparaît ou si son journal se tait 15 minutes, et finit par un résumé. Garder le PC branché et hors veille. Dernier essai : 28/12/2026, arrêté à 17 h, cause corrigée (Redis), non relancé.

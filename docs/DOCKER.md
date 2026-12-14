# Déploiement Docker

Les données restent dans les volumes existants. Une mise à jour ne recrée pas la base.

## Construire

```powershell
docker compose --profile app build
```

Le profil `app` construit l'API, le worker, les migrations et le frontend. Postgres, Redis, MinIO et Weaviate restent les services de données.

## Démarrer

```powershell
docker compose up -d postgres redis minio weaviate
docker compose --profile app up -d
```

Sans le profil `app`, l'API et le frontend continuent de tourner sur la machine, comme aujourd'hui.

## Arrêter

```powershell
docker compose --profile app stop
```

## Journaux

```powershell
docker compose --profile app logs -f api frontend
```

## Mettre à jour

```powershell
docker compose --profile app build
docker compose --profile app up -d
```

Les migrations s'exécutent dans le service `migrate` avant l'API. Elles n'effacent pas les tables existantes.

## Sauvegarder

```powershell
docker compose exec postgres pg_dump -U synoesis -d synoesis -Fc -f /tmp/synoesis.dump
docker compose cp postgres:/tmp/synoesis.dump .\var\backups\synoesis.dump
```

## Restaurer

Arrêter l'API et le worker, puis :

```powershell
docker compose cp .\var\backups\synoesis.dump postgres:/tmp/synoesis.dump
docker compose exec postgres pg_restore -U synoesis -d synoesis --clean --if-exists /tmp/synoesis.dump
```

Ne restaurer qu'après avoir vérifié que le fichier de sauvegarde est celui de cette base.

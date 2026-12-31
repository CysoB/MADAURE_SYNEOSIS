# CI plus économe

État au 31/12/2026. Workflows écrits, YAML relu par un analyseur ; `actionlint` n'est pas installé sur la machine. **Aucun run n'a été observé** : ce qui suit sur les durées est une estimation, pas une mesure.

## Ce que le dépôt consommait : rien

- `MADAURE_SYNEOSIS` n'a jamais contenu de `.github/workflows` : ni sur la copie de travail, ni dans l'historique d'aucune branche locale ou distante connue.
- Le quota épuisé ce mois-ci vient donc d'un **autre dépôt du compte**. À vérifier dans GitHub : *Settings > Billing and licensing > Usage*, trié par dépôt.
- Le dépôt répond à une lecture sans compte : il est **public**. GitHub ne décompte pas les runners standards des dépôts publics. S'il devient privé, les minutes ci-dessous seront décomptées.

## Minutes par push

| | Avant | Après (estimé) |
|---|---|---|
| Push de code | 0 | 6 à 9 au premier run, 4 à 6 avec les caches |
| Push de documentation seule | 0 | 0 |
| Deux pushs rapprochés sur la même branche | 0 | celui d'avant est annulé |
| Intégration et construction du front | 0 | 0 par push ; environ 10 à 15 par lancement à la main |

Base de l'estimation : 461 tests unitaires en 45 s à 4 min 30 de calcul sur la machine locale selon sa charge, plus installation de PyTorch (version CPU), mypy et dépendances du front. GitHub arrondit chaque job à la minute supérieure. Plafonds : 12 min pour Python, 8 min pour le front.

L'effet net est donc une **hausse depuis zéro**, limitée par les règles ci-dessous, et non une baisse.

## Workflows

| Fichier | Déclenchement | Contenu |
|---|---|---|
| `rapide.yml` | push touchant le code, ou à la main | Ruff et mypy contre `lint-baseline.json`, tests unitaires ; types, ESLint et Vitest du front |
| `lourd.yml` | à la main seulement | tests d'intégration avec les quatre services Docker, construction du front |

- `concurrency` et `cancel-in-progress` sur les deux.
- Caches uv (`uv.lock`) et pnpm (`pnpm-lock.yaml`). Le dépôt n'utilise ni pip ni npm.
- Aucun modèle téléchargé : modèle de langue simulé, vecteurs par hachage, `HF_HUB_OFFLINE=1`.
- Aucun secret GitHub nécessaire. Les mots de passe de l'intégration sont tirés au hasard à chaque run.
- Pas de passage nocturne : personne n'en lirait le résultat, et il coûterait 300 à 450 min par mois.

## Ce qui reste sur la machine

| Contrôle | Commande | Pourquoi pas en CI |
|---|---|---|
| Routage, cache, recherche, injections, extraction | `make gate`, lancé aussi avant chaque commit sensible | lit la base et les modèles locaux |
| Navigateur (51 tests) | `make test-e2e` | les tests lisent les données réelles collectées |
| Bancs complets | `python -m synoesis.eval run --suite all` | base réelle et quota des modèles gratuits |

## À vérifier au premier run

- mypy et les tests n'ont tourné que sous Windows : un écart sous Linux est possible.
- Tant que le compte est bloqué par son quota, un run peut être refusé ou rester rouge sans que le code soit en cause.
- Pour suspendre la CI : *Actions > rapide > Disable workflow*.

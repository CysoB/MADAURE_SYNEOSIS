# MADAURE SYNOESIS — v0.9

Plateforme OSINT multi-agentique et prospective (prototype de portfolio, **sans usage commercial**).

- **v0.1 (R0–R3)** : registre de sources → collecte multicanal → brut immuable (MinIO) → normalisation, assainissement, scan d'injection, déduplication par origine → PostgreSQL (+ outbox) → Weaviate → réponses aux citations vérifiées par code.
- **v0.2 (R4, R5, R7)** : les documents deviennent des **entités** (GLiNER, Wikidata), des **assertions** (LLM léger, sortie typée) et des **événements géolocalisés** (GeoNames hors ligne), avec niveau de confirmation indépendante et contradictions (NLI). Un **graphe temporel** bi-temporel relie entités et événements. L'API les expose, et un **front Next.js** remplace Streamlit : globe, carte animée dans le temps, explorateur d'événements, graphe, question en streaming, santé des sources.
- **v0.3** : investigations T2 (plan figé, outils en liste blanche, enveloppes HMAC, vérificateur), Forecast Engine déterministe et scénarios Foresight, watchlists, alertes ntfy, signaux OpenSky / AIS / IODA / PortWatch. Le front ajoute Investigations, Prospective, Watchlists et Alertes.

- **v0.4 à v0.6** : brief du jour, couverture comparée, hypothèses concurrentes, traduction locale, affirmations lues sans modèle de langage, prévisions mensuelles à côté de VIEWS, signaux faibles, serveur MCP.
- **v0.7** : mise en service. Toute la plateforme tient dans 4 Go, se lance en une commande, se surveille (écran Santé), se sauvegarde et se restaure.
- **v0.8** : questions d'état répondues sans modèle, cache de réponses daté et retiré dès qu'une preuve change, articles corrigés ou supprimés suivis à leur source, délais et coûts par route dans l'écran Santé, contrôle de qualité avant chaque commit sensible.
- **v0.9** : la collecte et l'analyse se règlent dans l'application, selon la machine : débit, mémoire, plages horaires, parts de calcul, priorité et rythme de chaque source, avec le coût annoncé avant de valider.

Installer ailleurs : [docs/INSTALLER.md](docs/INSTALLER.md). Utiliser : [docs/GUIDE.md](docs/GUIDE.md). Exploiter : [docs/RUNBOOK.md](docs/RUNBOOK.md). Comprendre : [DOCUMENTATION.md](DOCUMENTATION.md).
Architecture de référence : [docs/architecture.md](docs/architecture.md).
Écarts assumés : [docs/DECISIONS.md](docs/DECISIONS.md). Tests reportés : [docs/TODO_FINAL_TESTS.md](docs/TODO_FINAL_TESTS.md).

## Prérequis

- Docker Desktop (Compose v2). La VM n'héberge que les services de données.
- Python 3.12 et [uv](https://docs.astral.sh/uv/) ; Node.js 22 et [pnpm](https://pnpm.io/) 9.
- `make`, facultatif : chaque cible du `Makefile` est une commande `uv run …` que l'on peut taper à la main.
- 16 Go de mémoire : la plateforme en prend 4 au plus. 10 Go de disque.
- Une clé [Groq](https://console.groq.com/keys), gratuite, pour les réponses rédigées et les investigations. Sans elle, la collecte, la recherche, la carte et les prévisions marchent quand même.

## Premier démarrage (moins de 15 minutes)

Docker Desktop doit être ouvert.

```bash
uv sync --extra ml                                   # 1. dépendances Python
pnpm --dir frontend install                          #    et de l'interface
uv run python -m synoesis.ops gen-secrets --replace-examples   # 2. crée .env, mots de passe locaux au hasard
                                                     # 3. mettre GROQ_API_KEY (et HF_TOKEN) dans .env
echo NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:28000 > frontend/.env.local
pnpm --dir frontend build                            # 4. interface
make up                                              # 5. base, modèles, API, collecte, interface
make seed && make geonames                           # 6. registre des sources, noms de lieux (une fois)
make env-check                                       # 7. chaque clé : présente, absente ou invalide
```

Ouvrir <http://127.0.0.1:3200>. La collecte et l'analyse s'activent dans Administration → Ingestion et analyse. Les premiers articles arrivent en quelques minutes, les premiers événements après la première passe de lecture. Les modèles locaux publiés sont téléchargés au premier usage (environ 1 Go). `python -m synoesis.ops models` construit des versions plus légères : une fois, 4 Go de disque temporaire, une dizaine de minutes ; ce n'est pas nécessaire pour commencer.

Ensuite : `make up`, `make down`, `make status`.

### Développer

Services de données seuls : `make up-data`. API, worker et interface à la main : `make api`, `make worker`, `make front`.

`frontend/.env.local` ne contient que `NEXT_PUBLIC_API_BASE_URL=http://127.0.0.1:28000` : aucune clé n'atteint le navigateur.

| Service | URL locale |
|---|---|
| Front (Next.js) | http://127.0.0.1:3200 |
| API (FastAPI, `/docs`, `/metrics`) | http://127.0.0.1:28000 |
| Console MinIO | http://127.0.0.1:29001 |
| Neo4j (profil `graph`) | http://127.0.0.1:27474 |
| Langfuse (profil `observability`) | http://127.0.0.1:23000 |
| Grafana / Prometheus | http://127.0.0.1:23001 / http://127.0.0.1:29090 |

### Profils Docker optionnels (chacun avec une limite mémoire)

- `make up-graph` : **Neo4j**, projection du graphe (heap 512 Mo). Renseigner `NEO4J_PASSWORD`, puis `make graph-sync` (ou `uv run synoesis-enrich neo4j-rebuild`) et `GRAPH_BACKEND=neo4j` pour que l'API l'utilise. PostgreSQL reste la source de vérité.
- `make up-obs` : **Langfuse**, ClickHouse, Prometheus, Grafana. Sans ce profil, les traces vont dans `var/traces/traces.jsonl` (rotation), lisibles dans la page Administration.
- `make up-app` : API et worker dans Docker au lieu de l'hôte (machine avec plus de mémoire).

### GeoNames

`make geonames` télécharge `cities15000`, `admin1CodesASCII` et `countryInfo` depuis `download.geonames.org` dans `var/geonames/`, puis les charge dans PostGIS (environ 37 000 lieux, 340 000 noms). Le géocodage est ensuite entièrement hors ligne. Pour recharger un dump déjà téléchargé : `uv run synoesis-enrich geonames`.

### Enrichissement

`synoesis-enrich run` traite seulement les documents nouveaux (empreinte par étape) :

1. entités nommées (GLiNER), liaison Wikidata (≤ 1 requête/s, cache Postgres), géocodage GeoNames ;
2. assertions par LLM léger, documents dédupliqués triés par récence puis fiabilité, dans la limite de `LLM_DAILY_TOKEN_BUDGET` ; cache SHA-256 (aucune ré-extraction) ;
3. rattachement aux événements (±48 h, distance, entités communes, similarité), niveau de confirmation, contradictions (NLI), relations du graphe.

`synoesis-enrich status` affiche l'avancement. Sur une machine juste en mémoire : `uv run synoesis-enrich run --no-claims` (entités seules), puis `uv run synoesis-enrich run`. `--max-minutes 20` borne la durée d'une passe (les documents restants seront repris à la suivante).

## Le front

Vingt écrans, décrits dans [docs/GUIDE.md](docs/GUIDE.md), et un panneau de question ancré partout. Les principaux :

| Page | Contenu |
|---|---|
| Command Center | globe des dernières 24 h, tuiles alertes / investigations / indicateurs, fil live, zones d'activité inhabituelle, entités les plus citées, santé des sources |
| Carte et chronologie | heatmap, événements, arcs, zones imprécises, avions, navires, connectivité IODA, détroits PortWatch, timeline |
| Événements | liste virtualisée filtrable ; fiche : trois dates, sources groupées par origine, confirmation, contradictions, entités, assertions citées, historique |
| Graphe | Sigma.js, profondeur 1–2, filtres par relation, curseur « état au » |
| Investigations | plan d'agents, réponse en flux, badge de verdict, preuves, rejeu des investigations passées |
| Prospective | questions suivies, bandes de probabilité, scores Brier, scénarios Foresight, bouton « surveiller cet indicateur » |
| Watchlists | trois listes par défaut et création par pays et bbox ; la liste choisie est dans l'URL (`?id=`) |
| Alertes | filtres de statut, indicateur ntfy, cloche avec compteur dans la barre |
| Sources | registre, section Newsletters (sans URL), ReliefWeb affiché comme RSS |
| Administration | jetons LLM par jour et par agent, latences, TTFT, réponses 429, traces récentes |

Raccourcis : `Ctrl K` palette, `Ctrl J` question, `Alt+0` … `Alt+9` pages, `[` barre latérale, `Espace` lecture de la timeline. Le contexte (zone, période, catégories, entité, événement) vit dans l'URL : une vue = un lien.

`synoesis doctor` vérifie chaque clé sans jamais afficher sa valeur. `AISSTREAM_API_KEY` vide désactive le connecteur navires (`disabled_missing_credentials`). Les actions manuelles (abonnement ntfy, inscriptions newsletters) sont dans `var/local_setup.md`, ignoré par git.

Après un changement de l'API : `make openapi` régénère `frontend/src/lib/api-types.ts`.

## Newsletters : Gmail dédié

1. Créer un compte Gmail réservé à la collecte (jamais un compte personnel).
2. Activer la **validation en deux étapes** (Compte Google → Sécurité).
3. Créer un **mot de passe d'application** (Sécurité → Mots de passe des applications) et le mettre dans `IMAP_APP_PASSWORD` ; `IMAP_USER` = l'adresse.
4. Vérifier que l'accès IMAP est activé dans les paramètres Gmail.
5. Créer un libellé par source, `synoesis/<source_id>`, et un filtre Gmail qui y range les e-mails de l'expéditeur.
6. Renseigner `allowed_senders` dans `synoesis/ingest/sources/newsletters.yaml`.

Les e-mails d'expéditeurs non autorisés et les confirmations d'inscription partent en table `quarantine` (revue manuelle). Les liens de suivi ne sont jamais suivis, les pièces jointes sont ignorées, le `.eml` complet est archivé dans MinIO.

## Détection d'injection : Llama Prompt Guard 2

1. Se connecter sur Hugging Face et accepter la licence de [meta-llama/Llama-Prompt-Guard-2-86M](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-86M).
2. Créer un jeton en lecture (Settings → Access Tokens) et le mettre dans `HF_TOKEN`.

Sans jeton ou sans licence, le worker affiche un avertissement au démarrage et utilise uniquement les règles regex. Un document suspect est **marqué, jamais supprimé**, et exclu du contexte LLM.

## Ajouter une source en 3 commandes

```bash
# ma_source.yaml : id, name, kind (rss, google_news, sitemap, scrape, imap_newsletter, gdelt…),
# url ou query, language, country, categories, reliability (A–F), fulltext, schedule, license…
uv run synoesis-ingest add ma_source.yaml   # validation + healthcheck + probation
uv run synoesis-ingest test ma_source       # collecte à blanc, 5 items
uv run synoesis-ingest activate ma_source   # sortie de probation
```

La page Sources du front fait la même chose (formulaire, puis bascule probation / actif).
Une source qui échoue 3 fois de suite passe en `degraded` et bascule sur son repli (`fallback` du registre, sinon Google News `site:<domaine>`) ; le canal principal est retenté toutes les 24 h.

## Commandes ajoutées en v0.5

- `python -m synoesis.cli llm status` : requêtes restantes par modèle, file d'attente, arriéré. `llm run` traite la file, `llm simulate --documents 650` simule une journée sans appeler de modèle.
- `python -m synoesis.cli replay --source <id> --since AAAA-MM-JJ` : reconstruit les documents d'une source depuis la zone brute, sans nouvelle collecte.
- `python -m synoesis.cli classifier` et `reclassify` : classifieur local et reclassement des événements. Une décision d'analyste n'est jamais remplacée.
- `python -m synoesis.eval run --suite all --tag <version> --compare v0.4` : bancs d'essai, avec un code de sortie 1 en cas de régression.
- Avant une migration : `python -m synoesis.cli backup`.

Un connecteur ou un fournisseur dont la clé manque dans `.env` reste désactivé et le dit dans la page Administration. Les choix de conception sont dans `docs/DECISIONS.md` (D117 à D124 pour la v0.9).

## Tests

```bash
make test               # Python, suite rapide (< 60 s, sans réseau, Docker ni modèle lourd)
make test-integration   # parcours ingestion → Weaviate → /ask, puis entités → événement → /events/{id} → graphe
make test-front         # tsc, eslint, Vitest (< 30 s)
make test-e2e           # un test Playwright de fumée (API et front démarrés)
make lint               # ruff + mypy
```

## Garanties de sécurité

- `robots.txt` respecté, User-Agent identifiable avec contact, limite par domaine, aucun contournement de paywall ni de protection anti-robot.
- Texte intégral seulement si `fulltext: allowed`.
- Contexte LLM encapsulé dans des balises à marqueur aléatoire, extraction comprise ; le contexte n'est jamais une instruction.
- Chaque citation est vérifiée par code (réponses et assertions) ; un document suspect d'injection ne produit ni assertion ni relation.
- Assertions extraites : `reported_claim` et `tainted` ; jamais `verified_fact` sans deux origines indépendantes.
- Agents en lecture seule, sans outil à effet de bord.
- Front : aucun HTML de source rendu, liens externes `noopener noreferrer`, CSP stricte, aucune clé côté navigateur.

# Reprise session 3 — pour Claude au reset

Document de passation. Branche `synoesis`. Ne pas pousser. Aucun secret ici : les valeurs de clés, le topic ntfy et les adresses Kill the Newsletter restent dans `.env` et `var/local_setup.md` (ignorés par git).

## Où reprendre

La session 3 du prompt (`docs` de référence : `docs/architecture.md`, écarts dans `docs/DECISIONS.md`) est exécutée jusqu'au bloc 9, avec les réserves listées plus bas.

Point d'arrêt de l'instance précédente : après le commit `6f04797` (fin du bloc 4, orchestration T2), au milieu du bloc 5. Cette reprise a terminé les blocs 5 à 9.

Commits de cette reprise, du plus ancien au plus récent :

- `042a3c4` — Forecast Engine, UCDP, Foresight
- `3d92643` — watchlists, alertes, ntfy
- `f871a5f` — signaux OpenSky, AIS, IODA, PortWatch
- `84082f4` — API v0.3 et front (prévisions, alertes, signaux, quatre pages)
- le commit suivant — tests doctor, README v0.3, décisions D42–D43 et ce document

## Graphify

Installé pour limiter les tokens. CLI : `graphify` dans `C:\Users\samyr\.local\bin` (à préfixer dans le PATH PowerShell). Paquet `graphifyy`. Règle Cursor : `.cursor/rules/graphify.mdc`. Skill Claude : `C:\Users\samyr\.claude\skills\graphify\SKILL.md`.

Le graphe est dans `graphify-out/` (gitignoré) : environ 225 fichiers, 2573 nœuds, 7623 arêtes. Benchmark mesuré : corpus naïf ~171 533 tokens, requête moyenne ~1 396 tokens.

Avant d'explorer le code, lancer une commande courte :

- `graphify def NOM`
- `graphify callers NOM` / `graphify callees NOM`
- `graphify outline FICHIER`
- `graphify query "question"`

Puis lire seulement les lignes indiquées. Le graphe date d'avant les fichiers v0.3 (`forecasts.py`, pages `investigations`, `prospective`, `watchlists`, `alerts`). Après reprise : `graphify update .` (AST seul, pas d'appel API). `GRAPHIFY_BACKEND=none` : les communautés restent « Community N ».

## Ce qui tourne

Services de données Docker du projet, ports liés à `127.0.0.1` : Postgres `25432`, MinIO `29000`, Redis `26379`, Weaviate `28080`. API uvicorn native : `127.0.0.1:28000`, version `0.3.0`. Front Next : `http://127.0.0.1:3200` (voir D44).

Chiffres relevés le 13 décembre 2026 :

- Santé API : postgres, redis, weaviate, minio OK.
- Corpus : 1 737 documents, 154 événements, 44 sources actives dans les tuiles, 54 sources au registre.
- UCDP : 18 598 événements stockés en Parquet MinIO `reference/ucdp/ged_hdx.parquet`.
- Prévisions : 9 questions, 9 prévisions live, backtests scorés (Brier affichés dans Prospective, 1 552 points de fiabilité). Fenêtres live pas encore échues, donc 0 résolution live. Données UCDP en retard : la prévision du jour est la climatologie (D43), le meilleur modèle du backtest reste dans `details` des lignes `mode=backtest` (Mali et Burkina : poisson).
- Scénarios Foresight : 9 (Mali, Algérie, Yémen × tendance / escalade / désescalade), verdict `weak`, bandes issues des prévisions.
- Watchlists par défaut : Algérie et Maghreb, Détroits stratégiques, Sahel. CRUD vérifié (création puis suppression d'une liste temporaire).
- Alertes : 28 émises, digest ntfy envoyé après correction ASCII des en-têtes. Une alerte passée à `read` pendant la vérification (27 ouvertes ensuite). 0 critique.
- Signaux : OpenSky 15 points, IODA 27, PortWatch 132, AIS 0 car clé absente. Carte : 28 objets signaux au dernier chargement.
- Newsletters : 9 flux `rss_natif`, Reuters et Japan Times `inscription_manuelle_requise`. ReliefWeb collecté via Google News `site:reliefweb.int`.
- Jetons LLM du jour (admin) : claims ~138 appels la veille ; foresight 3 appels le 13 (modèle lourd).
- Lignes `extractor=fake` : 0.
- Investigation T2 réelle terminée : `a87cd106-d662-4d9f-bb83-e97448f2ca62`, route `comparison -> T2`, question Mali/Niger. Statut `done`, 12 étapes (`route`, `plan`, workers, `evidence`, trois `verdict`, `answer`), 6 226 jetons, 7 preuves, réponse de 396 caractères. Fidélité 0 : le vérificateur n'a gardé aucune assertion. À relire dans `/investigations?id=a87cd106-d662-4d9f-bb83-e97448f2ca62`.

`synoesis doctor` : clés présentes OK, y compris ntfy HTTP 200 avec `--notify`. `AISSTREAM_API_KEY` absente. `NEWSLETTER_FEEDS` absente (les flux KTN sont dans le YAML local, pas dans `.env`). `HF_TOKEN` est définie.

## Front vérifié

Ouvrir `http://127.0.0.1:3200`. Le port 3000 appartient à QA Agent RAG (`qa-frontend`) : `localhost:3000` et `127.0.0.1:3000` ne sont pas SYNOESIS.

Parcours contrôlé : Command Center (28 alertes, 15 indicateurs, globe, fil live), Prospective (9 questions, scores Brier, 9 scénarios), Alertes (filtre, ntfy connecté, passage en `read`), Carte (couches avions, navires, IODA, détroits, 108 points, 28 signaux), Watchlists (3 listes), Sources (newsletters et registre), Investigations (plan à six agents, formulaire). `pnpm typecheck` et `pnpm lint` étaient verts avant les derniers ajustements de cloche et de preuves ; relancer `pnpm typecheck` et `pnpm lint` au début de la reprise.

Ajustements de fin de bloc 8 : cloche avec compteur dans la barre, toast si une alerte `critical` apparaît, watchlist sélectionnée via `?id=`, note de climatologie sur Prospective, panneau Preuves à droite des investigations.

Le bandeau Next « hydration » sur `Shell.tsx` est apparu dans l'outil de dev. Le store UI n'est pas persisté. À confirmer hors extension de navigateur avant de le traiter comme un défaut produit.

## Contraintes à garder

- Ne pas arrêter les conteneurs `qa-*`, `qa-ci-*`, airflow, gitlab-runner, portainer. Ne pas redémarrer Docker Desktop. Postgres a été en recovery puis est redevenu sain tout seul.
- Ne jamais afficher une valeur secrète. Le topic ntfy et les adresses KTN sont seulement dans `var/local_setup.md`.
- `uv` et `git` ne sont pas dans le PATH PowerShell. Python : `.venv\Scripts\python.exe` ou `py -3.12 -m uv`. Git : `C:\Program Files\Git\cmd\git.exe`. Pas de HEREDOC bash : `git commit -F`.
- `uv sync` sans `--extra ml` retire les paquets ML. Restaurer avec `py -3.12 -m uv sync --extra ml`. Pendant un job long : `.venv\Scripts\python.exe -m ...` et `uv run --no-sync`.
- MiniLM est gardé à la place de bge-m3 (D32), machine juste en mémoire.
- Pas de contournement captcha, anti-robot, ToS, ni des 406 HDX / ReliefWeb (D38, D41).
- Tests vitaux seulement. `make test` vise moins de 60 s. Les tests longs sont dans `docs/TODO_FINAL_TESTS.md`.
- Code et commits en anglais. README, docs et UI en français.
- Une investigation T2 à la fois (429 sinon).

## Ce qui reste

1. Comprendre pourquoi cette investigation T2 a une fidélité 0 (assertions toutes retirées) et si le vérificateur léger est trop strict sur ce corpus. Le rejeu front reste à ouvrir une fois dans le navigateur.
2. Poser `AISSTREAM_API_KEY`, puis `synoesis signals run`. Les navires sont en nuage de points, pas encore en TripsLayer.
3. Inscriptions manuelles Reuters et Japan Times (`var/local_setup.md`), puis `NEWSLETTER_FEEDS` dans `.env` après copie `.env.bak`.
4. Laisser les fenêtres de prévision se clore, puis `forecast run` pour la résolution live.
5. Scan du bundle `.next/` (aucune clé). Le test actuel couvre doctor et le rendu des verdicts, pas le build de production.
6. `graphify update .` pour inclure les fichiers v0.3.
7. E2E Playwright des nouvelles pages. Le smoke historique vise encore surtout Command Center, carte, événements et question.

Priorités session 4, inchangées : RAGAS et red team, Langfuse et Grafana, TimescaleDB pour les signaux, export PDF/Docx, démo portfolio figée.

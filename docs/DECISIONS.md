# Décisions d'écart (v0.1)

Format : **contexte** / **choix** / **conséquence**.

## D01 — Planification : APScheduler au lieu d'Airflow
- Contexte : l'architecture prévoit Airflow ; trop lourd pour une tranche v0.1 mono-développeur.
- Choix : worker léger APScheduler derrière l'interface `Scheduler` (`synoesis/ingest/core/scheduler.py`).
- Conséquence : migration vers Airflow en remplaçant l'implémentation, sans toucher aux connecteurs.

## D02 — Image MinIO communautaire
- Contexte : l'image `minio/minio` n'est plus publiée sur Docker Hub ni quay.io.
- Choix : `pgsty/minio` (build communautaire, inclut `mc`), surchargeable par `MINIO_IMAGE`.
- Conséquence : API S3 identique ; à réévaluer si une autre image de référence s'impose.

## D03 — Google News : liens opaques non résolus
- Contexte : les nouveaux identifiants `news.google.com/rss/articles/...` sont opaques et Google ne renvoie aucune redirection HTTP.
- Choix : décodage de l'ancien format base64 quand c'est possible ; sinon l'URL Google est conservée, l'éditeur est gardé dans les métadonnées.
- Conséquence : la déduplication par URL est plus faible pour ce canal ; MinHash et le titre compensent.

## D04 — `sha256` du RawItem = empreinte de l'objet brut
- Contexte : un flux RSS produit un seul objet brut pour plusieurs items.
- Choix : `sha256` pointe vers l'objet brut (le flux, l'e-mail, la page) ; un `content_hash` distinct sert à la déduplication.
- Conséquence : plusieurs documents peuvent partager le même `raw_ref`, ce qui est voulu (traçabilité vers le brut).

## D05 — Table `quarantine`
- Contexte : expéditeurs non autorisés et confirmations d'inscription doivent être revus à la main.
- Choix : table dédiée `quarantine` (non prévue au schéma d'origine).
- Conséquence : rien n'est ingéré sans validation ; la file est consultable en SQL.

## D06 — API → worker par file Redis
- Contexte : `POST /ingest/run` ne doit pas bloquer l'API ni charger les modèles d'embedding dans l'API.
- Choix : la requête pousse un job Redis (`synoesis:jobs`) consommé par le worker ; suivi via `GET /jobs/{id}`.
- Conséquence : endpoints `/jobs/{id}` et `/documents/countries` (carte) ajoutés au contrat de l'API.

## D07 — Embeddings stockés dans Postgres
- Contexte : Weaviate est une projection reconstructible.
- Choix : les vecteurs sont stockés dans `chunks.embedding` (REAL[]) et poussés vers Weaviate (vecteurs fournis par nous).
- Conséquence : réconciliation et reconstruction sans recalcul ; coût disque accepté.

## D08 — Doublons exacts stockés mais non indexés
- Contexte : il faut garder la trace de chaque reprise sans polluer la recherche.
- Choix : un doublon exact est enregistré avec `duplicate_of`, sans chunks ni projection.
- Conséquence : les compteurs T0 voient les reprises ; la recherche ne les voit pas.

## D09 — Sources en probation exclues de la recherche par défaut
- Contexte : tout le catalogue démarre en `probation`.
- Choix : filtre par défaut statut ∈ {active, degraded} ; option `include_probation` (utilisée par `make demo`) ; `synoesis-ingest activate <id>` pour promouvoir.
- Conséquence : la démo fonctionne dès le premier jour ; en production, promotion explicite.

## D10 — Fournisseur LLM « fake »
- Contexte : démo et tests doivent tourner sans clé Groq.
- Choix : `LLM_PROVIDER=fake` produit une réponse marquée « simulée » qui cite réellement les chunks fournis.
- Conséquence : le pipeline (citations, abstention, traces) est démontrable hors ligne ; la qualité réelle exige `GROQ_API_KEY`.

## D11 — « pourquoi » routé en corrélation
- Contexte : les questions causales exigent une corrélation que la v0.1 ne fait pas.
- Choix : le router les classe `CORRELATION` → réponse honnête « non disponible en v0.1 ».
- Conséquence : moins de réponses, mais aucune causalité inventée.

## D12 — Embedder de hachage pour l'intégration
- Contexte : bge-m3 (~2,3 Go) ralentit les tests.
- Choix : `EMBEDDING_BACKEND=hashing` (256 dimensions, déterministe) dans les tests ; bge-m3 dans le stack.
- Conséquence : les tests valident le câblage, pas la qualité sémantique (reportée dans TODO_FINAL_TESTS).

## D13 — Tokenisation BM25 faible pour le japonais
- Contexte : la tokenisation `word` de Weaviate découpe mal le japonais.
- Choix : on garde le défaut ; le volet vectoriel (bge-m3 multilingue) compense.
- Conséquence : à revoir avec la tokenisation `kagome_ja` si le corpus japonais grossit. Le poids du vecteur passe à `HYBRID_ALPHA=0.75` : à 0,5, BM25 faisait remonter des articles français sans rapport sur des questions dont les réponses sont en anglais (séismes EMSC).

## D14 — GDELT throttle
- Contexte : GDELT renvoie des 429 même avec 5 s d'écart (limite par IP).
- Choix : échec propre du connecteur, nouvel essai au prochain créneau ; passage en `degraded` après 3 échecs.
- Conséquence : la couverture GDELT est irrégulière en v0.1.

## D15 — La migration crée PostGIS et les droits du rôle lecteur
- Contexte : une base créée hors du script d'init (ex. base de test) n'a ni extension ni droits.
- Choix : `0001` exécute `CREATE EXTENSION IF NOT EXISTS postgis` et accorde `SELECT` au rôle lecteur.
- Conséquence : `alembic upgrade head` suffit sur n'importe quelle base vide.

## D16 — Prompt Guard optionnel
- Contexte : le modèle est soumis à acceptation de licence et à un `HF_TOKEN`.
- Choix : chargement s'il est accessible, sinon repli sur les regex avec avertissement au démarrage.
- Conséquence : la détection fonctionne toujours, avec moins de rappel sans le modèle.

## D17 — Commandes CLI supplémentaires
- Contexte : il faut synchroniser le registre et promouvoir des sources.
- Choix : `seed`, `activate`, `reconcile`, `reembed` en plus de `add | test | run | health`.
- Conséquence : aucune.

## D18 — Modèle d'embedding léger sur une machine à mémoire contrainte
- Contexte : avec une VM Docker de 8 Go partagée, le chargement de bge-m3 sur CPU (pic d'environ 4–5 Go) est tué (OOM, code 137).
- Choix : `EMBEDDING_MODEL` reste `BAAI/bge-m3` par défaut ; on peut le remplacer localement par `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384 dimensions).
- Conséquence : changer de modèle exige de ré-encoder les chunks stockés dans Postgres : `synoesis-ingest reembed` le fait par lots, puis recrée la collection Weaviate (dimensions différentes).

## D19 — Modèle chargé à la demande, collecte verrouillée par source
- Contexte : sur une machine saturée, le worker plantait au démarrage quand le modèle d'embedding était indisponible, et une collecte CLI pouvait tourner en même temps que celle du worker.
- Choix : le modèle se charge au premier usage (`EmbedderUnavailableError` explicite, la CLI échoue immédiatement) ; un verrou consultatif Postgres par source empêche deux collectes simultanées.
- Conséquence : le worker reste vivant et réessaie au créneau suivant ; une collecte en double est refusée avec `SourceBusyError`.

## D20 — Graphe servi par Postgres, Neo4j en projection optionnelle
- Contexte : l'architecture plaçait Neo4j au cœur de l'exploration du graphe ; la VM Docker de 8 Go ne supporte pas un service de plus en permanence.
- Choix : la table `relations` (bi-temporelle) est la source de vérité et sert l'API via une interface `GraphRepository` (parcours borné en Python, profondeur ≤ 2, chemin ≤ 3) ; Neo4j (profil `graph`, heap 512 Mo, `mem_limit` 1 Go) est alimenté par l'outbox (`graph.changed`) et choisi par `GRAPH_BACKEND`.
- Conséquence : le graphe fonctionne sans Neo4j ; `synoesis-enrich neo4j-rebuild` reconstruit la projection à l'identique.

## D21 — Lieux résolus par GeoNames, Wikidata réservé aux autres entités
- Contexte : interroger Wikidata pour chaque lieu coûte des requêtes (≤ 1/s) et donne des coordonnées hétérogènes.
- Choix : lieux (`location`, `city`, `country`) géocodés hors ligne par le dump GeoNames chargé dans PostGIS (clé `geo:<geonameid>` ou `country:<ISO2>`) ; Wikidata pour personnes, organisations, groupes armés, plafonné à 600 requêtes par exécution.
- Conséquence : géocodage sans réseau ni clé ; les entités non liées restent locales (`<type>:<nom normalisé>`) et pourront être liées à une exécution ultérieure.

## D22 — Assertions déterministes pour les flux structurés
- Contexte : les enregistrements EMSC, GDACS et EONET sont déjà structurés (lieu, coordonnées, date, magnitude).
- Choix : une assertion est construite par code à partir de ces champs, sans appel LLM, avec la position de la source (précision `point`).
- Conséquence : zéro jeton consommé sur ces flux ; le budget quotidien va aux articles de presse.

## D23 — Repli automatique des sources bloquées
- Contexte : Japan Times et Marianne renvoient 403 même avec un User-Agent identifiable (protection anti-robot, que l'on ne contourne pas) ; TSA expire pendant la poignée de main TLS ; les flux NHK ont changé de domaine.
- Choix : après `DEGRADE_AFTER_FAILURES` (3) échecs, la source passe en `degraded` et bascule sur son `fallback` du registre, sinon sur Google News `site:<domaine>` ; le canal principal est retenté toutes les 24 h, et la source retrouve son statut antérieur dès qu'il répond. Les URL NHK pointent vers `news.web.nhk/n-data/conf/na/rss/`.
- Conséquence : la couverture continue en métadonnées seulement ; l'état (`fallback_active`, échecs) est visible dans la page Sources.

## D24 — GDELT : intervalle global et pause après 429
- Contexte : GDELT répond 429 par adresse IP, même à faible débit.
- Choix : intervalle global `GDELT_MIN_INTERVAL_SECONDS` (≥ 5 s, 6 par défaut), relances exponentielles qui respectent `Retry-After`, puis pause de 15 min persistée dans l'état de la source.
- Conséquence : moins d'appels perdus ; une source GDELT peut sauter un créneau sans passer en échec définitif.

## D25 — Traces locales en JSONL quand Langfuse est absent
- Contexte : Langfuse (profil `observability`) ne tient pas en mémoire sur le poste de développement.
- Choix : si Langfuse n'est pas joignable, un exportateur OpenTelemetry écrit `var/traces/traces.jsonl` (rotation à 20 Mo, 5 fichiers, attributs ressemblant à des secrets retirés) ; la page Administration le lit via `/admin/traces`.
- Conséquence : traces disponibles partout, sans service supplémentaire.

## D26 — Front Next.js, retrait de Streamlit
- Contexte : Streamlit couvrait 4 vues provisoires ; la v0.2 demande un produit complet.
- Choix : front Next.js 16 (App Router, TypeScript strict) qui couvre les 4 vues et en ajoute deux ; `synoesis/ui`, le service `ui` et les dépendances Streamlit/Folium sont retirés. Polices Geist servies localement (paquet `geist`, pas Google Fonts). Sigma.js en v3 (API stable connue) plutôt que la v4 récente.
- Conséquence : `make front` remplace l'ancienne UI ; le client TypeScript est généré depuis l'OpenAPI (`make openapi`).

## D27 — CSP stricte avec 'unsafe-inline' pour les scripts
- Contexte : Next.js injecte des scripts d'amorçage en ligne et MapLibre des styles en ligne ; une CSP à nonce impose un rendu dynamique de chaque page.
- Choix : `default-src 'self'`, réseau limité à l'API et à `tiles.openfreemap.org`, aucun frame ni objet, workers `blob:` (MapLibre, ForceAtlas2) ; `'unsafe-inline'` conservé pour scripts et styles, `'unsafe-eval'` en développement uniquement.
- Conséquence : aucune source tierce de script ; le passage aux nonces est reporté avec le déploiement.

## D28 — Projection `globe` de MapLibre, sans projection interpolée personnalisée
- Contexte : la superposition deck.gl entrelacée n'accepte que les projections `globe` et `mercator`.
- Choix : préréglage `globe` de MapLibre v5, qui bascule seul en Mercator aux forts zooms, avec atmosphère via `setSky`.
- Conséquence : la transition globe → carte se fait à un zoom fixé par MapLibre, pas par nous.

## D29 — Noms de variables d'environnement de la session 2, anciens noms acceptés
- Contexte : la session 2 renomme plusieurs variables (`LLM_MODEL_LIGHT`, `LLM_MODEL_HEAVY`, `IMAP_APP_PASSWORD`, `OPENAI_COMPATIBLE_BASE_URL`, `GDELT_MIN_INTERVAL_SECONDS`).
- Choix : les nouveaux noms sont ceux de `.env.example` ; les anciens restent acceptés comme alias.
- Conséquence : un `.env` de la session 1 continue de fonctionner.

## D30 — TTFT mesuré dans le navigateur, consigné dans le journal d'audit
- Contexte : le TTFT côté serveur ignore le réseau et le rendu.
- Choix : le front envoie `POST /admin/client-timing` après chaque question ; la valeur est stockée dans `audit_log` (`qa.client_timing`) et la médiane apparaît dans `/admin/llm-usage`.
- Conséquence : pas de nouvelle table ; aucune donnée personnelle n'est envoyée.

## D31 — OpenTelemetry 1.43 et précision des modèles locaux
- Contexte : transformers 5.22 (imposé par GLiNER) embarque un fichier protobuf généré en 7.36, incompatible avec protobuf 6 exigé par OpenTelemetry 1.39 : le tokenizer mDeBERTa ne se chargeait pas. Par ailleurs, GLiNER et le NLI pèsent chacun ~1,1 Go en float32, au-delà de la mémoire libre de l'hôte.
- Choix : versions figées OpenTelemetry 1.43.0 / conventions 0.64b0 (premières à accepter protobuf 7) et protobuf ≥ 7.36 ; `NER_DTYPE` : float32 par défaut, bfloat16 en option pour GLiNER et le NLI.
- Conséquence : mêmes attributs `gen_ai.*`. Mesuré sur ce CPU : float32 0,56 s/doc pour GLiNER contre 0,90 s en bfloat16 (pas d'instructions bf16 natives), mais bfloat16 divise la mémoire par deux (~560 Mo) : à réserver aux hôtes à court de RAM.

## D32 — MiniLM conservé au lieu de bge-m3
- Contexte : bge-m3 (568 M paramètres) pèse 2,3 Go en float32 et 1,1 Go en bfloat16 ; mesuré au début de la session 3, l'hôte n'avait que 1,0 Go de RAM libre (15,7 Go au total, dont 3,4 Go compressés et 3,0 Go pris par la VM WSL), alors que GLiNER (~1,1 Go), le NLI (~1,1 Go) et l'API doivent cohabiter.
- Choix : `paraphrase-multilingual-MiniLM-L12-v2` (118 M paramètres, 0,47 Go) reste le modèle d'embeddings ; `synoesis-ingest reembed --max-minutes` est prêt pour basculer dès que la mémoire le permet.
- Conséquence : rappel sémantique inférieur à bge-m3 sur le japonais et les requêtes longues ; la recherche hybride (BM25 à 25 %) compense en partie. Bascule = une variable et une commande.

## D33 — Secrets locaux et dépôt git
- Contexte : `.env` reprenait les valeurs « change-me » de `.env.example` ; deux sessions sans commit.
- Choix : mots de passe Postgres (propriétaire et lecteur) changés par `ALTER ROLE` et secrets Langfuse/ClickHouse/Grafana générés ; mot de passe MinIO conservé (rotation risquée sur un volume existant, ports liés à 127.0.0.1). Travail sur la branche `synoesis`, sans push.
- Conséquence : aucun secret suivi par git (vérifié par recherche des valeurs de `.env` dans les fichiers suivis) ; `CONTACT_EMAIL` reste un exemple tant que l'utilisateur ne choisit pas une adresse publique.

## D34 — Purge du LLM simulé et provenance
- Contexte : 467 assertions et toutes les relations et contradictions qui en dérivent venaient du fournisseur `fake`.
- Choix : colonnes `extractor`, `model`, `prompt_version` sur `claims` et `relations` ; `synoesis purge-fake` (après `synoesis backup`) supprime assertions, événements, contradictions et relations, puis l'enrichissement les recalcule avec Groq. Entités et mentions (GLiNER) sont conservées. `LLM_PROVIDER=fake` est refusé hors base dont le nom contient « test ».
- Conséquence : événements et graphe repartent de zéro, au rythme du budget Groq quotidien.

## D35 — Cause du repli Google News « non déclenché »
- Contexte : 4 sources affichaient 5 à 8 échecs sans repli actif.
- Choix : diagnostic : ces échecs venaient du worker v0.1 conteneurisé (image antérieure au code de repli), arrêté depuis ; aucun ordonnanceur n'avait relancé la collecte. Le worker tourne désormais nativement (`make worker`) et un test couvre 3 échecs → repli → collecte.
- Conséquence : au premier passage, Japan Times et Marianne sont servis par Google News `site:` et TSA et GDELT ont retrouvé leur canal principal.

## D36 — Activité inhabituelle par surprise de Poisson
- Contexte : le ratio « ×35 » de la v0.2 explosait sur un historique de quelques heures.
- Choix : comptes d'événements par pays dans la fenêtre comparés au taux de base des 28 jours précédents (lissé de +0,5), probabilité P(X ≥ k) ; « inhabituel » si 1 − p ≥ 0,99 et au moins 3 événements ; moins de 7 jours d'historique → badge « historique insuffisant ».
- Conséquence : tant que la collecte a moins de 7 jours, aucune zone n'est signalée comme inhabituelle : c'est voulu.

## D37 — Débit Groq piloté par les en-têtes
- Contexte : le SDK ne réessaie qu'après un 429.
- Choix : un hook httpx lit `x-ratelimit-remaining/reset-{requests,tokens}` ; avant chaque appel, attente jusqu'à la réinitialisation si le reste ne couvre pas l'appel (au plus 90 s) ; le 429 reste géré par le SDK avec `Retry-After`. Le compteur par agent est le champ `purpose` de `llm_usage`.
- Conséquence : moins de 429 ; débit d'extraction limité par les quotas Groq plutôt que par les erreurs.

## D38 — ReliefWeb et newsletters : changements de canal
- Contexte : l'API ReliefWeb exige un appname approuvé (inaccessible à un développeur indépendant) et ses flux RSS publics répondent « 406 Blocked due to bot activity » à tout client automatisé ; l'IMAP Gmail demande une boîte dédiée jamais créée.
- Choix : API ReliefWeb désactivée (`disabled_by_decision`) ; flux RSS déclarés mais désactivés (`blocked_by_publisher`, aucun contournement) ; contenu ReliefWeb collecté par Google News `site:reliefweb.int` (global + 13 pays des watchlists). Newsletters : RSS natif d'abord (13 sur 15), Kill the Newsletter pour Reuters Daily Briefing et The Japan Times (formulaire reproduit avec son en-tête `CSRF-Protection`, adresses et flux dans `newsletters.local.yaml`, ignoré par git). IMAP gardé dans le code, désactivé.
- Conséquence : les deux inscriptions KTN sont manuelles (captcha chez Reuters, 403 chez Japan Times) et listées dans `var/local_setup.md` ; les e-mails de confirmation et administratifs vont en quarantaine, jamais à l'index.

## D39 — Investigations T2 : exécution et vérification
- Contexte : l'architecture prévoit un superviseur et des workers ; la machine (2 cœurs, ~1 Go de RAM libre) ne supporte pas plusieurs investigations simultanées avec le modèle NLI chargé.
- Choix : une investigation à la fois (429 sinon), exécutée dans un fil de l'API ; chaque étape est ajoutée à `investigations.steps` (JSONB) et le flux SSE relit la base, ce qui rend toute investigation rejouable (`replay_delay_ms`) ; une investigation « running » dont le fil a disparu passe en `interrupted`. Le vérificateur utilise le modèle léger par défaut (le rédacteur utilise le lourd) ; T1 passe par le vérificateur en mode léger (NLI seul, juge absent → `weak`).
- Conséquence : pas de file d'attente ni de reprise après redémarrage ; `T2_MAX_*` et `VERIFIER_MODEL_TIER` règlent budgets et modèle du critique.

## D40 — Postgres : journaux hors du tube Docker, tâches longues reprenables
- Contexte : VM Docker à 8 Go presque sans swap libre (~265 Mo sur 4 Go) avec les autres piles de l'utilisateur ; des processus serveur Postgres sont morts sur SIGPIPE puis sur « connection to client lost » (code 2), forçant un redémarrage complet et une récupération de plusieurs minutes.
- Choix : `logging_collector=on` (journaux dans le volume, plus dans le tube de logs Docker), `log_checkpoints=off` ; `synoesis-enrich run` reprend après une perte de connexion (5 essais, 60 s), sans retraitement grâce aux empreintes d'étape.
- Conséquence : les journaux Postgres se lisent avec `docker compose exec postgres ls /var/lib/postgresql/data/log` ; la cause profonde (mémoire de la VM partagée) reste à traiter par l'utilisateur (voir `var/local_setup.md`).

## D41 — UCDP GED : HDX bloqué, archives publiques CC-BY
- Contexte : `ucdp.uu.se` expire depuis cette machine ; l'API HDX répond `406 Blocked due to bot activity`. Aucun contournement du blocage.
- Choix : tenter HDX, puis l'archive officielle, puis des copies publiques CC-BY 4.0 du ZIP GED (même fichier, citation UCDP). Filtrer les 7 pays des watchlists et stocker un Parquet unique dans MinIO.
- Conséquence : le Forecast Engine a un historique UCDP réel ; la provenance (miroir public) est journalisée, pas présentée comme un téléchargement HDX.

## D42 — Front sur localhost, pas sur 127.0.0.1:3000
- Contexte : `qa-frontend` publie déjà `127.0.0.1:3000`. Next.js de SYNOESIS écoute en IPv6 sur le même port.
- Choix : ne pas arrêter le conteneur QA. Ouvrir le front SYNOESIS via `http://localhost:3000`.
- Conséquence : `http://127.0.0.1:3000` affiche QA Agent RAG ; le CORS de l'API autorise les deux origines.

## D44 — Front SYNOESIS sur le port 3200
- Contexte : partager le port 3000 avec `qa-frontend` faisait ouvrir la mauvaise interface, et `localhost` / `127.0.0.1` ne montraient pas la même application.
- Choix : Next.js écoute sur `127.0.0.1:3200`. Le CORS et `APP_PUBLIC_URL` suivent. Le healthcheck Grafana interne (port 3000 du conteneur) n'est pas modifié.
- Conséquence : l'interface est http://127.0.0.1:3200. Le port 3000 reste à l'autre projet.

## D43 — Prévision du jour en climatologie quand UCDP est en retard
- Contexte : le GED s'arrête des semaines avant la date d'émission. Le backtest désigne souvent Poisson ou négative binomiale, mais ces modèles dépendent des semaines récentes.
- Choix : si les données ont plus de deux horizons de retard, la prévision live est la climatologie, avec une note dans `details.note`. Le backtest reste stocké pour les scores.
- Conséquence : l'écran Prospective affiche la climatologie et la note, et les scores Brier des quatre modèles à côté.

## D45 — Investigations T2 : alias de preuves et juge pour les preuves structurées
- Contexte : l'investigation Mali/Niger du 13 décembre avait une fidélité 0. Le rédacteur avait recopié un UUID de preuve en mélangeant deux identifiants, et le NLI rejetait d'office des assertions appuyées sur des relations de graphe (texte trop bref pour un score d'implication).
- Choix : les preuves sont présentées au modèle sous des alias courts (E1, E2…) que le code retraduit en identifiants réels ; un identifiant inconnu reste visible du vérificateur, qui le rejette. Pour une preuve structurée (relation, événement, prévision, signal), un score NLI bas renvoie au juge LLM au lieu de conclure `unsupported` ; pour un extrait de document, le rejet par NLI reste immédiat.
- Conséquence : même question rejouée le 23 décembre : 4 assertions gardées sur 5 (1 soutenue, 3 faibles), l'assertion déformée est retirée ; un peu plus d'appels au juge (vérificateur ~3,6 k jetons).

## D46 — robots.txt respecté par défaut, y compris pour les flux
- Contexte : sur 63 flux vérifiés le 24 décembre, 17 sont interdits par le robots.txt de l'éditeur : Google News (15 requêtes, dont les flux ReliefWeb de repli), Ouest-France et TSA Algérie.
- Choix : le refus vaut pour les flux RSS et n'active pas le canal de repli. `ROBOTS_ENFORCE_FEEDS=false` rétablit l'ancien comportement.
- Conséquence : ces sources ne collectent plus tant que le réglage reste à `true`, et aucun repli par Google News n'est possible (Japan Times, Marianne en cas de panne de leur flux direct) ; ReliefWeb passe par son API officielle dès que `RELIEFWEB_APPNAME` est approuvé.

## D47 — Cotation de l'Amirauté : note calculée, note du registre
- Contexte : au 24 décembre, une seule source sur 54 (franceinfo, C) a assez d'historique pour recevoir une note calculée.
- Choix : la note calculée reste F sous `RELIABILITY_MIN_CLAIMS` affirmations. La cotation affichée utilise alors la lettre du registre, choisie à la main ; la page Sources montre les deux.
- Conséquence : la lettre d'une pastille « B2 » peut venir du registre. Le chiffre est toujours calculé.

## D48 — Seuils NLI inchangés (0,70)
- Contexte : la calibration propose 0,95 / 0,55 pour l'arabe (F1 0,763 → 0,905), sur 12 paires.
- Choix : ne pas l'adopter. En validation croisée sur deux moitiés, le gain est nul (0,744 contre 0,744).
- Conséquence : `NLI_THRESHOLDS` est vide. Relancer `python -m synoesis.eval calibrate` quand des paires arabes seront validées à la main.

## D49 — VIEWS à côté, comparé par le score de Brier
- Contexte : VIEWS donne la probabilité d'au moins 25 morts par mois, SYNOESIS celle d'un nombre d'événements sur quelques jours.
- Choix : tables séparées, aucun mélange, et aucune soustraction des probabilités. L'écart porte sur le Brier moyen de chaque système, sur ses propres questions vérifiées.
- Conséquence : l'écart reste vide tant que les deux systèmes n'ont pas de prévision vérifiée.

## D50 — Tâches immédiates du planificateur
- Contexte : `next_run_time=None` ajoute la tâche en pause dans APScheduler. Alertes, prévisions, outbox et réconciliation ne partaient donc jamais seules.
- Choix : une tâche immédiate part à l'heure courante. Le digest d'alertes attend 24 h après un démarrage, pour ne pas renvoyer une notification à chaque relance.
- Conséquence : après mise à jour, le worker déclenche réellement ces cycles, y compris les notifications ntfy.

## D51 — Reranker toujours désactivé, malgré un meilleur classement
- Contexte : sur 42 questions, `bge-reranker-v2-m3` fait passer le nDCG@8 de 0,848 à 0,957 (arabe 0,77 → 0,933) et le rappel@8 de 0,952 à 1. La latence médiane passe de 0,13 s à 26,8 s, sans GPU et sur une machine chargée.
- Choix : `RERANK_ENABLED=false`. Le cache froid, qui l'exige, reste donc inactif.
- Conséquence : mesures sous l'étiquette `v0.3-rerank`. À réévaluer avec un GPU, un reranker plus petit, ou moins de candidats.

## D52 — Un refus du fournisseur LLM ne marque plus un document comme traité
- Contexte : quota épuisé ou circuit ouvert, l'extraction était enregistrée comme « rejetée » et le document n'était jamais repris. Le 12 décembre, 1 564 documents ont été perdus ainsi.
- Choix : `ProviderUnavailable` laisse le document en attente ; seule une réponse mal formée (`InvalidOutput`) compte comme un rejet. Les 1 564 anciennes marques ne sont pas effacées automatiquement.
- Conséquence : pour les reprendre, supprimer de `processing_steps` les lignes `step = 'claims'` dont `detail->>'rejected'` commence par `groq:`. À 100 requêtes par jour chez Groq (`gpt-oss-20b`), les documents récents passent d'abord.

## D53 — Arrêts de Postgres : `init: true` et sauvegarde quotidienne
- Contexte : sous Docker, un processus orphelin recueilli par le PID 1 de Postgres le fait croire à la chute d'un de ses fils, et le serveur entier redémarre.
- Choix : `init: true` sur le service, sauvegarde quotidienne par le worker (`BACKUP_INTERVAL_S`), sept copies gardées dans `var/backups`.
- Conséquence : les sauvegardes sont sur la même machine que la base. Une copie ailleurs reste à la charge de l'utilisateur.

## D54 — File du LLM : priorités, réserves, et tour de rôle entre langues
- Contexte : 100 requêtes par jour et par modèle chez Groq, contre plusieurs centaines de documents collectés. L'ordre « récent puis fiable » laissait l'arabe sans aucune affirmation.
- Choix : cinq priorités, une réserve de quota par priorité (`LLM_RESERVES`), des appels groupés pour les documents courts. À priorité égale, les langues passent chacune leur tour.
- Conséquence : le retard de 1 564 documents se résorbe avec ce que les nouveautés laissent. Le tour de rôle vaut aussi pour des langues peu utiles à l'analyste, comme le japonais.

## D55 — Un site qui refuse est remplacé, jamais contourné
- Contexte : plusieurs médias du Maghreb et du Moyen-Orient refusent par robots.txt ou répondent 403. Wikidata et Wikipedia répondent 403 à un robot sans adresse de contact.
- Choix : ni agrégateur, ni autre User-Agent, ni cache tiers. L'adresse de contact n'est envoyée que si l'utilisateur a rempli `CONTACT_EMAIL` ; les outils lancés pour le développement la laissent vide.
- Conséquence : le rapport v0.5 liste les sources écartées. Les noms arabes des pays et des villes viennent de GeoNames.

## D56 — Contrôle d'une source : un fait cité ou rien
- Contexte : la couverture se compare par groupe de propriété ; un modèle de langue donnerait une étiquette sans preuve.
- Choix : les fiches ne reprennent que des faits publiés (State Media Monitor, Médias français du Monde diplomatique, page du Scott Trust), avec leur adresse. Aucun média n'est « partisan » par défaut. L'analyste corrige une fiche en indiquant où il l'a lu ; l'ancienne valeur reste dans l'historique.
- Conséquence : la majorité des sources est « non renseigné ». Ce groupe n'entre pas dans le test des angles morts.

## D57 — Taxonomie : catégories proches de PLOVER, étiquettes de l'analyste partagées
- Contexte : la moitié des événements tombait dans « Autre ». Les étiquettes du banc datent de l'ancienne taxonomie.
- Choix : ajout de `justice`, `accident` et `culture`, correspondance PLOVER et ACLED affichée. Un classifieur local décide au-dessus de `CLASSIFIER_THRESHOLD`, le modèle de langue en dessous. Une décision de l'analyste sert soit à l'entraînement, soit au banc, selon l'empreinte du texte, jamais aux deux. Sur les anciennes étiquettes, une nouvelle catégorie est lue comme son équivalent v0.4.
- Conséquence : le classifieur apprend d'étiquettes du modèle de langue. Son exactitude mesure l'accord avec ce modèle tant que l'analyste n'a pas validé d'événements.

## D58 — Phrases libres, contradicteur et hypothèses rivales
- Contexte : la synthèse rédigée pouvait dire plus que les affirmations vérifiées, et rien ne cherchait à contredire la première lecture.
- Choix : chaque phrase est rattachée à une affirmation soutenue, sinon marquée « non vérifiée » ou retirée. Le contradicteur et l'agent des hypothèses sont ajoutés au plan par le code, avec des outils fixés. Le NLI peut neutraliser une case de la matrice, jamais la renforcer. L'hypothèse la mieux classée est celle qui a le moins d'incohérences.
- Conséquence : le rang d'une hypothèse n'est pas une probabilité et l'écran le dit. Une investigation coûte un à deux appels de plus.

## D59 — Exports : python-docx et fpdf2, police DejaVu Sans
- Contexte : il fallait des fichiers Word et PDF, arabe compris, sans service extérieur ni navigateur embarqué.
- Choix : `python-docx`, `fpdf2` et `uharfbuzz` (écriture arabe), police libre DejaVu Sans incluse dans le dépôt. Un export repasse par le contrôle des affirmations ; un document ancien est contrôlé au moment de l'export.
- Conséquence : le PDF est sobre, sans carte ni graphique. Les textes en japonais ou en chinois ne sont pas couverts par la police du PDF ; le DOCX n'a pas cette limite.

## D60 — Couverture : seuils avant de parler d'angle mort
- Contexte : avec trois articles, l'absence d'un groupe ne prouve rien.
- Choix : test binomial contre la part habituelle du groupe sur 30 jours, corrigé du nombre de groupes, à partir de 8 documents et de 50 documents de référence. L'alignement des affirmations demande une implication dans le NLI, et une contradiction bloque la fusion.
- Conséquence : la plupart des événements actuels sont trop peu couverts pour un verdict, et l'écran l'écrit. Un message de réseau social ne compte jamais comme une origine indépendante.

## D61 — Telegram par la page publique ; telethon préparé, non activé
- Contexte : l'API de Telegram exige un compte, et `t.me/s/` publie un aperçu des canaux publics.
- Choix : lecture de cet aperçu seulement. `TELEGRAM_API_ID` et `TELEGRAM_API_HASH` sont prévus, mais le mode telethon refuse de démarrer : il demande une session ouverte par l'utilisateur.
- Conséquence : seuls les canaux avec aperçu sont lus, et seulement leurs derniers messages.

## D62 — Newsletters IMAP : une source par expéditeur (remplace D38)
- Contexte : D38 gardait les newsletters fermées, même avec un compte.
- Choix : chaque expéditeur est une source, désactivée avec le motif « clé absente » tant que `IMAP_USER` et `IMAP_APP_PASSWORD` sont vides, active dès qu'ils sont remplis.
- Conséquence : l'inscription aux newsletters reste manuelle, avec l'adresse dédiée.

## D63 — Carte : ce que montrent les traînées et l'éventail
- Contexte : les positions stockées pour les trajectoires n'ont pas d'heure exposée, et une prévision ne porte que sur son échéance.
- Choix : la traînée suit l'ordre des positions observées, sans vitesse. L'éventail relie l'émission à la distribution de l'échéance, sans courbe intermédiaire.
- Conséquence : les deux légendes le précisent. Les animations s'arrêtent dans un onglet caché et avec `prefers-reduced-motion`.

## D64 — Un relevé de base de données est un événement, et un éditeur ne se confirme pas
- Contexte : les relevés UCDP passaient par le modèle de langue (172 documents), puis fusionnaient entre eux. Quatre combats distincts donnaient un événement « corroboré par 2 origines ».
- Choix : UCDP, USGS, EMSC, GDACS et EONET donnent un événement par relevé, sans appel au modèle, avec la catégorie du jeu de données. Le nombre d'origines indépendantes ne dépasse jamais le nombre d'éditeurs. Deux magnitudes d'un même séisme ne sont pas une contradiction. `synoesis rebuild-records` a reconstruit ces événements.
- Conséquence : le Mali passe de 2 à une centaine d'événements sur 90 jours. Quelques événements perdent la mention « corroboré ».

## D65 — Pays d'un événement
- Contexte : 169 événements sur 290 n'avaient aucun pays. La table des pays en comptait 90, et les relevés avec coordonnées ne donnaient pas de pays.
- Choix : table complétée avec les noms Unicode CLDR (anglais, français, arabe, japonais). Des coordonnées prennent le pays de la ville la plus proche, à 100 km au plus, d'abord dans le pays nommé par le relevé. Une affirmation sans lieu prend le pays qu'elle nomme s'il est seul.
- Conséquence : les événements en mer et les textes sans pays restent sans pays. « US » n'est lu qu'en capitales, pour ne pas confondre avec le pronom anglais.

## D66 — Investigations : sources en probation, note des événements, étapes par pays
- Contexte : une comparaison Mali / Burkina Faso ne lisait aucun document, car les sources locales sont en probation. Les événements étaient notés F, faute de source, et les deux étapes lisaient les mêmes événements.
- Choix : une étape documentaire sans résultat relit avec les sources en probation, chacune gardant sa note. Un événement prend la note de la plus fiable de ses sources. Une étape qui nomme un seul pays du filtre ne lit que ce pays. Une matrice d'hypothèses mal formée garde ses cases valides, les autres restent « non lues ». Plusieurs relevés d'un même éditeur comptent pour une seule origine dans la confiance d'une affirmation. Une hypothèse dont toutes les lectures sont neutres n'a pas de rang.
- Conséquence : une investigation peut citer une source en probation, avec une confiance réduite par sa note. Le modèle ne peut que restreindre les pays choisis par le routeur.

## D67 — Traduction locale : un modèle par langue, choisi sur FLORES
- Contexte : 417 traductions attendaient le modèle de langue, donc son quota. Les nouvelles sources écrivent dans douze langues.
- Choix : traduction sur le processeur (CTranslate2, int8), un modèle en mémoire à la fois. Opus-MT par défaut, NLLB pour le coréen (+7 chrF++) et le vietnamien (+7,5), FuguMT pour le japonais car Opus-MT inventait des phrases sur les titres. Le français passe par l'anglais : le pivot dépasse les modèles directs mesurés. Le code compare les nombres et les noms des deux textes ; en cas d'écart, la traduction est « à vérifier » et l'original est utilisé.
- Conséquence : la file de traduction ne dépend plus de Groq. NLLB est réservé à un usage non commercial : une exploitation commerciale demanderait de le remplacer par Opus-MT. Une traduction ne relève jamais une confiance.

## D68 — Recherche : MiniLM gardé, reclassement léger ajouté
- Contexte : la recherche avait perdu en v0.5 (nDCG de 0,848 à 0,788), surtout en arabe.
- Choix : `multilingual-e5-small` et une racinisation légère de l'arabe ont été mesurés puis écartés, sans gain. Un petit modèle de reclassement (41 Mo de plus) relit les 20 premiers passages. La part des vecteurs dépend de la langue de la question.
- Conséquence : une question lit aussi les traductions des articles, et la fiche renvoie toujours au texte d'origine.

## D69 — Affirmations extraites par règles
- Contexte : 1 588 documents attendaient le modèle de langue et n'avaient aucune affirmation.
- Choix : une phrase est retenue mot pour mot si elle contient un déclencheur d'événement et une entité ou un pays. Statut `reported_claim` seulement, méthode `extractive-v1`. Une légende de photo est écartée ; une remarque générale (économie, énergie, santé, défense) n'est retenue que si elle est le titre, porte un chiffre ou cite quelqu'un. Le modèle de langue ne lit plus que les documents prioritaires.
- Conséquence : la catégorie vient d'un mot et se trompe plus souvent que le modèle. L'écart est mesuré par la suite `extractive`.

## D70 — Modèles de langue : examen d'entrée et investigation en file
- Contexte : le quota d'un seul modèle arrêtait tout.
- Choix : un modèle n'entre dans la rotation d'une tâche qu'après un petit examen de cette tâche (`synoesis.eval gate`). Une investigation estime ses appels avant de partir ; si le quota manque, elle attend, l'écran affiche une heure de départ estimée, et elle reprend à l'étape suivante.
- Conséquence : gpt-oss-20b est écarté de l'extraction (réponses refusées), allam-2-7b de tout.

## D71 — Une entité par acteur
- Contexte : JNIM existait sous plusieurs noms, et UCDP, un jeu de données, était relié à un parti politique.
- Choix : liste d'identités vérifiées à la main, puis même nom complet et même type. Les jeux de données et les noms communs ne sont plus des acteurs. Chaque fusion garde ce qu'elle a déplacé et s'annule. Une fusion annulée par une personne n'est pas refaite par la machine.
- Conséquence : deux personnes homonymes seraient réunies ; la séparation manuelle existe pour ce cas.

## D72 — Événements en mer
- Contexte : un événement au large n'avait pas de pays, ou recevait celui de la ville la plus proche.
- Choix : les zones marines de Natural Earth donnent le nom de la mer, avec « au large de » le pays le plus proche à 370 km au plus. Le champ pays reste vide.
- Conséquence : ces événements ne comptent dans aucun pays, et l'écran le dit.

## D73 — Annotation : jeu de test figé
- Contexte : les étiquettes du banc étaient proposées par une machine, et la mise au point se faisait sur les mêmes exemples.
- Choix : écran d'annotation, une touche par réponse. Chaque suite sépare mise au point et test ; l'empreinte du jeu de test est enregistrée, et le banc dit s'il a changé. Les chiffres sont donnés à part pour les étiquettes validées. Une nouvelle réponse humaine change l'étiquette, pas la composition du jeu.
- Conséquence : tant que personne n'a validé, un score mesure l'accord avec des étiquettes proposées.

## D74 — Diversification des sources
- Contexte : l'anglais, le français et l'arabe faisaient 96 % du registre. L'arabe ne devait plus grandir.
- Choix : 64 sources d'Asie, d'Europe et de Russie, douze documents par collecte, en probation. Un éditeur sans fait publié sur son contrôle reste « non renseigné ». Les sources arabes redondantes (même pays, même type d'éditeur, moins d'apport que trois autres, ou canal Telegram d'un média déjà suivi) sont proposées à la pause, jamais arrêtées sans clic.
- Conséquence : aucune langue ne dépasse un tiers des sources. Les sites qui refusent (robots.txt, 403, 429) sont listés dans le rapport et remplacés.

## D75 — Prévision mensuelle apprise
- Contexte : VIEWS publie une probabilité d'au moins 25 morts par mois ; nos questions portaient sur autre chose, donc rien n'était comparable.
- Choix : même question que VIEWS. LightGBM (Tweedie) sur les données UCDP depuis 1989, combiné aux quatre modèles existants, poids appris sur le passé, calibration isotonique et intervalles conformes. Chaque mois testé n'est vu par aucun modèle. L'ensemble n'est émis pour un pays et un horizon que s'il bat la climatologie sur le Brier et le CRPS ; sinon la climatologie est émise, et l'écran le dit. Shape Finder a été testé et écarté : il n'améliore pas l'ensemble.
- Conséquence : les prévisions émises ne changent plus. Le score contre VIEWS se remplira quand UCDP publiera les mois concernés.

## D76 — Signaux faibles
- Contexte : une nouveauté dans la collecte n'est pas une nouveauté dans le monde.
- Choix : il faut au moins trois documents de deux sources, et 21 jours d'historique. Une source ajoutée pendant la fenêtre est ignorée, sinon chacun de ses sujets paraîtrait nouveau. Seul l'analyste confirme ou écarte. La précision se calcule sur ce qu'il a trié.
- Conséquence : les 64 nouvelles sources ne donnent de signal qu'après une semaine.

## D77 — Récits et publications presque identiques
- Contexte : des textes proches s'expliquent d'abord par une dépêche commune.
- Choix : un récit demande trois sources et deux origines. Les publications presque identiques demandent trois comptes en six heures. L'avertissement accompagne chaque affichage et la réponse de l'API. Le titre neutre écrit par le modèle est refusé s'il contient un nombre absent des affirmations.
- Conséquence : aucun compte n'est désigné comme responsable.

## D78 — Carte des médias
- Contexte : une carte de médias se lit vite comme une carte politique.
- Choix : la position vient des sujets et des angles (six cadres, d'après Semetko et Valkenburg), sur 30 jours, à partir de 20 sources de 15 documents. Le ton par acteur est affiché à côté et n'entre pas dans la position : il manque pour beaucoup de sources, et une valeur manquante ne doit pas devenir une position. Les groupes comparés viennent du registre.
- Conséquence : les axes n'ont pas de nom. Les angles sont mesurés par proximité de sens, sans jeu validé : ils sont indicatifs.

## D79 — Serveur MCP : lecture seule, par l'API locale
- Contexte : un autre assistant doit pouvoir interroger la base sans pouvoir la modifier.
- Choix : six outils qui ne font que des requêtes GET vers l'API locale. Écoute sur 127.0.0.1, jeton obligatoire de 24 caractères ou plus, 30 appels par minute, chaque appel dans le journal d'audit, refus compris. Sans `MCP_TOKEN`, le serveur ne démarre pas.
- Conséquence : le serveur ne charge aucun modèle, mais l'API doit tourner.

## D80 — Sentinel : une mesure, pas une confirmation
- Contexte : une image satellite est vite prise pour une preuve.
- Choix : le connecteur demande un indice de brûlure sur un carré de 2 km, avant et après, seulement pour un événement grave, situé à un point précis et rapporté par deux origines. Le résultat entre dans les signaux à trier. Un nuage donne une valeur absente, jamais zéro. Chaque demande est comptée avant d'être envoyée, 200 par mois.
- Conséquence : désactivé tant que les identifiants Copernicus manquent ; testé sur réponses enregistrées.

## D81 — Polices du PDF
- Contexte : les textes chinois, japonais et coréens manquaient dans les PDF (D59).
- Choix : Noto Sans SC et KR (licence OFL), réduites aux caractères courants, 8 Mo à elles deux. Elles ne sont chargées que si le document en a besoin.
- Conséquence : un caractère chinois très rare est signalé par […].

## D82 — Contradictions : le modèle NLI ne juge plus que des phrases presque identiques
- Contexte : le 25/12/2026, le NLI avait signalé 68 contradictions « de sens » sur des articles réels. Relues, aucune n'en était une : deux articles sur le même événement disent souvent des choses différentes sans se contredire. Le banc, fait de phrases courtes et symétriques, ne le montrait pas.
- Choix : similarité d'au moins 0,92 (les fausses alertes montaient à 0,91), lecture dans les deux sens et note la plus basse, traduction fiable obligatoire entre deux langues. Les 68 lignes ont été retirées (copie dans `var/nli_contradictions_removed.jsonl`), les compteurs recalculés.
- Mesure : avec cette règle, aucune des 68 paires relues n'est plus signalée ; la précision de 70 % demandée n'est donc pas démontrée. L'option est désactivée par défaut (`CONTRADICTION_NLI_ENABLED=false`, expérimentale).
- Conséquence : les écarts de nombre, de date, de lieu, de rôle et de négation restent trouvés par les règles. Une opposition de sens dite avec des mots très différents n'est plus détectée.

## D83 — Précision de l'extraction par règles : deux jeux neufs
- Contexte : les règles avaient été réglées sur leur propre échantillon (81 %).
- Choix : 87 phrases neuves, en quatorze langues, étiquetées sans que les règles les aient vues : 52 correctes (60 %), 77 sont bien des événements (89 %). C'est le chiffre à retenir. Ces phrases sont ensuite devenues le jeu de réglage.
- Causes : 25 mauvaises catégories sur 35 erreurs (le premier mot trouvé décidait seul), des mots ambigus, des rappels historiques. Corrections (`extractive-v2`) : le classifieur local tranche quand il est sûr et écarte la phrase quand il ne voit pas le sujet ; mots ambigus précisés ; une phrase datée d'il y a plus d'un an n'est pas un événement du jour.
- Mesure : 80 nouvelles phrases jamais vues, 61 correctes (76 %), 70 sont des événements (88 %). Ce jeu est figé.
- Conséquence : la catégorie d'une affirmation extraite par règles reste à prendre avec prudence ; le modèle relit les documents prioritaires.

## D84 — File du modèle : documents prioritaires seulement
- Choix : les 1 462 tâches d'arriéré déjà lues par les règles sont closes. L'étape des entités prend au plus la moitié du temps d'une passe : sur une machine lente, elle privait les règles de leur tour.

## D85 — Bluesky : lecture au fil de l'eau
- Contexte : une heure de Bluesky représente environ 270 000 messages, rejoués en 40 secondes ; la connexion tombait quand la machine répondait trop tard.
- Choix : chaque message est filtré à l'arrivée, rien n'est gardé en mémoire ; la reprise part de la dernière collecte, deux heures au plus ; une coupure garde ce qui a été reçu.

## D86 — Incident Docker du 25/12/2026 et tâches lourdes
- Contexte : vers 18 h 30, le moteur Docker a cessé de répondre ; une traduction est restée bloquée sur la base pendant près de sept heures. Le journal du noyau montre des processus Celery tués dans des conteneurs arrivés à leur propre limite ; Synoesis n'utilise pas Celery. Cause probable, non prouvée : mémoire saturée par l'addition des conteneurs, des modèles lancés sur Windows et de plusieurs programmes simultanés.
- Choix : un verrou de fichier commun au worker, à la ligne de commande et aux benchs (`core/heavy.py`) : une seule tâche lourde sur la machine, les autres attendent. Le système libère le verrou si un programme meurt. Le pic de mémoire de chaque tâche est noté dans `var/heavy.jsonl`. Le modèle de traduction est déchargé après chaque lot. Limites des conteneurs abaissées : Postgres 768 Mo, Weaviate 768, MinIO 384, Redis 128, front 384.
- Conséquence : une tâche peut attendre longtemps son tour. L'API charge ses propres modèles à la première recherche et n'est pas soumise au verrou.

## D87 — Langues nouvelles : version lue par chaque étape
- Mesure sur 66 titres (six environ par langue, non validés) : la langue est reconnue à 95 % ; la catégorie est juste à 71 % sur l'original et à 67 % sur la traduction anglaise. L'original fait mieux ou aussi bien partout, sauf en allemand (67 contre 83 %) et en coréen (17 contre 50 %).
- Choix : la classification lit l'original. L'échantillon est trop petit pour basculer l'allemand et le coréen ; c'est la première chose à revoir quand des titres validés existeront. La lecture en français et la recherche utilisent la traduction.

## D88 — Modèles locaux : un service commun, en ONNX 8 bits
- Contexte : l'API, le worker et chaque commande chargeaient leur propre copie des modèles. Une investigation montait à 3 180 Mo.
- Choix : un service (`synoesis/models/server.py`, 127.0.0.1:28010) sert les vecteurs, le reclassement, le vérificateur, les entités et le détecteur d'injections. Les modèles sont convertis ici depuis leurs poids publiés (`ops models`), le moins utilisé est libéré au-delà de 1 000 Mo. La traduction tourne dans un programme court, à part, fermé après chaque lot.
- Mesure : vérificateur 2 061 → 441 Mo, entités 3 756 → 1 183 Mo (97 % des mêmes entités), vecteurs 1 240 → 503 Mo.

## D89 — Mémoire : attendre plutôt que déborder
- Choix : une tâche lourde ne part que si la mémoire disponible couvre le besoin mesuré de cette tâche (`HEAVY_NEEDS_MB`), et non un seuil unique de 1 500 Mo qui bloquait la collecte pendant des heures. Une enquête de l'analyste passe devant.
- Limites Docker : leur somme, services par défaut et profil `app` compris, vaut 4 096 Mo.

## D90 — Routage : règles, puis petit classifieur, puis plus aucun réglage
- Les 36 questions de test de la v0.5 ont servi au réglage jusqu'à la v0.6 : leur score est affiché « contaminé ». Trois jeux neufs (`routing_fresh`, `routing_blind`, phrases d'entraînement séparées) mesurent la suite. Le classifieur choisit entre T1 et T2 seulement ; un refus, un comptage et les outils restent décidés par du code.

## D91 — Traduction : une confiance propre à chaque langue
- Choix : NLLB pour le coréen, le vietnamien et l'ukrainien ; FuguMT pour le japonais ; Opus-MT ailleurs. Les seuils de confiance viennent des phrases de FLORES, par langue et par modèle. Sous le seuil : « à vérifier », et le titre est repris par le modèle de langage quand le quota le permet. Le doute d'une étape anglaise suit la version française.

## D92 — Intervalles de prévision : marge adaptative
- Contexte : les intervalles à 90 % ne contenaient que 64 à 70 % des mois au Mali et au Burkina Faso.
- Choix : la marge suit les erreurs des 36 derniers mois. Un intervalle n'est dit « calibré » que si sa couverture mesurée est entre 85 et 95 %. Résultat depuis 2014 : 89 à 95 % selon le pays.

## D93 — Affirmations : écarter ce qui n'a pas eu lieu
- Choix : une phrase niée, redoutée, conditionnelle, une tendance ou un commentaire n'est pas un événement (`extractive-v3`). La lecture se fait sur le texte d'origine dans toutes les langues : la catégorie y est juste à 77 %, contre 69 % sur la traduction (260 phrases).

## D94 — Probation : sortie automatique, veto humain
- Choix : une source sort seule quand elle remplit tous les critères écrits (`probation_exit.py`) ; l'écran Sources liste ces sorties et un clic les annule. L'accord d'origine demandait un clic pour chaque sortie : 239 sources attendaient.
- Une source qui refuse la collecte (403, robots.txt) est remplacée par une autre du même pays, jamais contournée.

## D95 — Contenu envoyé aux fournisseurs gratuits
- Choix : seuls des textes déjà publics partent (extraction, classement, traduction, récit). Les questions, notes et annotations de l'analyste demandent un accord dans Administration, éteint par défaut. Groq, fournisseur principal choisi par l'utilisateur, n'est pas concerné.

## D96 — Clés : trois états et rien d'autre
- Choix : `ops env-check` et Administration affichent « présente », « absente » ou « invalide » après un appel réel minimal. Le message d'une exception n'est jamais repris : il peut contenir une adresse avec la clé.
- `gen-secrets` ne remplit que des secrets locaux vides. Un mot de passe déjà utilisé par une base existante n'est pas changé.

## D97 — API ouverte à cette machine seulement
- Choix : noms d'hôte connus, taille de demande et d'export bornée, 600 requêtes par minute et 30 vers les routes coûteuses. Une adresse saisie par l'utilisateur ou découverte ne peut pas viser un réseau privé, redirection et résolution DNS comprises (`core/netguard.py`). Métriques du worker et serveur MCP écoutent sur 127.0.0.1.

## D98 — Traces : seulement vers un vrai Langfuse
- Contexte : le 27/12/2026, un autre projet de la machine occupait le port 23000. Le contrôle acceptait toute réponse sous 500 : des traces lui ont été envoyées, il les a refusées (401).
- Choix : la réponse doit être celle de Langfuse (200, version annoncée). Sinon les traces restent dans `var/traces/`.

## D99 — Coupure du 27/12/2026 à 01 h 21
- Le PC s'est arrêté sans écran bleu ni appui sur le bouton ; au retour, la batterie était à 5 %. Cause probable : batterie vide. La base est revenue intacte. Les conteneurs repartent seuls, pas les programmes : `make up` après un redémarrage. L'essai d'endurance a repris de zéro.

## D100 — Réponse rapide : abstention quand rien ne tient
- Contexte : le vérificateur léger retirait toutes les affirmations d'une réponse, mais le texte restait affiché.
- Choix : plus aucune affirmation valable, plus de réponse. L'écran montre une abstention, les affirmations retirées et les sources.

## D101 — Tour des tâches lourdes
- Contexte : pendant l'essai d'endurance, la veille s'est tue 34 minutes derrière un banc de mesure, l'enrichissement n'obtenait jamais son tour face aux collectes, et une collecte en retard de plus de 5 minutes était perdue.
- Choix : veille, index et alertes ont leur propre file, qui n'attend jamais. La tâche qui attend depuis le plus longtemps passe d'abord ; une enquête passe avant tout. Une longue tâche travaille 30 secondes avant de céder, et reprend avec 300 Mo libres puisque ses modèles sont déjà chargés. La traduction, dont la passe dure 4 minutes au plus, ne cède qu'à une enquête : recharger ses modèles à chaque collecte prenait plus de temps que traduire. Une collecte en retard est encore lancée pendant 3 heures, une seule fois.

## D102 — Enrichissement par passes courtes
- Choix : une longue passe lisait toutes les entités avant la première affirmation, et les événements n'avançaient pas. `ENRICH_INTERVAL_S` règle le rythme ; 600 secondes est la valeur courante : à 1 800, 540 documents arrivaient par heure pour 400 lus. 300 résorbe un retard.

## D103 — Bancs de mesure et limites des fournisseurs
- Contexte : une première mesure des enquêtes donnait une fidélité de 1,0 parce que 3 enquêtes sur 5 avaient été coupées par la limite de débit et n'étaient pas comptées.
- Choix : le banc reprend une enquête en pause comme le fait le service, et publie le nombre d'enquêtes mesurées, de reprises et d'échecs.

## D104 — Le worker survit à une file qui ne répond pas
- Contexte : le 28/12/2026 à 16 h 00 UTC, après 17 heures d'essai, un seul délai dépassé vers Redis a arrêté le worker. Base, API et modèles ont continué.
- Choix : la boucle principale note l'incident, attend 5 secondes et redemande. L'essai d'endurance n'est pas relancé ; `make soak HOURS=24` le permet.

## D105 — Traduction : matrices non précompilées
- Contexte : le programme de traduction réservait 3,9 Go pour 710 Mo utiles. Moins de fils ou de plus petits lots n'y changeaient rien : la bibliothèque de calcul réservait 12 à 22 Mo par matrice compactée.
- Choix : `CT2_PACKED_GEMM=0` avant le chargement. Pic réservé mesuré : 3 716 Mo puis 1 215 Mo, pour un temps plus court (56 s puis 46 s sur 40 phrases).

## D106 — Une adresse d'exemple n'est pas un contact
- Contexte : `CONTACT_EMAIL` contient encore la valeur du modèle (« change-me »). Elle partait vers Wikidata et les sites, comme si c'était une vraie adresse.
- Choix : cette valeur compte comme absente. Wikidata n'est plus interrogé tant qu'une vraie adresse n'est pas écrite ; les entités restent locales.

## D107 — Pays supposé d'après un média national
- Choix : un fait de politique intérieure rapporté par un média national, sans lieu dans le texte, prend le pays du média. L'écran l'écrit (« pays supposé : celui du média ») et ce pays ne sert pas à rapprocher deux événements.

## D108 — Superviseur : deux minutes, et patience quand la machine sature
- Choix : la tâche planifiée passe toutes les deux minutes, car cinq laissaient 280 secondes d'arrêt. Un programme absent est relancé tout de suite. Un programme lent attend quatre fois plus longtemps quand la mémoire ou le processeur sont saturés : le 29/12/2026 à 00 h 36 UTC, trois relances d'affilée ont rechargé les modèles et aggravé la saturation.

## D109 — Façons de répondre
- Choix : une question d'état (« que se passe-t-il au Mali ») se répond sans modèle, avec les faits enregistrés et leurs sources. Attribution, intention prêtée, accusation : hypothèses rivales et mention « jugement humain requis ». Quatre enquêtes à étapes fixes : profil de pays, chronologie, fiche d'acteur, comparaison. Quota bas : passages cités, sans synthèse.

## D110 — Cache des réponses
- Choix : une réponse gardée ne sert que si la façon de répondre, les pays, les acteurs, les dates absolues, la langue, les filtres et les versions sont identiques, puis si les garde-fous sont d'accord, puis si les deux textes sont proches à 0,93 au moins. Mesure : les paires équivalentes qui passent les garde-fous sont à 0,967 ou plus, les paires pièges à 0,888 au plus. Le modèle de reclassement de D51 reste coupé (D68) : les garde-fous le remplacent sans mémoire de plus.
- Seule la recherche avec synthèse est gardée. Une réponse sans modèle est relue à chaque fois ; une enquête reste ouverte dans son écran.

## D111 — Suivi des changements sans Kafka ni Debezium
- Choix : table `outbox` puis flux Redis `synoesis:changes`. Seuls les passages modifiés sont recalculés. Une page absente deux fois (404) ou déclarée supprimée (410) est retirée des réponses, jamais effacée. Une affirmation dont la phrase disparaît devient « retirée par la source ».

## D112 — Rythme des agences
- Contexte : le délai médian entre publication et collecte était de 55 minutes pour un objectif de 30 : la plupart des agences étaient relevées toutes les deux heures.
- Choix : agences toutes les 30 minutes, médias d'au moins 20 articles par jour toutes les heures, dans le quota de leur fiche. Un flux inchangé répond 304 et ne coûte rien. `FRESHNESS_SCHEDULE=false` rend les fiches telles quelles.

## D113 — Contrôle avant commit
- Choix : `make gate` compare cinq suites rapides à `eval/gate.json`. Le crochet Git ne se déclenche que si le commit touche les prompts, les modèles, le routage, la recherche ou le cache.

## D114 — Lots de fond : raisonnement court, et clés absentes réparées
- Contexte : le 28/12/2026, gpt-oss-20b a répondu 400 à 64 appels sur 75 : il épuisait sa réponse à raisonner.
- Choix : effort « low » pour traduire, extraire, classer et étiqueter. Ces listes sont contrôlées ensuite par le code. Une clé facultative oubliée par le modèle vaut « vide », jamais une valeur devinée.

## D115 — Débit : laissé au prochain chantier
- Mesure : du 31/12 à 21 h 08 au 01/01 à 03 h 08 UTC, 2 874 articles arrivés, 499 analysés. L'analyse lit environ 1 400 articles par heure quand elle tourne, mais elle a surtout attendu de la mémoire (965 attentes notées pour la collecte, 40 pour l'analyse).
- Choix de l'utilisateur, le 01/01/2027 : collecte et analyse arrêtées, objectif de débit sorti de la v0.8. Le prochain chantier rendra le débit, les priorités et la liste des sources réglables dans l'application, selon la capacité de chaque poste. Aucune source n'a été ralentie ici.

## D116 — Une réponse ne montre que ce qui a été vérifié
- Contexte : la revue de code a trouvé trois écarts aux invariants 2, 5 et 11.
- Choix : dès qu'une affirmation est retirée, le texte du modèle est remplacé par la liste des affirmations gardées. Si le vérificateur ne répond pas, seuls les passages cités s'affichent, avec le motif, et rien n'entre en cache. Une preuve qui change pendant la rédaction laisse une marque d'une heure : la réponse est écartée au moment d'être gardée.

## D117 — Un gardien séparé du worker
- Contexte : arrêter la collecte arrêtait aussi les sauvegardes et les alertes.
- Choix : un programme `keeper` porte sauvegardes, alertes, surveillance, nettoyage et relevés. Le worker ne fait que collecter et analyser. Les tâches du jour notent leur dernier passage sur disque : un redémarrage ne les repousse plus.

## D118 — Un budget de mémoire au lieu d'une place unique
- Contexte : une seule tâche lourde à la fois, et la collecte passait devant l'analyse.
- Choix : chaque tâche réserve sa mémoire mesurée ; plusieurs travaillent ensemble tant que la somme tient dans le budget du profil et que la machine a de la mémoire libre. Ordre : priorité, part de temps due, attente. L'analyse peut toujours réclamer sa part minimale.
- Mesure du 01/01/2027, poste saturé par d'autres programmes (300 Mo libres) : trois étapes côte à côte relisaient leurs modèles sur le disque à chaque lot, et les entités attendaient sans fin 1,4 Go libres.
- Suite : sous 2,5 Go libres, une seule grosse étape à la fois ; la mémoire demandée diminue pendant l'attente (deux minutes), seul un plancher de 300 Mo reste ; la traduction respecte alors sa part d'elle-même. Un serveur de modèles sans mémoire fait attendre l'étape, il ne rend pas l'article fautif.
- Mesure après correction, 3 heures, profil standard, même poste : file de 7 218 articles à 0, arrivées de 214 à 538 par heure, jusqu'à 3 940 analysés par heure. La traduction reste à une centaine de textes par heure. Mémoire réservée : 4,1 Go en médiane pour 5 accordés, avec deux relevés au-dessus (5,4 et 5,9 Go) pendant une traduction. Le budget ne borne donc pas encore ce pic.

## D119 — Étapes séparées, files dans PostgreSQL
- Choix : `processing_steps` note chaque étape finie, sans nouveau système de files. Un article « métadonnées seulement » porte sa raison et reste récupérable.
- Écart à la demande : normalisation et dédoublonnage se font dans la même passe que la récupération. Ils prennent quelques millisecondes ; les séparer aurait ajouté une file sans gain.

## D120 — Calibrer sur des textes inventés
- Choix : les vraies étapes, sur 16 textes écrits pour cela, dans une transaction annulée. Rien de collecté n'entre dans le dépôt, rien d'inventé n'entre dans la base. Les vitesses observées en travail réel corrigent ensuite l'estimation.

## D121 — Un profil ne touche que ce qui dépend de la machine
- Choix : changer de profil ne touche que la machine, le débit, les lots, les parts et la traduction. Horaires, fraîcheur, sources et suivis sont gardés. Chaque changement est une ligne datée et signée. Un réglage au-dessus de la capacité est accepté ; l'écran annonce le retard par heure.

## D122 — Une source se propose, elle ne s'ajoute pas seule
- Choix : les 13 candidates, le flux officiel de ReliefWeb et les fichiers de GDELT sont des propositions. `robots.txt` est lu d'abord ; un refus (401, 403, 429, 451) arrête la recherche, sans essayer une autre adresse. Une adresse fermée par `robots.txt` est laissée ; seules celles qu'il autorise sont lues. Une panne n'est pas notée comme un refus. Une source ajoutée commence en probation, fiabilité F.

## D123 — GDELT par fichiers
- Contexte : l'interface de GDELT ne répond plus depuis ce poste ; ses fichiers de 15 minutes répondent.
- Choix : ne garder que les lignes qui citent un pays ou un acteur suivi. Une heure de retard au plus est rattrapée ; au-delà, l'écran le dit. C'est un signal de couverture, jamais une preuve.

## D124 — Huit fusions d'entités défaites
- Contexte : huit fusions automatiques réunissaient deux identifiants Wikidata différents.
- Choix : elles sont annulées, avec le motif dans l'historique. Deux identifiants différents ne sont plus jamais réunis par la machine, et un nom sans identifiant n'est alors rattaché à aucun des deux. L'analyste peut les réunir à la main.

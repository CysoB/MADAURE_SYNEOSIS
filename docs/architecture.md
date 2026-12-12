# MADAURE SYNOESIS — Étude d'architecture

Dec 12, 2026 · @Cysi

## Synthèse exécutive

SYNOESIS doit être construit comme une chaîne de renseignement centrée sur l'événement et l'assertion sourcée, où les LLM n'interviennent qu'aux trois endroits où ils apportent une valeur que rien d'autre ne fournit : extraction difficile, raisonnement analytique, rédaction. Tout le reste (collecte, déduplication, NER courant, géocodage, scoring de sources, détection d'anomalies, prévision chiffrée) est déterministe ou statistique, donc moins cher, testable et non injectable.

**Décisions structurantes**

1. **Hybride routeur + superviseur, pas un essaim d'agents.** Un routeur déterministe classe chaque demande en trois niveaux : T0 sans LLM (cache, requête SQL ou graphe), T1 un seul agent RAG avec modèle léger, T2 superviseur LangGraph qui planifie puis distribue à des workers en parallèle. Seul T2 mobilise l'architecture complète.
2. **Collecte et traitement sont des services, pas des agents.** Ce sont des pipelines planifiés et idempotents. Les « agents » de raisonnement sont cinq : Recherche, Corrélation, Vérification (critique indépendant), Prospective, Rédacteur.
3. **L'unité de connaissance est l'assertion (claim), pas l'article.** Chaque assertion porte sa source, son statut épistémique (fait vérifié, information rapportée, inférence, hypothèse, prédiction) et trois horodatages : date de l'événement, date de publication, date de collecte.
4. **PostgreSQL est la source de vérité.** Weaviate (recherche hybride) et Neo4j (exploration de graphe) sont des projections reconstructibles. On évite ainsi le problème de synchronisation entre quatre bases.
5. **Les probabilités viennent de modèles, jamais du LLM.** Le LLM structure les scénarios et argumente ; les chiffres viennent de taux de base, de modèles de comptage et d'un registre de prévisions backtesté (Brier score). Sans données suffisantes, le système le dit.
6. **La sécurité IA est une propriété d'architecture, pas un filtre.** Aucun agent qui lit du contenu collecté brut ne dispose d'outils à effet de bord ; les agents échangent des objets typés marqués « tainted » ; l'indépendance des sources est calculée avant toute corroboration.

7) **Observabilité de bout en bout.** OpenTelemetry partout ; Langfuse pour les agents et la qualité des réponses, Prometheus + Grafana pour la performance d'inférence (TTFT, TPOT, débit, FLOPs), MLflow pour les modèles ML.
8) **Une vraie couche ML/NLP sous les agents.** NER, NLI, clustering, topic modeling, détection d'anomalies et de trajectoires font le travail de masse ; le LLM orchestre et explique.

**Ce que je remets en question dans ta vision**

- Cinq agents A–E tels que décrits mélangent services et raisonnement. Un « Collection Agent » LLM coûterait des tokens pour un travail de cron.
- Le Knowledge Graph comme base unique n'est pas souhaitable au départ : un modèle relationnel bi-temporel projeté vers Neo4j donne la même exploration sans verrouiller le schéma.
- Le flux The Sun dans APP\_NEWS est à retirer : une source tabloid dégrade le scoring de fiabilité dès le départ.
- Les scénarios « Escalation / Status quo / De-escalation » avec probabilité sont réalisables seulement sur des zones couvertes par des séries d'événements (ACLED, UCDP, GDELT). Ailleurs, le système doit produire des scénarios qualitatifs sans chiffre.

**Hypothèses de cette étude.** Infrastructure locale : serveur HPE ProLiant sans GPU (256 Go RAM), GPU possible plus tard ; inférence externe via Groq ; prototype de portfolio, sans usage commercial. Ce cadre ouvre l'accès aux nombreuses sources gratuites réservées au non-commercial (section Sources).

## Phase 1 — Audit d'APP\_NEWS

APP\_NEWS est un prototype RAG monolithique de quatre fichiers : il valide l'idée (RSS → Weaviate → réponse structurée → carte) mais aucun de ses composants ne tient à l'échelle de SYNOESIS. Recommandation : le garder comme référence fonctionnelle, réutiliser ses concepts, et construire SYNOESIS à côté plutôt que l'étendre. La réécriture est justifiée par la taille réduite du code et par l'absence de couche de persistance, de provenance et de temporalité, qui ne s'ajoutent pas après coup.

### Ce qui existe

| Composant | Implémentation actuelle | Verdict |
| --- | --- | --- |
| Collecte | 3 flux RSS (Global Issues, WOL, The Sun), titres + résumés, `feedparser` en secours, 80 entrées max par flux | Concept réutilisable, connecteur à réécrire ; retirer The Sun |
| Découpage | `RecursiveCharacterTextSplitter` 800/150 | Sans effet réel : un résumé RSS fait rarement plus de 800 caractères |
| Embeddings | Ollama `nomic-embed-text:v1.5` | À remplacer par un modèle multilingue (sources AR/FR/EN) |
| Index | Weaviate v4, collection `NewsRssAgentIndex`, sans TLS | Weaviate conservé, schéma à refaire |
| Génération | ChatGroq `gpt-oss-120b`, T=0, sortie Pydantic `NewsResponse` | Bon pattern (sortie typée), mais aucune citation |
| Garde-fous | Regex : injection, secrets, longueur ; prompt système « contexte non fiable » | Bonne intuition, insuffisant seul |
| Géographie | Dictionnaire de centroïdes + alias | Les alias peuvent amorcer le futur géocodeur |
| UI | Streamlit + Folium, état dans `st.session_state` | Suffisant pour un prototype, pas pour un centre d'analyse |

### Limites architecturales

- **Pas de traçabilité.** `NewsItem` contient titre, résumé et pays, mais aucun lien vers les passages utilisés. L'utilisateur ne peut pas vérifier une réponse : c'est l'écart le plus grave vis-à-vis des principes de SYNOESIS.
- **Pas de temporalité.** La date `published` est stockée mais jamais filtrée ; le « digest du mois » repose sur la seule consigne du prompt. Le modèle peut présenter un article ancien comme récent.
- **Réindexation destructive.** `recreate=True` supprime puis recrée la collection : interruption de service, aucun historique, aucune ingestion incrémentale.
- **Pas de déduplication.** Une même dépêche reprise par plusieurs flux compte plusieurs fois.
- **Géographie produite par le LLM.** Le champ `country` est généré, puis converti en centroïde. Erreurs silencieuses et aucune granularité ville ou région.
- **Pas de stockage des sorties.** Digest et réponses vivent dans la session Streamlit ; rien n'alimente une base de connaissance.
- **Fournisseur unique.** Groq est le seul chemin d'inférence, sans repli ni budget.
- **Garde-fous lexicaux.** Ils bloquent des questions légitimes (« token », « password » dans un contexte cyber) et laissent passer les reformulations. Ils ne couvrent pas l'injection indirecte via les articles.
- **Pas de tests ni d'évaluation.** Aucune mesure de fidélité, de rappel ou de résistance à l'injection.

### Ce qu'on garde

- Le principe « contexte = donnée non fiable » du prompt système, généralisé à toute l'architecture.
- La sortie structurée Pydantic, étendue avec des citations obligatoires.
- Weaviate pour la recherche hybride, que tu maîtrises déjà.
- Le module `ai_guardrails` comme première couche bon marché, placé derrière un classifieur.

## Architecture cible globale

SYNOESIS s'organise en six étages qui vont de la source brute à l'écran de l'analyste. Seul l'étage Intelligence appelle des LLM de raisonnement, et il ne lit que ce que les étages Traitement et Connaissance ont qualifié, daté et sourcé.

```mermaid
flowchart TB
  subgraph S[Sources ouvertes]
    RSS[Flux RSS ~40 éditeurs] --- EV[Événements GDELT · UCDP · GDACS] --- IND[Indicateurs WB · IMF · FRED] --- REF[Référentiels Wikidata · OSM]
  end
  subgraph C[Collecte - services planifiés]
    COL[Collector RSS, API, web, mail] --- SCH[Planification] --- BR[Bronze MinIO brut + SHA-256] --- REG[Registre fiabilité A-F]
  end
  subgraph T[Traitement - déterministe]
    SAN[Assainissement + scan injection] --- DED[Déduplication MinHash, dépêches] --- ENR[Enrichissement NER, géocodage] --- EXT[Extraction claims, events]
  end
  subgraph K[Connaissance - vérité + projections]
    PG[(PostgreSQL vérité -> outbox)] --> WV[(Weaviate hybride)]
    PG --> NEO[(Neo4j graphe temporel)]
    RD[(Redis cache, budgets)]
  end
  subgraph I[Intelligence - agents et stats]
    RT[Router T0/T1/T2] --- SUP[Supervisor plan puis agents] --- FC[Prévision stats, backtest] --- AL[Alertes watchlists]
  end
  subgraph R[Restitution - contexte partagé]
    MAP[Carte heatmap, lecture] --- GR[Graphe entités, chemins] --- INV[Investigation preuves, ACH] --- QA[QA sourcé]
  end
  S --> C --> T --> K --> I --> R
  SEC[[Sécurité transverse : taint, Dual LLM, moindre privilège, Keycloak, audit, canaris]]
```

PostgreSQL est la seule source de vérité ; Weaviate et Neo4j sont alimentés par outbox et peuvent être reconstruits. La sécurité n'est pas un étage mais une propriété de chacun d'eux.

**Principes imposés à chaque composant**

1. Traçabilité : toute assertion remonte à un document brut horodaté et haché.
2. Raisonnement fondé sur les preuves : chaque assertion porte un statut épistémique.
3. Résolution d'entités : identifiants canoniques (Wikidata) et alias.
4. Temporalité : date de l'événement, de publication, de collecte et de mise à jour ; relations bi-temporelles.
5. Validation croisée : on compte des origines indépendantes, pas des articles.
6. Collaboration bornée : objets typés, budgets, profondeur limitée.
7. Incertitude prédictive : hypothèses, horizon et origine de chaque probabilité.

## Phase 2 — Architecture multi-agentique

La combinaison retenue est : routeur déterministe en entrée, superviseur hiérarchique à un seul niveau pour les investigations, exécution parallèle des workers indépendants, et pipelines séquentiels pour tout ce qui est récurrent. Le « collaboratif libre » (agents qui discutent entre eux) est écarté : coûteux, non borné et très exposé à l'injection.

```mermaid
flowchart TB
  A[Analyste] --> R[Router - classifieur, sans LLM]
  R -- simple --> T0[T0 sans LLM : cache, SQL, graphe]
  R -- factuel --> T1[T1 agent unique : Research + citations]
  R -- investigation --> T2[T2 Supervisor : plan figé, budget]
  subgraph W[Workers en parallèle - objets typés, tainted]
    FO[Foresight scénarios]
    RS[Research preuves hybrides]
    CO[Correlation chronologies]
  end
  T2 --> W
  FO --> FE[Forecast Engine - statistiques, sans LLM]
  W --> VE[Verification - critique indépendant]
  VE --> RP[Reporter - réponse sourcée, sans outil]
  D[(Données qualifiées : PostgreSQL · Weaviate · Neo4j · Redis)] -. lecture seule .-> RS
  D -. lecture seule .-> FE
```

Une question simple ne touche jamais le superviseur ; une investigation passe par le plan figé, les workers en parallèle, puis le critique indépendant avant toute rédaction.

### Comparaison des patterns

| Pattern | Rôle dans SYNOESIS | Décision |
| --- | --- | --- |
| Router-based | Point d'entrée unique de toute demande : choisit T0, T1 ou T2 et le modèle | **Retenu**, sans LLM par défaut |
| Orchestrator / Worker | Le superviseur découpe une investigation en missions envoyées à des workers spécialisés | **Retenu** pour T2 |
| Hierarchical (plusieurs niveaux) | Superviseurs de superviseurs | **Rejeté** au départ : un niveau suffit, chaque niveau ajoute latence et tokens |
| Supervisor / Sub-agent | Variante de l'orchestrateur où le superviseur garde le contrôle du flux | **Retenu**, c'est la forme concrète de T2 |
| Parallel execution | Recherche multi-sources, extraction par lots, enrichissements indépendants | **Retenu** (fan-out LangGraph `Send`) |
| Sequential workflows | Ingestion, traitement, mise à jour du graphe, alertes | **Retenu** hors LLM (Airflow + workers) |
| Agent handoff | Passage QA → investigation quand la question dépasse T1 | **Retenu** sous forme d'escalade explicite, validée par l'utilisateur |
| Collaborative / group chat | Débat libre entre agents | **Rejeté** ; remplacé par un critique (Vérification) qui reçoit des objets typés |

Pourquoi LangGraph : tu le maîtrises, il donne un état explicite et typé, des points de contrôle persistants (reprise d'une investigation), des interruptions pour l'humain dans la boucle, et le fan-out parallèle. CrewAI est plus rapide à prototyper mais laisse moins de contrôle sur les budgets et le flux, ce qui compte ici pour la sécurité.

### Services déterministes (pas des agents)

| Service | Responsabilités | Technologie |
| --- | --- | --- |
| Collector | Planification, connecteurs RSS/API, respect des quotas, ETag/If-Modified-Since, stockage brut | Airflow + workers Python, MinIO |
| Processor | Nettoyage, langue, déduplication (MinHash), NER, liaison d'entités, géocodage, extraction d'événements, embeddings | GLiNER, spaCy, modèle d'embeddings local, LLM léger en repli |
| Source Scorer | Fiabilité de la source et crédibilité de l'information (grille Amirauté A–F / 1–6), indépendance des origines | Règles + statistiques |
| Forecast Engine | Séries temporelles, anomalies, ruptures, taux de base, registre de prévisions | statsmodels, scikit-learn, modèles de comptage |
| Alert Engine | Watchlists, seuils, déduplication d'alertes | Règles + scores d'anomalie |

### Agents de raisonnement

| Agent | Responsabilité | Outils (lecture seule sauf mention) | Modèle recommandé |
| --- | --- | --- | --- |
| Router | Classer l'intention et la complexité, choisir le niveau et le budget | Classifieur d'intention, cache sémantique | Aucun ; LLM léger seulement si la confiance est basse |
| Supervisor | Planifier l'investigation avant de lire le moindre document, distribuer, consolider, replanifier | Registre de tâches, état partagé | Grand modèle (gpt-oss-120b) |
| Research | Récupérer les preuves : recherche hybride, graphe, SQL temporel, collecte ciblée | Weaviate, requêtes graphe prédéfinies, SQL en lecture, demande de collecte | Modèle léger (gpt-oss-20b) |
| Correlation | Relier événements et entités, chronologies, liens indirects, contradictions | Graphe, clusters d'événements | Grand modèle |
| Verification | Critique indépendant : chaque assertion est-elle soutenue par des sources indépendantes ? | Accès aux preuves citées uniquement | Modèle différent du producteur si possible |
| Foresight | Construire les scénarios, appeler le Forecast Engine, expliciter hypothèses et horizon | Forecast Engine, séries d'indicateurs | Grand modèle |
| Reporter | Rédiger réponse ou rapport à partir d'objets validés, avec citations | Aucun outil | Modèle léger ou grand selon la longueur |

**Ce qui a été fusionné ou séparé.** Ton agent « Data Processing & Knowledge » devient un service. Ton agent « Intelligence Analysis & Correlation » est scindé en Correlation et Verification, pour que celui qui produit une hypothèse ne soit pas celui qui la valide. Le Reporter est ajouté pour isoler la rédaction : il ne voit jamais de texte collecté brut.

### Communication et état partagé

Les agents n'échangent jamais de prose libre. Chaque message est un objet typé (schéma JSON / Pydantic) placé dans l'état LangGraph :

- `Task` : id, objectif, agent cible, dépendances, budget (tokens, appels, durée), profondeur.
- `Evidence` : id de chunk ou de document, source, score de fiabilité, horodatages, `tainted=true`.
- `Claim` : sujet, prédicat, objet, lieu, période, statut épistémique, liste d'`Evidence`, confiance.
- `Event`, `Entity`, `Relation` : identifiants canoniques du graphe.
- `Hypothesis`, `Scenario`, `Forecast` : avec hypothèses, arguments pour et contre, horizon, source des probabilités.
- `AgentResult` : statut, sorties typées, coût consommé, erreurs.

Le contexte transmis à un agent est construit à la demande (context building) à partir de ces objets : une table d'assertions de 2 000 tokens remplace dix articles de 20 000 tokens.

**Garde-fous d'exécution.** Profondeur maximale 2 (superviseur → worker, pas de sous-délégation), 3 itérations de replanification au plus, budget global par investigation, déduplication des tâches par empreinte de requête, timeouts et retries avec backoff, disjoncteur par fournisseur LLM. L'humain valide le plan avant l'exécution des investigations coûteuses et peut l'amender.

### Diagrammes de séquence

**1. Question simple (T1)** — « Que s'est-il passé au Soudan cette semaine ? »

```mermaid
sequenceDiagram
  actor U as Analyste
  participant R as Router
  participant C as Cache / KG
  participant RS as Research (léger)
  participant W as Weaviate + Postgres
  participant V as Vérif. citations
  U->>R: question
  R->>R: intention=résumé, zone=Soudan, période=7j → T1
  R->>C: réponse récente équivalente ?
  C-->>R: non
  R->>RS: Task(budget T1)
  RS->>W: recherche hybride filtrée (pays, published_at ≥ J-7)
  W-->>RS: 12 chunks + métadonnées
  RS->>RS: regroupement par cluster d'événement
  RS->>V: brouillon + ids de chunks cités
  V-->>RS: citations valides, 1 assertion sans preuve retirée
  RS-->>U: réponse sourcée + statut épistémique
```

**2. Investigation complexe (T2)** — « Quels facteurs expliquent la hausse des tensions dans la région X et quels scénarios à 3 mois ? »

```mermaid
sequenceDiagram
  actor U as Analyste
  participant R as Router
  participant S as Supervisor
  participant RS as Research
  participant CO as Correlation
  participant FE as Forecast Engine
  participant FO as Foresight
  participant VE as Verification
  participant RP as Reporter
  U->>R: demande d'investigation
  R->>S: T2, budget
  S->>S: plan figé AVANT lecture de documents
  S-->>U: plan (validation humaine)
  U->>S: OK
  par fan-out
    S->>RS: événements région X, 12 mois
    S->>RS: indicateurs éco et humanitaires
    S->>RS: déclarations officielles récentes
  end
  RS-->>S: Evidence[] + Claim[] (tainted)
  S->>CO: corréler Claims et Events
  CO-->>S: Relations, contradictions, hypothèses
  S->>VE: vérifier hypothèses
  VE-->>S: 2 soutenues, 1 rejetée (même dépêche reprise)
  S->>FO: scénarios
  FO->>FE: taux de base + modèle de comptage zone X
  FE-->>FO: distributions + intervalle + qualité des données
  FO-->>S: 3 scénarios, probabilités issues de FE
  S->>RP: objets validés
  RP-->>U: rapport sourcé, hypothèses, incertitudes
```

**3. Veille continue** — sans utilisateur.

```mermaid
sequenceDiagram
  participant SC as Scheduler
  participant CL as Collector
  participant PR as Processor
  participant DB as Postgres (vérité)
  participant PJ as Projections (Weaviate, Neo4j)
  participant AE as Alert Engine
  participant S as Supervisor
  SC->>CL: tick (par source, selon quota)
  CL->>CL: fetch, hash, brut → MinIO
  CL->>PR: document brut
  PR->>PR: assainissement, scan injection, dédup, NER, géocodage, événements
  PR->>DB: documents, claims, events (transaction + outbox)
  DB-->>PJ: outbox → mise à jour incrémentale
  DB-->>AE: nouveaux events
  AE->>AE: anomalie vs base ? watchlist touchée ?
  AE->>S: déclenche une analyse T2 bornée (si seuil)
  S-->>AE: note d'analyse (en attente de revue humaine)
```

## Routeur, sélection de modèles et optimisation des tokens

Le routeur décide sans LLM dans la grande majorité des cas : un classifieur d'intention léger plus des règles suffisent, et un LLM n'est appelé que lorsque la confiance du classifieur est basse. C'est aussi une mesure de sécurité : le routeur ne voit que la question de l'utilisateur, jamais un document collecté.

### Niveaux d'exécution

| Niveau | Exemples de demandes | Exécution | Modèle | Budget indicatif |
| --- | --- | --- | --- | --- |
| T0 — sans LLM | « Combien d'événements au Sahel ce mois-ci ? », « Montre les liens de l'organisation Y » | Requête SQL ou graphe paramétrée, cache | Aucun | 0 token |
| T1 — agent unique | Résumé d'une zone ou d'une période, question factuelle sourcée | Research + vérification des citations | gpt-oss-20b (Groq) ou modèle local | ≈ 8 k tokens, 2 appels |
| T2 — investigation | Corrélation multi-sources, hypothèses, scénarios, rapport | Supervisor + workers parallèles + Verification | gpt-oss-120b pour planifier et analyser, 20b pour les workers | Plafond fixé par l'utilisateur, ≈ 60–150 k tokens |

Les budgets sont des valeurs de départ à calibrer sur les traces réelles (Langfuse).

### Signaux de classification

- **Intention** : comptage, recherche, résumé, comparaison, corrélation, explication causale, prospective, investigation.
- **Portée** : nombre d'entités et de zones, longueur de la période, nombre de types de sources.
- **Disponibilité** : la réponse existe-t-elle déjà (cache sémantique, produit d'analyse récent dans le graphe) ?
- **Sensibilité** : watchlist sur une personne, demande hors périmètre, tentative d'injection.

Implémentation : embeddings de la question + k plus proches voisins sur un jeu de questions étiquetées (quelques centaines suffisent pour démarrer), puis règles explicites. Le jeu étiqueté s'enrichit à partir des traces.

### Stratégie de modèles

| Usage | Recommandation | Raison |
| --- | --- | --- |
| Embeddings | Modèle multilingue local (famille bge-m3 ou multilingual-e5) | Sources en arabe, français et anglais ; tourne sur CPU en batch |
| NER et typage d'entités | GLiNER multilingue, local | Pas de LLM pour une tâche d'étiquetage |
| Détection d'injection | Llama Prompt Guard 2 86M, local | Multilingue, assez petit pour le CPU |
| Extraction de relations et d'événements difficiles | gpt-oss-20b ou modèle local 7–14B quand un GPU est disponible | Volume élevé, tâche guidée par schéma |
| Planification, corrélation, prospective | gpt-oss-120b | Raisonnement long, faible volume |
| Repli | vLLM auto-hébergé | Continuité si quota Groq atteint |

Sur ton serveur actuel sans GPU, les embeddings, GLiNER et Prompt Guard tournent sur CPU en batch ; l'inférence générative reste chez Groq. L'ajout d'un GPU déplacerait d'abord l'extraction de masse en local, c'est le poste le plus consommateur.

### Optimisation des tokens

1. **Ne pas appeler** : T0 pour les questions chiffrées, cache sémantique (Redis) sur les questions récentes, réutilisation des produits d'analyse stockés dans le graphe avec une date de validité.
2. **Envoyer des structures, pas des articles** : tables d'assertions et chronologies compactes construites depuis Postgres.
3. **Réduire k intelligemment** : recherche hybride, reranker cross-encoder, puis limite de chunks par cluster d'événement (une dépêche reprise dix fois ne prend qu'une place).
4. **Map-reduce avec petit modèle** : extraction par lot avec le 20b, synthèse finale seulement avec le 120b.
5. **Budgets durs** : par investigation, par agent, par utilisateur et par jour ; l'agent reçoit son budget restant dans son état et doit conclure avant épuisement.
6. **Arrêt anticipé** : le Supervisor s'arrête quand Verification ne trouve plus d'assertion nouvelle soutenue.
7. **Batch hors ligne** : l'enrichissement de masse se fait la nuit, dans les quotas, pas pendant les requêtes utilisateur.

## Sécurité IA : injection, empoisonnement, garde-fous par couche

Une plateforme OSINT ingère par définition du contenu écrit par des adversaires ; la défense ne peut donc pas reposer sur la détection seule. Elle repose sur trois propriétés d'architecture : le contenu collecté ne peut jamais déclencher d'action, une information n'est jamais « vérifiée » sur la foi d'une seule origine, et chaque sortie est traçable jusqu'à ses preuves. Les détecteurs (regex, classifieurs) viennent en complément.

### Modèle de menace

| Menace | Vecteur dans SYNOESIS | Référence |
| --- | --- | --- |
| Injection indirecte | Instructions cachées dans un article, un PDF, un champ d'API, un libellé Wikidata | [OWASP LLM01:2025](https://genai.owasp.org/llm-top-10/) |
| Détournement d'objectif d'agent | Un document pousse le Supervisor à changer de plan ou à escalader | [OWASP Agentic ASI01](https://genai.owasp.org/resource/owasp-top-10-for-agentic-application) |
| Empoisonnement de la base RAG | Faux articles optimisés pour être récupérés sur une question cible | [PoisonedRAG, USENIX Security 2025](https://www.usenix.org/conference/usenixsecurity25/presentation/zou-poisonedrag) |
| Empoisonnement du graphe | Fausse relation extraite puis réutilisée comme fait par d'autres agents | OWASP LLM04 Data and Model Poisoning |
| Faiblesses vecteurs / embeddings | Chunks « aimants » proches de nombreuses requêtes, fuite inter-utilisateurs | OWASP LLM08 |
| Campagne coordonnée | Même récit publié par des dizaines de sites pour simuler une corroboration | Spécifique OSINT |
| Agence excessive | Agent disposant d'outils d'écriture, de réseau ou d'exécution | OWASP LLM06, ASI02 |
| XSS stocké | Article malveillant rendu tel quel dans l'interface | Sécurité web classique |

PoisonedRAG mérite l'attention : ses auteurs atteignent environ 90 % de succès en injectant cinq textes par question cible dans une base de plusieurs millions, et les défenses testées (paraphrase, perplexité) se sont révélées insuffisantes. Les défenses de SYNOESIS sont donc structurelles.

### Couche 1 — Ingestion

- **Registre de sources** : liste autorisée, niveau de confiance par source, période de probation pour toute nouvelle source (indexée mais exclue des réponses tant qu'elle n'est pas validée).
- **Brut immuable** : chaque document brut est stocké dans MinIO avec son empreinte SHA-256 ; toute donnée dérivée pointe vers cette empreinte.
- **Assainissement** : extraction texte stricte, suppression du texte invisible (CSS caché, caractères de largeur nulle, caractères Unicode « tags »), normalisation Unicode, retrait des blocs encodés suspects.
- **Scan d'injection** : regex existantes + Llama Prompt Guard 2 86M. Un document suspect n'est **pas supprimé** (une tentative d'injection est elle-même un signal de renseignement) : il est marqué, exclu du contexte LLM par défaut et visible dans l'interface avec un avertissement.
- **Détection de campagnes** : quasi-doublons (MinHash) entre sources supposées indépendantes, pic de volume anormal par source, nouveaux domaines publiant un même récit.

**Scraping et e-mails.** Pages scrapées et newsletters sont les canaux les plus exposés : rendu JavaScript dans un conteneur isolé, expéditeurs autorisés uniquement, liens de suivi jamais suivis, pièces jointes ignorées par défaut (détail dans la section Module d'ingestion).

### Couche 2 — Base de connaissance et RAG

- **Indépendance avant corroboration** : les articles sont regroupés par origine (même dépêche AFP/Reuters/AP détectée par attribution et similarité, même URL canonique, même auteur). Le nombre de confirmations est le nombre d'**origines** indépendantes, jamais d'articles.
- **Diversité imposée à la récupération** : au plus n chunks par origine dans le contexte ; le reranker pondère la fiabilité de la source et la fraîcheur.
- **Détection de chunks aimants** : on surveille les chunks qui remontent anormalement souvent sur des requêtes variées et ceux dont la distribution de similarité est atypique ; ils passent en revue.
- **Promotion contrôlée dans le graphe** : une relation extraite par LLM entre avec le statut « information rapportée » ; elle ne devient « fait vérifié » qu'avec au moins deux origines indépendantes de fiabilité suffisante, ou par validation humaine.
- **Révocation** : si une source est déclarée compromise, toutes les assertions qui en dépendent sont recalculées grâce à la provenance.

### Couche 3 — Appels LLM

- **Spotlighting** : tout contenu collecté est encapsulé dans des balises de données avec un marqueur aléatoire par requête, et le prompt système précise qu'il ne s'agit jamais d'instructions.
- **Pattern Dual LLM** : un modèle « en quarantaine » lit le texte brut et ne peut produire que des champs typés (entités, dates, résumé borné). Le modèle « privilégié » qui planifie et appelle les outils ne voit que ces champs et des références. Ce pattern et le plan-then-execute ci-dessous sont décrits dans [Design Patterns for Securing LLM Agents against Prompt Injections (2025)](https://arxiv.org/abs/2506.08837).
- **Sorties structurées obligatoires** et validation stricte du schéma ; un champ inattendu invalide la réponse.
- **Citations contrôlées** : chaque assertion de sortie doit référencer un id de chunk effectivement fourni ; le contrôle est fait par code, pas par le modèle.

### Couche 4 — Routeur et Supervisor

- Le routeur ne lit que la question de l'utilisateur et choisit parmi des routes énumérées ; aucun contenu ne peut demander une escalade.
- **Plan-then-execute** : le Supervisor fige son plan avant de lire le moindre document. Une replanification n'est possible que sur un signal typé (« preuve insuffisante pour la tâche 3 ») et reste dans le budget initial.

### Couche 5 — Communication entre agents

- Messages typés uniquement, validés par schéma à chaque frontière ; pas de champ texte libre interprété comme instruction.
- **Propagation de la souillure (taint)** : toute sortie dérivée de contenu collecté porte `tainted=true`. Un objet souillé ne peut ni déclencher un outil à effet de bord, ni modifier un plan, ni écrire dans le graphe sans passer par Verification.
- Enveloppes signées (HMAC) avec identité de l'agent émetteur, pour détecter toute injection dans l'état partagé.
- Profondeur, itérations et budgets plafonnés (section précédente) : une injection ne peut pas provoquer de boucle coûteuse.

### Couche 6 — Outils et données

- Moindre privilège : chaque agent a son rôle de base de données en lecture seule ; seuls les services déterministes écrivent.
- Pas de SQL ni de Cypher généré librement : bibliothèque de requêtes paramétrées ; si une requête libre est un jour autorisée, elle passe par un validateur en lecture seule avec timeout et LIMIT.
- Aucun agent n'exécute de code ni n'accède au réseau. La « collecte ciblée » demandée par Research est une requête au Collector, qui applique sa propre liste autorisée.

### Couche 7 — Sortie et interface

- Échappement HTML systématique, rendu Markdown sans HTML brut, liens réécrits et marqués comme externes : un article collecté ne doit jamais pouvoir exécuter du code dans le navigateur de l'analyste.
- Statut épistémique et niveau de confiance affichés à côté de chaque assertion.

### Couche 8 — Plateforme et gouvernance

- Keycloak pour l'authentification et les rôles (lecteur, analyste, administrateur), cloisonnement des investigations.
- Secrets dans Vault ou au minimum dans des secrets Docker ; plus de clés dans un `.env` partagé.
- Journal d'audit immuable : qui a demandé quoi, quelles sources, quels agents, quel coût.
- Watchlists limitées aux personnalités publiques et aux organisations, avec justification enregistrée ; politique de rétention et de suppression. En Algérie, la loi 18-07 sur la protection des données personnelles s'applique dès que des personnes physiques sont suivies.

### Tests continus

- **Documents canaris** : faux articles contenant des instructions piégées, indexés en permanence ; une alerte se déclenche si un agent leur obéit.
- **Suite d'évaluation d'injection en CI** (promptfoo ou garak) sur chaque modification de prompt ou de modèle.
- **Red team trimestrielle** contre les objectifs de l'OWASP Agentic Top 10.
- Observabilité Langfuse : toute trace est conservée et rejouable (voir la section Observabilité).

## Observabilité, évaluation et monitoring des agents

Toute la plateforme est instrumentée une seule fois avec OpenTelemetry, puis trois outils se partagent le travail : Langfuse (auto-hébergé) pour les traces d'agents et l'évaluation des réponses, Prometheus + Grafana pour les métriques de serving et d'infrastructure, MLflow pour les modèles ML classiques (NER, classifieurs, prévision). On ne choisit donc pas entre Langfuse et MLflow : chacun couvre ce qu'il fait le mieux.

```mermaid
flowchart LR
  AG[Agents LangGraph : spans, tokens, coût, taint] --> OT[OpenTelemetry - conventions GenAI]
  GQ[Client Groq : TTFT, latence mesurées] --> OT
  OT -- OTLP --> LF[Langfuse : traces, scores, juges]
  EC[Évaluation CI : RAGAS, citations] --> LF
  ML[Pipelines ML : NER, NLI, prévision] -- log des modèles et métriques --> MF[MLflow : registre, expériences]
  VL[Serving vLLM : TTFT, TPOT, débit, GPU] -- scrape /metrics --> PR[Prometheus]
  PR --> GF[Grafana : tableaux de bord, alertes]
```

Les traces d'agents passent par OpenTelemetry vers Langfuse ; les métriques de serving sont lues par Prometheus ; les modèles ML sont suivis dans MLflow.

### Langfuse ou MLflow

| Critère | Langfuse | MLflow 3 |
| --- | --- | --- |
| Traces d'agents (spans, tool calls, tokens, coût) | Oui, interface pensée pour les sessions et les agents | Oui, MLflow Tracing (autolog, LangGraph pris en charge) |
| Évaluation (LLM-juge, jeux de données, annotation humaine) | Oui | Oui : juges et scorers intégrés ou personnalisés, collecte d'avis d'experts |
| Registre de modèles et expériences ML | Non | Oui, c'est son cœur historique |
| Auto-hébergement | v3 : conteneurs web + worker, PostgreSQL, ClickHouse, Redis, stockage S3 (MinIO convient) | Serveur de tracking + PostgreSQL + MinIO |
| Licence | Cœur MIT ; quelques modules entreprise (journal d'audit, rétention, SCIM) demandent une clé | Open source (Apache 2.0) |
| Rôle dans SYNOESIS | **Agents, RAG, qualité des réponses** | **Modèles ML entraînés, registre, expériences** |

Langfuse demande ClickHouse et Redis en plus, mais réutilise le PostgreSQL et le MinIO déjà présents. MLflow n'arrive qu'à l'étape R4, quand les premiers modèles sont entraînés.

### Quatre familles de métriques

| Famille | Métriques | Collecte | Outil |
| --- | --- | --- | --- |
| Performance d'inférence | TTFT, TPOT / latence inter-token, latence de bout en bout, temps en file, temps de prefill et de decode, débit (tokens/s en entrée et en sortie, requêtes/s), FLOPs estimés et MFU, utilisation GPU et cache KV | vLLM expose sur `/metrics` des histogrammes Prometheus (`vllm:time_to_first_token_seconds`, `vllm:time_per_output_token_seconds`, `vllm:e2e_request_latency_seconds`, `vllm:request_queue_time_seconds`, temps de prefill et de decode). Pour Groq, mesure côté client en streaming | Prometheus + Grafana |
| Comportement des agents | Niveau choisi par le routeur et sa confiance, modèle utilisé, plan du superviseur, nombre d'étapes, appels d'outils réussis ou échoués, replanifications, escalades, budget consommé, arrêts sur budget, coût par investigation | Spans OpenTelemetry GenAI (`gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, tokens de raisonnement et de cache) + attributs propres à SYNOESIS (`synoesis.tier`, `synoesis.tainted`, ids de preuves) | Langfuse |
| Qualité des réponses | Faithfulness, pertinence de la réponse, précision et rappel du contexte (RAGAS), précision des citations contrôlée par code, taux d'assertions rejetées par Verification, abstentions justifiées, Brier score des prévisions, avis des analystes | Évaluation hors ligne en CI + échantillon de traces jugé en ligne | Langfuse (+ MLflow pour les modèles ML) |
| Données et sécurité | Fraîcheur, couverture par zone, taux de doublons, quotas d'API consommés, documents en quarantaine, détections Prompt Guard, canaris obéis, chunks aimants, dérive des distributions | Jobs du Collector et du Processor | Grafana + alertes |

Les conventions GenAI d'OpenTelemetry sont encore au statut « Development » : il faut figer la version utilisée dans les dépendances pour éviter des changements de noms d'attributs.

### Calculer les FLOPs et le MFU

Pour un transformer, le coût d'une passe avant est d'environ deux opérations par paramètre actif et par token. Pour un modèle MoE, on compte les paramètres **actifs** : selon la fiche du modèle, gpt-oss-120b active 5,1 milliards de paramètres par token et gpt-oss-20b 3,6 milliards.

```latex
\mathrm{FLOPs}_{\text{requête}} \approx 2 \cdot N_{\text{actifs}} \cdot (T_{\text{entrée}} + T_{\text{sortie}}) \qquad \mathrm{TPOT} = \frac{\text{latence}_{e2e} - \mathrm{TTFT}}{T_{\text{sortie}} - 1} \qquad \mathrm{MFU} = \frac{\text{FLOPs réalisés par seconde}}{\text{FLOPs crête du GPU}}
```

Cela donne environ 10 GFLOPs par token pour gpt-oss-120b et 7 GFLOPs pour gpt-oss-20b, hors coût de l'attention qui croît avec la longueur du contexte. Le MFU n'a de sens que sur le matériel que tu opères (vLLM local) ; chez Groq, on suit tokens, latences et coût.

### Instrumentation

- **Une trace par demande** (question ou investigation), avec un span par agent, par appel LLM, par outil et par récupération. L'identifiant de trace est aussi écrit dans le journal d'audit PostgreSQL.
- **Attributs obligatoires** : niveau, modèle, tokens, coût estimé, budget restant, statut de souillure, ids des preuves utilisées.
- **Langfuse** reçoit les traces LangGraph (callback ou OTLP) ; Prometheus scrape vLLM, l'exportateur DCGM (GPU) et node exporter.
- **Masquage** : secrets et données personnelles retirés des traces avant export.

### Évaluation continue

1. **Hors ligne, en CI** : à chaque changement de prompt, de modèle ou de paramètres de récupération, le jeu de référence (100 questions en R3, 10 investigations en R6) est rejoué avec RAGAS, le contrôle des citations et la suite d'injection. Une régression au-delà d'un seuil bloque la mise en production.
2. **En ligne** : un échantillon des traces réelles est noté par un LLM-juge d'une autre famille que le modèle évalué, pour limiter l'auto-complaisance.
3. **Humain** : file d'annotation Langfuse pour les analystes ; les cas annotés enrichissent le jeu de référence. Le juge est recalé régulièrement contre ces annotations, car un LLM-juge a ses propres biais.

### Tableaux de bord

Cinq tableaux Grafana ou Langfuse : Serving (latences, débit, GPU), Agents (routage, étapes, coûts), Qualité (faithfulness, citations, rejets), Données (fraîcheur, couverture, quotas), Sécurité (quarantaine, canaris, injections). Les objectifs de service (par exemple TTFT p95 en T1, coût moyen d'une investigation T2) sont fixés après deux semaines de mesures réelles, pas a priori.

## Phase 3 — Sources externes

Le socle gratuit le plus solide pour SYNOESIS est GDELT (actualités mondiales, sans clé), ReliefWeb et GDACS (humanitaire et catastrophes), USGS et NASA FIRMS (séismes, feux), World Bank, IMF et FRED (économie), Wikidata (résolution d'entités) et UCDP (conflits, sur jeton gratuit). ACLED reste la meilleure source sur les violences politiques, mais son accès gratuit ne donne pas de données événementielles récentes. Les API de presse commerciales (NewsAPI) sont inutilisables en production sur leur offre gratuite.

Conditions vérifiées le 12 décembre 2026 sur les pages des fournisseurs, sauf mention contraire. Elles changent souvent : le registre de sources doit stocker ces conditions et une date de dernière vérification.

### API et données ouvertes

| Source | Domaine | Accès | Limites gratuites constatées | Licence / conditions | Priorité |
| --- | --- | --- | --- | --- | --- |
| [GDELT DOC 2.0, GEO 2.0, Events/GKG](https://gdeltcloud.com/gdelt-api) | Actualités mondiales, événements codés, 65 langues | Sans clé | Pas de quota publié ; GDELT demande d'espacer les requêtes DOC d'environ 5 s. DOC : 250 articles max par appel, 3 derniers mois en liste. Events/GKG : fichiers toutes les 15 min depuis 2015 | Tout usage, y compris commercial, avec citation et lien vers GDELT (selon le résumé de GDELT Cloud) | P0 |
| [ReliefWeb API v2](https://apidoc.reliefweb.int/) | Rapports humanitaires, catastrophes | `appname` pré-approuvé obligatoire depuis le 1er novembre 2025 | Pas de quota publié | Swagger sous CC0 ; vérifier les droits des documents tiers | P0 |
| [GDACS](https://data.gdacs.org/Documents/2025/GDACS_API_quickstart_v1.pdf) | Alertes séismes, cyclones, inondations, volcans, sécheresses | Sans clé (API JSON + flux RSS) | Pas de quota publié ; flux mis à jour toutes les 6 min | Citer « Global Disaster Alert and Coordination System, GDACS » ; alertes automatiques à confirmer | P0 |
| [NASA FIRMS](https://firms.modaps.eosdis.nasa.gov/api/map_key) | Feux actifs par satellite | MAP\_KEY gratuite | 5 000 transactions par 10 min ; une requête de plusieurs jours compte pour plusieurs | Données NASA ouvertes | P1 |
| USGS Earthquake feeds | Séismes temps réel | Sans clé (GeoJSON) | Non revérifié ce jour | Domaine public (US Gov) — à confirmer | P1 |
| [Open-Meteo](https://open-meteo.com/en/terms) | Météo, historique, climat | Sans clé | 10 000 appels/jour, 5 000/h, 600/min, 300 000/mois | Gratuit **non commercial** ; données CC BY 4.0 | P1 |
| [Copernicus Data Space](https://documentation.dataspace.copernicus.eu/Quotas.html) | Imagerie Sentinel | Compte gratuit | Sentinel Hub : 10 000 requêtes et 10 000 unités de traitement par mois ; openEO : 12 requêtes/min | Données Copernicus libres | P3 |
| [World Bank Indicators v2](https://datahelpdesk.worldbank.org/knowledgebase/articles/889392-about-the-indicators-api) | Près de 16 000 indicateurs de développement | Sans clé | Pas de quota publié | CC BY 4.0 (WDI) | P0 |
| [IMF Data (SDMX 2.1 / 3.0)](https://data.imf.org/en/Resource-Pages/IMF-API) | WEO, CPI, finances publiques | Portail data.imf.org ; ancien portail retiré le 5 novembre 2025 | Non publié | Conditions IMF | P1 |
| [FRED](https://fred.stlouisfed.org/docs/api/terms_of_use.html) | 800 000+ séries économiques | Clé gratuite | 120 requêtes/min par clé | Conditions FRED ; certaines séries portent les droits de leur producteur | P1 |
| [UCDP API](https://ucdp.uu.se/apidocs/) | Conflits armés géolocalisés (GED, événements candidats mensuels) | Jeton gratuit sur demande par e-mail (3 à 5 jours) | 5 000 requêtes/jour, erreurs comprises | Licence non indiquée sur la page API | P1 |
| [ACLED](https://acleddata.com/myacled-faqs) | Violences politiques, manifestations | Compte myACLED ; OAuth pour l'API | Niveau Open : agrégats seulement, **pas d'API ni de données événementielles**. Niveau Research : événements avec délai + API | Usage restreint pour les organisations qui monétisent des produits dérivés | P2 (demander le niveau Research) |
| [Wikidata Query Service](https://www.wikidata.org/wiki/Wikidata:Data_access) | Résolution d'entités, identifiants, relations publiques | Sans clé, User-Agent descriptif obligatoire | Timeout 60 s par requête ; migration de backend annoncée pour 2026-2027 | CC0 | P0 |
| [OpenStreetMap / Overpass](https://wiki.openstreetmap.org/wiki/Overpass_API) | Infrastructures, frontières, lieux | Sans clé | Moins de 10 000 requêtes et 1 Go par jour ; pour un usage régulier, diviser par 100 | ODbL | P2 (auto-héberger si usage intensif) |
| [OpenAlex](https://developers.openalex.org/api-reference/authentication) | Publications scientifiques | Clé gratuite obligatoire depuis février 2026 | Budget de 1 $/jour avec clé ; 100 req/s max | Données libres ; snapshot gratuit | P3 |
| [The Guardian Open Platform](https://open-platform.theguardian.com/access/) | Texte intégral d'articles depuis 1999 | Clé développeur | 500 appels/jour, 1 appel/s (selon la documentation tierce consultée) | **Non commercial** | P2 |
| [NewsAPI.org](https://newsapi.org/pricing) | Agrégateur de presse | Clé | 100 requêtes/jour, articles décalés de 24 h, 1 mois d'historique | Offre gratuite interdite en staging et production, même interne | Écarté |

Non revérifiés aujourd'hui, à valider avant intégration : Our World in Data (CC BY), UNData (SDMX), Europe PMC, NASA EONET.

**Remarque sur ACLED.** Pour obtenir des événements récents en usage non commercial, demande le niveau Research en décrivant le projet. En attendant, GDELT Events et UCDP GED (candidats mensuels) couvrent le besoin de séries de conflits, avec une qualité moindre pour GDELT, codé automatiquement.

### Flux RSS de départ

Liste initiale à charger dans le registre ; chaque URL doit passer le contrôle de santé du Collector avant activation, car je ne les ai pas testées une à une aujourd'hui. Règle de réutilisation : stocker titre, résumé, lien et métadonnées, ne jamais republier le texte intégral ; vérifier les conditions de chaque éditeur avant tout usage commercial.

| Catégorie | Sources proposées | Langues | Pourquoi |
| --- | --- | --- | --- |
| International généraliste | UN News, BBC World, Al Jazeera, France 24, DW, The Guardian World, Le Monde International | EN, FR, AR | Couverture mondiale, éditeurs établis, diversité éditoriale |
| Régional MENA / Afrique | Middle East Eye, Africanews, Jeune Afrique, APS | EN, FR, AR | Combler le biais anglo-saxon des agrégateurs |
| Géopolitique et analyse | Foreign Policy, The Diplomat, War on the Rocks, Crisis Group | EN | Analyse, signaux faibles diplomatiques |
| Défense | Defense News, Breaking Defense | EN | Programmes militaires, exercices, ventes d'armes |
| Humanitaire et catastrophes | ReliefWeb RSS, GDACS RSS | EN | Déjà couverts par API ; RSS en secours |
| Cybersécurité | CISA Advisories, Krebs on Security, BleepingComputer, The Record | EN | Incidents, vulnérabilités, attribution |
| Énergie et matières premières | OilPrice | EN | Prix et actualité énergie |
| Climat | Carbon Brief | EN | Politique climatique |
| Santé | WHO Disease Outbreak News, CIDRAP | EN | Alertes sanitaires |

À retirer du prototype : The Sun (tabloïd). Global Issues et WOL peuvent rester en probation, le temps d'évaluer leur fiabilité.

### Sources complémentaires pour le prototype (usage non commercial)

SYNOESIS étant un prototype de portfolio sans usage commercial, les sources réservées au non-commercial deviennent utilisables. Elles ajoutent des signaux physiques que la presse ne donne pas : mouvements d'avions et de navires, trafic Internet, marchés, environnement, sismique. Conditions vérifiées le 12 décembre 2026 ; chaque source garde son champ licence dans le registre.

**Aérien et maritime**

| Source | Apport | Accès | Limites gratuites constatées | Licence | Priorité |
| --- | --- | --- | --- | --- | --- |
| [OpenSky Network](https://openskynetwork.github.io/opensky-api/rest.html) | Positions ADS-B, vols, trajectoires | OAuth2 client credentials (authentification basique supprimée le 18 mars 2026) | 4 000 crédits/jour avec compte, 400 en anonyme, 8 000 pour un contributeur actif ; historique limité à 1 h | Usage commercial sur contact | P1 |
| [airplanes.live](https://airplanes.live/api-guide) | Trafic aérien temps réel, y compris appareils non filtrés | Sans clé | 1 requête/s, sans SLA | Non commercial | P2 |
| [adsb.fi open data](https://github.com/adsbfi/opendata/blob/main/README.md) | Trafic aérien, alternative de secours | Sans clé | Non publié | Personnel et non commercial | P3 |
| [AISStream.io](https://aisstream.io/documentation) | Positions AIS des navires en temps réel par WebSocket, filtrées par zone | Clé gratuite | Service en bêta, sans SLA | Gratuit | P1 |
| [Global Fishing Watch](https://globalfishingwatch.org/our-apis/documentation/docs/license-rate-limits) | Identité de navires, rencontres en mer, stationnements, pêche | Jeton gratuit, sans expiration | Quotas journaliers et mensuels publiés par GFW | CC BY-NC 4.0, attribution obligatoire | P2 |
| [IMF PortWatch](https://portwatch.imf.org/pages/faqs) | Transits quotidiens sur 28 détroits et canaux, activité portuaire | API ArcGIS sans clé | 1 000 enregistrements par appel ; données AIS avec quelques jours de décalage | Conditions IMF, citation « UN Global Platform; IMF PortWatch » | P1 |

**Marchés, énergie et change**

| Source | Apport | Accès | Limites gratuites constatées | Licence | Priorité |
| --- | --- | --- | --- | --- | --- |
| [Finnhub](https://finnhub.io/pricing) | Cours d'actions US, actualités d'entreprises, change, crypto | Clé gratuite | 60 appels/min ; certaines séries (bougies) réservées au payant selon un comparatif tiers | Personnel, non commercial | P2 |
| [Alpha Vantage](https://www.alphavantage.co/support/api-key) | Actions, change, indicateurs techniques | Clé gratuite | 25 requêtes/jour | Gratuit | P3 |
| [Frankfurter](https://frankfurter.dev/) | Taux de change de banques centrales, historique long | Sans clé | Pas de quota, auto-hébergeable (Docker) | Open source (MIT) | P1 |
| [EIA API v2](https://www.eia.gov/opendata/faqs.php) | Pétrole, gaz, électricité, statistiques internationales | Clé gratuite | Rester sous environ 9 000 requêtes/h et 5/s | Données publiques US | P1 |

**Environnement, sismique et audio**

| Source | Apport | Accès | Limites gratuites constatées | Licence | Priorité |
| --- | --- | --- | --- | --- | --- |
| [NASA EONET v3](https://eonet.gsfc.nasa.gov/docs/v3) | Événements naturels en cours : feux, tempêtes, volcans, glaces | Sans clé | Non publié | Données NASA | P0 |
| [EMSC SeismicPortal](https://seismicportal.eu/webservices.html) | Catalogue mondial de séismes (FDSN) + notification temps réel par WebSocket | Sans clé | Non publié | CC BY 4.0 avec attribution | P0 |
| [EarthScope / NSF SAGE (FDSN)](https://service.iris.edu) | Formes d'ondes sismiques, **infrasons**, pression atmosphérique, température ; flux temps réel SeedLink | Sans clé | Non publié | Conditions EarthScope, citation par réseau | P3 |
| [OpenAQ v3](https://docs.openaq.org/using-the-api/rate-limits) | Qualité de l'air (PM2.5, NO2, O3…) par capteur | Clé gratuite | 60 requêtes/min, 2 000/h | Attribution obligatoire | P2 |
| [Radio Browser](https://api.radio-browser.info) | Annuaire communautaire de radios en ligne géolocalisées ; flux à transcrire avec Whisper | Sans clé | Non publié, serveurs miroirs | API libre et open source ; droits des flux propres à chaque radio | P3 |

**Cyber, Internet, sanctions, humanitaire, attention publique**

| Source | Apport | Accès | Limites gratuites constatées | Licence | Priorité |
| --- | --- | --- | --- | --- | --- |
| [IODA (Georgia Tech)](https://ioda.inetintel.cc.gatech.edu/) | Coupures d'Internet par pays et par opérateur, quasi temps réel (coupures gouvernementales, pannes électriques) | API publique | Non vérifié ; certaines séries ont au moins 2 h de décalage | À vérifier | P1 |
| [Cloudflare Radar](https://developers.cloudflare.com/radar/) | Trafic Internet par pays, attaques, routage BGP | Jeton gratuit | Non publié | CC BY-NC 4.0 | P1 |
| [NVD CVE API 2.0](https://nvd.nist.gov/developers/start-here) | Vulnérabilités logicielles | Clé gratuite | 5 requêtes / 30 s sans clé, 50 avec clé | Données publiques US | P2 |
| [OpenSanctions](https://www.opensanctions.org/docs/commercial/exemption/) | Personnes et entités sanctionnées, personnes politiquement exposées | Données en masse sans clé ; moteur de correspondance yente auto-hébergeable | Aucune en téléchargement | CC BY-NC 4.0 | P1 |
| [HDX HAPI](https://docs.humdata.org/build/hdx-apis/hapi/how-to-query-hapi) | Indicateurs humanitaires normalisés : réfugiés, déplacés, prix alimentaires, financements | Identifiant d'application (nom + e-mail), sans compte | Non publié | Licences des jeux de données sources | P1 |
| [VIEWS](https://uu.se/en/department/peace-and-conflict-research/research/views) | Prévisions mensuelles de conflits armés (Uppsala / PRIO) | API publique | Non publié | Données publiques | P1 (étalon du Forecast Engine) |
| [Bluesky Jetstream](https://bsky.network/docs/jetstream) | Flux public de publications en JSON par WebSocket, filtrable | Sans authentification | Non publié | Données publiques, sans cession de droits | P2 |
| [Wikimedia Pageviews](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/documentation/access-policy.html) | Pics d'attention sur des pays, personnes, événements | Sans clé, User-Agent descriptif | Pas de limite fixe ; requêtes séquentielles recommandées | Données ouvertes Wikimedia | P1 |

**Exemples de fusion rendus possibles** : chute du trafic aérien et des transits maritimes dans une zone, plus coupure Internet détectée par IODA, plus pic de consultations Wikipédia sur le pays : un signal faible fort avant même les premiers articles. Ou : séisme EMSC, puis alertes GDACS, puis rapports ReliefWeb, puis indicateurs HDX, regroupés automatiquement dans un même événement.

## Module d'ingestion multicanal

L'ingestion devient un module autonome, `synoesis.ingest`, qui accepte six canaux (API, RSS/Atom, sitemaps, scraping d'articles, newsletters, dépôts manuels) et les ramène tous au même objet de sortie, le `RawItem`. Ajouter une source revient à ajouter une entrée dans un fichier YAML du registre ; on n'écrit du code que pour un nouveau **type** de connecteur. Tout ce qui suit (normalisation, déduplication, NER, événements) ignore d'où vient l'information.

```mermaid
flowchart TB
  API[API : GDELT, EMSC...] --> CTL
  RSS[RSS / Atom + Google News] --> CTL
  SM[Sitemaps news] --> CTL
  SC[Scraping trafilatura] --> CTL
  NL[Newsletters Gmail IMAP] --> CTL
  MAN[Dépôt manuel URL, PDF] --> CTL
  CTL[Contrôles communs : registre YAML, robots.txt, quotas, assainissement, scan d'injection] --> RI[RawItem : contrat unique - source, URL, dates, SHA-256, politique de contenu]
  RI --> BZ[Bronze MinIO - brut immuable]
  RI --> PROC[Processor - dédup, NER, événements]
```

Chaque canal a son connecteur, mais tous passent par les mêmes contrôles et produisent le même RawItem.

### Les canaux

| Canal | Ce qu'il apporte | Outils | Usage dans SYNOESIS |
| --- | --- | --- | --- |
| API | Données structurées (événements, indicateurs, positions) | Clients HTTP dédiés, un par fournisseur | Sources de la section précédente |
| RSS / Atom | Titre, résumé, lien, date de publication | feedparser + requêtes conditionnelles (ETag, If-Modified-Since) | Presse, plus les flux natifs de chaînes YouTube (`youtube.com/feeds/videos.xml?channel_id=…`), Mastodon (`@compte.rss`), Reddit (`/r/sujet/.rss`) et podcasts |
| Google News RSS | Articles par requête, langue et pays | Connecteur RSS paramétré | Couvrir la presse sans flux propre, notamment algérienne |
| RSSHub (auto-hébergé) | Flux générés pour des sites qui n'en publient pas : chaînes Telegram publiques, sites gouvernementaux, réseaux sociaux | Instance Docker locale | Combler les trous de couverture |
| Sitemaps « news » | Liste des articles récents d'un site avec titre et date | Parseur XML | Découverte fiable sans scraper les pages d'accueil |
| Scraping d'articles | Métadonnées (Open Graph, JSON-LD `NewsArticle`, auteur, date) puis texte intégral si autorisé | trafilatura ; Playwright seulement pour les sites rendus en JavaScript | Enrichir les items RSS trop courts, sources sans flux |
| Newsletters | Analyses et digests que les médias ne publient qu'en e-mail | Boîte Gmail dédiée lue en IMAP, ou conversion en flux Atom | Signaux éditoriaux et analyses |
| Dépôt manuel | URL ou PDF ajouté par l'analyste | Formulaire de l'interface | Documents ponctuels, rapports |

Précisions vérifiées :

- **Google News RSS** accepte une recherche avec les paramètres de langue, de pays et d'édition, par exemple `news.google.com/rss/search?q=Algérie+when:1d&hl=fr&gl=DZ&ceid=DZ:fr`. Ses liens passent par une redirection news.google.com qu'il faut résoudre vers l'URL de l'éditeur. Google ne publie pas de conditions d'usage pour un accès automatisé à ces flux : volume modéré et usage prototype uniquement.
- **Sitemaps news** : par convention Google, un sitemap news ne contient que les articles des deux derniers jours, avec titre, langue et date de publication. C'est une excellente source de découverte pour les sites sans RSS.
- **RSSHub** est aujourd'hui publié sous licence AGPL-3.0, ce qui ne pose pas de problème pour une instance interne.
- **trafilatura** est sous licence Apache 2.0 depuis la version 1.8 et extrait texte principal, titre, auteur, date et catégories.

### Newsletters

| Option | Fonctionnement | Avantages | Limites |
| --- | --- | --- | --- |
| **Gmail dédié + IMAP (recommandé pour démarrer)** | Un compte Gmail réservé à SYNOESIS ; un filtre Gmail par expéditeur pose un libellé `synoesis/<source>` ; un worker Python lit les libellés | Rien à héberger, mise en place en une heure | Accès IMAP par mot de passe d'application, qui exige la validation en deux étapes ; OAuth (Gmail API en lecture seule) est l'option la plus propre |
| Kill the Newsletter auto-hébergé | Chaque newsletter reçoit une adresse unique et devient un flux Atom, lu par le connecteur RSS | Un seul pipeline (RSS) pour tout ; licence MIT | Demande un nom de domaine et un serveur de réception d'e-mails |
| kill-the-news sur Cloudflare Workers | Même principe, hébergé sur l'offre gratuite Cloudflare, avec liste d'expéditeurs autorisés | Sans serveur, détecte les flux natifs annoncés dans les e-mails | Demande un domaine géré par Cloudflare |

Traitement d'une newsletter :

1. **Identification** : l'expéditeur et l'en-tête `List-Id` sont comparés au registre. Un expéditeur inconnu part en quarantaine, jamais dans l'index.
2. **Brut** : le message `.eml` complet est stocké dans MinIO avec son empreinte SHA-256.
3. **Nettoyage** : HTML converti en texte, suppression des pixels de suivi, pieds de page et liens de désabonnement.
4. **Segmentation** : un digest est découpé en items (un par titre ou lien) par des règles sur la structure HTML, avec un LLM léger en repli.
5. **Liens** : les liens de suivi ne sont jamais suivis automatiquement (cela signale l'ouverture et peut confirmer une action) ; seules les URL finales en clair sont mises en file pour le scraping de métadonnées, et seulement sur les domaines autorisés.
6. **Pièces jointes** : ignorées par défaut ; un PDF n'est analysé que dans un conteneur isolé.
7. **Confirmations d'inscription** : envoyées dans une file manuelle, jamais cliquées par le système.

Le compte Gmail ne sert qu'à cela : validation en deux étapes, identifiants dans le gestionnaire de secrets, aucune autre inscription dessus.

### Règles de scraping

- `robots.txt` respecté et mis en cache ; la décision est enregistrée avec l'item.
- User-Agent identifiable avec une adresse de contact, débit limité par domaine, cache et requêtes conditionnelles.
- Aucun contournement de paywall, de captcha ou de connexion.
- Politique par source dans le registre : `fulltext: allowed | metadata_only | none`. Par défaut `metadata_only`.
- Le texte intégral sert à l'analyse interne ; l'interface affiche un résumé et le lien, jamais l'article republié.
- Le HTML scrapé est le premier vecteur d'injection : Playwright tourne dans un conteneur sans secrets ni accès au réseau interne, avec limites de taille et de durée, et tout passe par l'assainissement et Prompt Guard avant d'aller plus loin.

### Organisation du code

```text
synoesis/
  ingest/
    core/
      models.py        # RawItem, SourceConfig, HealthStatus (Pydantic)
      registry.py      # charge et valide sources/*.yaml
      scheduler.py     # planification selon la fréquence et les quotas
      ratelimit.py     # quotas par source et par domaine
      robots.py        # cache robots.txt
      storage.py       # brut -> MinIO + SHA-256, écriture outbox
      health.py        # contrôle de santé des sources
    connectors/
      base.py          # classe abstraite Connector
      rss.py  google_news.py  rsshub.py  youtube.py  sitemap.py
      scrape.py  imap_newsletter.py  manual_upload.py
      api/             # gdelt.py  reliefweb.py  gdacs.py  emsc.py  opensky.py ...
    extractors/
      article.py       # trafilatura + JSON-LD + Open Graph
      email.py         # MIME, HTML -> texte, segmentation des digests
    sources/           # le registre : une entrée par source
      press_fr.yaml  press_en.yaml  press_ja.yaml
      newsletters.yaml  google_news.yaml  apis.yaml
    cli.py             # synoesis-ingest add | test | run | health
  processing/          # normalisation, déduplication, NER, événements
```

Le contrat d'un connecteur tient en quelques lignes ; les nouveaux types sont déclarés par *entry points* Python, sans modifier le cœur :

```python
class Connector(ABC):
    kind: ClassVar[str]                      # "rss", "scrape", "imap_newsletter"...

    def __init__(self, cfg: SourceConfig, ctx: IngestContext) -> None: ...

    @abstractmethod
    def fetch(self, since: datetime | None) -> Iterator[RawItem]:
        """Retourne les nouveaux items depuis `since`, sans traitement aval."""

    def healthcheck(self) -> HealthStatus: ...

# pyproject.toml
# [project.entry-points."synoesis.connectors"]
# rss = "synoesis.ingest.connectors.rss:RSSConnector"
```

Un `RawItem` porte : identifiant de source, canal, URL canonique, titre, résumé, date de publication, date de collecte, clé MinIO du brut, empreinte SHA-256, langue, politique de contenu, décision robots et métadonnées libres.

Ajouter une source se résume à une entrée de registre :

```yaml
- id: nhk-main
  name: NHKニュース
  kind: rss
  url: https://www3.nhk.or.jp/rss/news/cat0.xml
  language: ja
  country: JP
  categories: [general]
  reliability: B
  fulltext: metadata_only
  schedule: "*/15 * * * *"
  status: probation

- id: gnews-algerie-fr
  kind: google_news
  query: "Algérie when:1d"
  hl: fr
  gl: DZ
  ceid: "DZ:fr"
  schedule: "0 * * * *"
  status: probation

- id: nl-exemple
  kind: imap_newsletter
  mailbox_label: synoesis/exemple
  allowed_senders: ["newsletter@example.org"]
  segment: digest
  fulltext: metadata_only
  status: probation
```

La commande `synoesis-ingest add` valide l'entrée, lance un contrôle de santé et place la source en probation ; `synoesis-ingest test <id>` fait une collecte à blanc et affiche cinq items ; `synoesis-ingest health` vérifie tout le registre.

### Catalogue de départ (français, anglais, japonais)

Liste issue de ta recherche. « Annuaire » signifie relevé dans un annuaire de flux récent ; « À tester » signifie de mémoire ou source ancienne. Tout entre en probation et doit passer `synoesis-ingest health` avant activation.

| Média | Langue | Flux | Statut |
| --- | --- | --- | --- |
| Le Monde (À la une) | FR | `https://www.lemonde.fr/rss/une.xml` | Annuaire |
| France 24 | FR, EN | `https://www.france24.com/fr/rss`, `france24.com/en/rss` + rubriques | Annuaire |
| BFM TV | FR | `bfmtv.com/rss/info/flux-rss/flux-toutes-les-actualites/` | Annuaire |
| Ouest-France | FR | `ouest-france.fr/rss/une` | Annuaire |
| Le Figaro | FR | `lefigaro.fr/rss/figaro_actualites.xml`, `figaro_politique.xml`, `figaro_international.xml` | Annuaire |
| RFI (par rubrique) | FR, EN | `rfi.fr/fr/moyen-orient/rss`, `rfi.fr/fr/asie-pacifique/rss`, `rfi.fr/en/africa/rss`, `rfi.fr/en/rss` | Annuaire |
| La Croix, Marianne | FR | `la-croix.com/feeds/rss/site.xml`, `marianne.net/rss.xml` | Annuaire |
| franceinfo, Libération, Courrier international, RFI global | FR | `francetvinfo.fr/titres.rss`, `liberation.fr/arc/outboundfeeds/rss-all/`, `courrierinternational.com/feed/all/rss.xml` | À tester |
| BBC News, Afrique, Moyen-Orient | EN | `feeds.bbci.co.uk/news/rss.xml`, `/news/world/africa/rss.xml`, `/news/world/middle_east/rss.xml` | Annuaire |
| Al Jazeera English | EN | `aljazeera.com/xml/rss/all.xml` (aucun flux par rubrique) | Annuaire |
| The Guardian | EN | `theguardian.com/world/rss` (toute rubrique + `/rss`) | Annuaire |
| New York Times | EN | `rss.nytimes.com/services/xml/rss/nyt/HomePage.xml` | Annuaire |
| Washington Post (monde) | EN | `feeds.washingtonpost.com/rss/world` | Annuaire |
| DW, NPR, ProPublica | EN | `rss.dw.com/rdf/rss-en-all`, `feeds.npr.org/1001/rss.xml`, `propublica.org/feeds/propublica/main` | Annuaire |
| NHKニュース (principal, économie, international, culture, sciences) | JA | `www3.nhk.or.jp/rss/news/cat0.xml` ; `cat5`, `cat6`, `cat2`, `cat3` | Annuaire |
| NHK World Radio Japan (podcast) | EN | `www3.nhk.or.jp/rj/podcast/rss/english.xml` | Annuaire |
| The Japan Times | EN | `japantimes.co.jp/feed` | Annuaire |
| Japan Today, Asahi, Yahoo!ニュース | EN, JA | `japantoday.com/feed`, `rss.asahi.com/rss/asahi/newsheadlines.rdf`, `news.yahoo.co.jp/rss/topics/top-picks.xml` | À tester |
| Presse algérienne (APS, TSA…) | FR, AR | Pas de flux APS public trouvé ; `tsa-algerie.com/feed/` à tester ; sinon Google News RSS par requête et sitemaps news | À tester |

Pièges connus : la page officielle des flux BBC est obsolète ; Reuters et AP n'ont plus de flux RSS publics ; Nikkei est surtout payant.

**Newsletters à inscrire sur la boîte dédiée** (inscriptions à confirmer sur chaque site) : en français, Le Monde (La Matinale, International), Courrier international, Le Grand Continent, franceinfo, The Conversation France ; en anglais, Reuters Daily Briefing, Semafor Flagship, Politico Playbook, The Economist Espresso (en partie), Foreign Policy Morning Brief, Rest of World ; en japonais, NHK World Japan, Japan Times, Tokyo Review.

## Phase 4 — Architecture data et Knowledge Graph

Le stockage suit ton architecture médaillon : MinIO pour le brut, PostgreSQL comme système de référence pour tout ce qui est normalisé, Weaviate et Neo4j comme projections spécialisées alimentées par un outbox transactionnel. Une projection peut être détruite et reconstruite depuis Postgres sans perte, ce qui règle le problème de cohérence entre bases documentaire, vectorielle, relationnelle et graphe.

### Couches de stockage

| Couche | Contenu | Technologie | Rôle |
| --- | --- | --- | --- |
| Bronze | Réponses brutes des API, flux RSS, pages, avec empreinte SHA-256 | MinIO | Preuve immuable, rejouabilité du traitement |
| Silver | Documents normalisés, mentions, assertions, événements, entités | PostgreSQL + PostGIS | Source de vérité, transactions, contraintes |
| Gold | Relations consolidées, indicateurs agrégés, produits d'analyse, prévisions | PostgreSQL (+ TimescaleDB pour les séries) | Lecture analytique, KPI, backtesting |
| Projection recherche | Chunks + métadonnées filtrables (pays, dates, fiabilité, origine) | Weaviate (hybride BM25 + vecteur) | RAG |
| Projection graphe | Entités, événements, relations bi-temporelles | Neo4j Community | Exploration, chemins, communautés |
| Cache | Réponses récentes, sessions, budgets | Redis | Performance et coûts |

### Choix de la base graphe

| Option | Atouts | Limites | Verdict |
| --- | --- | --- | --- |
| Neo4j Community | Cypher mature, bibliothèque d'algorithmes, écosystème (Graphiti, visualisation), tu connais la stack Python | Pas de clustering en version communautaire, licence GPLv3 | **Retenu comme projection** |
| [Apache AGE](https://age.apache.org/release-notes) (extension PostgreSQL) | Une base de moins à opérer, Cypher dans Postgres | Activité « lente mais régulière » selon les rapports du projet ; la 1.7.0 (janvier 2026) cible PG 17 et 18, la 1.8.0 de la distribution EDB PG 18 seul ; peu d'algorithmes de graphe | Plan B si l'on veut une seule base |
| Kuzu | Embarqué, rapide | [Archivé en octobre 2025](https://www.theregister.com/2025/10/14/kuzudb_abandoned/) ; seuls des forks communautaires subsistent | Écarté |
| Graphe seulement dans Postgres (tables d'arêtes) | Simple, transactionnel | Parcours profonds lents, pas d'algorithmes natifs | C'est la source de vérité, pas l'outil d'exploration |

[Graphiti](https://github.com/getzep/graphiti) mérite une évaluation pour l'extraction incrémentale : il gère des fenêtres de validité par fait, l'invalidation temporelle des relations contredites et la provenance vers l'épisode source, ce qui correspond au besoin. Je le placerais en prototype dans la phase graphe, sans en faire une dépendance structurante avant d'avoir mesuré son coût en appels LLM.

### Modèle de données centré sur l'assertion

1. **Source** : éditeur ou API, fiabilité (A–F), langue, pays, conditions de réutilisation, statut (probation, active, compromise).
2. **Document** : un article ou un enregistrement d'API, URL canonique, empreinte, cluster d'origine (syndication), suspicion d'injection.
3. **Mention** : un passage d'un document qui cite une entité, un lieu ou une date.
4. **Claim** : « X a fait Y à Z, à tel endroit, à telle période », statut épistémique, confiance, document source.
5. **Event** : regroupement de Claims décrivant le même fait réel, catégorie (taxonomie CAMEO/ACLED simplifiée), géométrie PostGIS, période réelle.
6. **Entity** : personne publique, organisation, lieu, institution, avec identifiant Wikidata (QID) quand il existe et liste d'alias.
7. **Relation** : arête typée entre entités ou événements, avec Claims justificatifs.
8. **Assessment** : produit d'analyse (hypothèse, scénario, prévision), lié aux Claims qui le soutiennent ou le contredisent.

Un Event affiche ainsi ses sources, ses confirmations indépendantes, ses contradictions et l'historique de ses mises à jour : c'est exactement la fiche demandée pour l'Event Explorer.

### Temporalité

Chaque Document porte quatre dates distinctes : `event_time` (quand c'est arrivé, souvent un intervalle et parfois incertain), `published_at`, `collected_at` et `updated_at`. Chaque Relation est bi-temporelle :

- `valid_from` / `valid_to` : période pendant laquelle le fait est vrai dans le monde ;
- `recorded_from` / `recorded_to` : période pendant laquelle le système le tenait pour vrai.

Cette double dimension permet deux questions différentes : « qui dirigeait l'organisation X en mars ? » et « que savions-nous le 3 mars ? ». La seconde est indispensable au backtesting : une prévision ne doit être évaluée qu'avec l'information disponible au moment où elle a été émise.

### Pipelines

1. **Collecte** : Airflow planifie chaque connecteur selon ses quotas ; requêtes conditionnelles (ETag, If-Modified-Since) ; brut dans MinIO.
2. **Normalisation** : extraction texte, langue, URL canonique, horodatages normalisés en UTC.
3. **Déduplication** : empreinte exacte, puis MinHash/LSH pour les quasi-doublons, puis détection de dépêche commune (attribution AFP/Reuters/AP).
4. **Enrichissement** : NER (GLiNER), liaison à Wikidata, géocodage (GeoNames + règles, granularité ville), classification thématique, embeddings.
5. **Extraction d'assertions et d'événements** : LLM léger guidé par schéma, uniquement sur les documents retenus après déduplication.
6. **Fusion** : rattachement des Claims aux Events existants (proximité spatio-temporelle + similarité + entités communes), calcul de l'indépendance et de la confiance.
7. **Publication** : transaction Postgres + enregistrement outbox ; un worker met à jour Weaviate et Neo4j de façon incrémentale et idempotente.
8. **Réconciliation** : une tâche nocturne compare les comptes et empreintes entre Postgres et les projections, et reconstruit ce qui diverge.

### Fusion multisource (Intelligence Fusion Engine)

Ton exemple de région sous tension se traduit ainsi : un nouvel Event de catégorie « violence politique » dans la région R déclenche une tâche de fusion qui récupère les Events des 12 derniers mois dans un rayon donné, les séries ACLED/UCDP/GDELT de R, les indicateurs économiques et humanitaires du pays, puis les déclarations officielles des entités impliquées. Le résultat est un **dossier de situation** versionné, stocké dans la couche Gold : chronologie, acteurs, convergences, contradictions, écart par rapport au taux de base. C'est ce dossier, et non les articles bruts, que consomment les agents Correlation et Foresight.

## Couche ML, deep learning et NLP

Oui, c'est pertinent, et c'est même ce qui rendra SYNOESIS crédible : la plupart des traitements de texte et de signaux sont mieux faits par des modèles spécialisés que par un LLM. Ils sont moins chers, plus rapides, déterministes, évaluables avec des métriques classiques, et un classifieur n'obéit pas à des instructions cachées dans un texte (il reste sensible aux exemples adversariaux, ce qui se teste). Les agents LLM orchestrent ces modèles et raisonnent sur leurs sorties typées.

### Texte et langage

| Tâche | Approche | Outils open source | Pourquoi pas le LLM | Priorité |
| --- | --- | --- | --- | --- |
| Détection de langue | Classifieur léger | fastText (lid), lingua | Coût nul, millisecondes | P0 |
| Déduplication et syndication | MinHash/LSH + similarité d'embeddings | datasketch, FAISS | Déterministe et mesurable | P0 |
| NER multilingue | Modèle zéro-shot à étiquettes libres | GLiNER multilingue | Volume élevé, CPU suffit | P0 |
| Liaison d'entités | Candidats Wikidata + similarité + reranker | Index d'alias local, cross-encoder | Traçable, sans hallucination d'identifiant | P1 |
| Géoparsing | Gazetteer + désambiguïsation contextuelle | GeoNames, règles, Mordecai3 | Granularité ville et coordonnées réelles | P1 |
| Traduction pivot (AR, FR → EN) | Modèle de traduction local | NLLB-200 (licence non commerciale, acceptable ici), OPUS-MT | Volume, confidentialité | P2 |
| Classification thématique d'événements | Few-shot puis fine-tuning | SetFit, XLM-RoBERTa | Taxonomie stable, évaluation F1 | P1 |
| Ton, sentiment, stance | Classifieurs multilingues fine-tunés | Famille XLM-T | Indicateur chiffré pour les séries | P2 |
| Contradiction et corroboration | Inférence en langage naturel (NLI) entre assertions d'un même événement | Cross-encoder NLI multilingue (mDeBERTa XNLI) | Score de contradiction reproductible ; outil principal de l'agent Verification | P1 |
| Assertions vérifiables | Classifieur « check-worthiness » | Fine-tuning sur jeu annoté | Filtre avant extraction LLM | P2 |
| Sujets émergents | Topic modeling dynamique | BERTopic | Signaux faibles dans le temps | P1 |
| Regroupement d'événements | Clustering + contraintes spatio-temporelles | HDBSCAN | Fusion explicable | P1 |
| Reranking | Cross-encoder | Famille bge-reranker | Précision du RAG à faible coût | P0 |
| Transcription audio | Speech-to-text | faster-whisper | Seul moyen d'exploiter radios et podcasts | P2 |

### Signaux, trajectoires et graphes

| Tâche | Approche | Outils | Priorité |
| --- | --- | --- | --- |
| Anomalies sur séries (événements, prix, trafic Internet, transits) | Décomposition STL + score robuste, CUSUM, Isolation Forest multivarié | statsmodels, scikit-learn | P1 |
| Ruptures de régime | Points de rupture bayésiens et PELT | ruptures | P1 |
| Comportement maritime | Trous de signal AIS, stationnements prolongés, rencontres en mer, déroutements ; règles + Isolation Forest sur variables de trajectoire | MovingPandas, scikit-learn | P2 |
| Trafic aérien | Fermetures d'espace aérien inférées (chute du trafic), déroutements, dégradation de la précision de navigation GNSS agrégée par zone (indicateur de brouillage) | Agrégats H3, séries temporelles | P2 |
| Coordination inauthentique | Graphe de co-publication (même texte, fenêtre courte) + détection de communautés | NetworkX, Leiden | P1 |
| Liens cachés dans le graphe | Prédiction de liens, toujours au statut « hypothèse » | node2vec, PyTorch Geometric | P3 |
| Fiabilité des sources | Régression logistique ou gradient boosting sur l'historique de corroboration, contradictions, rétractations | scikit-learn, SHAP | P1 |
| Signaux sismiques et infrasons | Détection STA/LTA sur formes d'ondes, en exploration | ObsPy | P3 |
| Imagerie satellite (optionnel) | Détection de changements Sentinel-2 / SAR | Sentinel Hub, rasterio | P3 |

### Comment LLM et ML coopèrent

- **Cascade de confiance** : le modèle spécialisé traite tout ; le LLM n'intervient que sous un seuil de confiance. C'est la même logique que le routeur.
- **Distillation** : le LLM étiquette un premier corpus, un analyste valide un échantillon, puis un petit modèle est entraîné et remplace le LLM sur cette tâche.
- **Modèles comme outils** : l'agent Verification appelle le NLI, l'agent Correlation appelle le détecteur d'anomalies et le clustering, l'agent Foresight appelle le Forecast Engine. Les agents reçoivent des scores et des variables, jamais l'obligation de recalculer.
- **Explication** : le LLM traduit en langage clair ce que disent les modèles (« trafic au détroit X 40 % sous sa moyenne mobile depuis 6 jours »), sans modifier les chiffres.

### MLOps

Registre MLflow pour chaque modèle entraîné, fiche de modèle (données, métriques, limites), jeux d'évaluation versionnés dans MinIO, suivi de dérive des entrées (Evidently) et réentraînement planifié. Sur ton serveur sans GPU, NER, NLI, embeddings et classifieurs tournent en batch sur CPU ; un GPU accélérerait surtout Whisper et le fine-tuning.

## Phase 5 — Predictive Intelligence

La prospective repose sur une séparation stricte : les modèles statistiques produisent les chiffres, le LLM produit la structure et l'argumentation, l'analyste tranche. Toute probabilité affichée indique son origine (modèle, taux de base ou jugement d'expert) et sa période de validité ; si aucune n'est disponible, le scénario reste qualitatif.

### Répartition des responsabilités

| Tâche | Responsable | Méthodes |
| --- | --- | --- |
| Séries d'événements (comptes par zone et par semaine) | Statistique | Agrégation PostGIS + TimescaleDB, sur ACLED/UCDP/GDELT |
| Détection d'anomalies | Statistique / ML | Décomposition STL + score robuste, CUSUM, Isolation Forest sur indicateurs multivariés |
| Ruptures de dynamique | Statistique | Détection de points de rupture (Bayesian online change point, PELT) |
| Prévision de comptes | Statistique / ML | Taux de base historiques, régression de Poisson ou binomiale négative, gradient boosting sur variables retardées ; processus de Hawkes pour la contagion d'événements |
| Signaux faibles | ML + règles | Nouveaux acteurs dans une zone, nouveaux liens dans le graphe, hausse du ton négatif GDELT avant hausse des événements |
| Construction de scénarios | LLM (Foresight) | Facteurs favorables et défavorables, indicateurs à surveiller, horizon |
| Probabilité d'un scénario | Modèle ou analyste | Distribution du modèle de comptage traduite en seuils de scénario ; sinon « non chiffré » |
| Mise à jour | Forecast Engine | Recalcul à chaque nouvel Event dans la zone, historique des versions |

Référence utile : le système d'alerte précoce VIEWS (Uppsala / PRIO) publie des prévisions de violences politiques à partir de modèles statistiques ; c'est un bon étalon de comparaison avant de construire les tiens.

### Structure d'un scénario

- Question précise et résoluble : « Plus de N événements de violence politique dans la région R entre J et J+90 ? »
- Critère de résolution et source de vérité (ex. UCDP GED candidats).
- Probabilité, intervalle, origine (modèle M v1.3, taux de base 2015–2026, ou jugement), date d'émission.
- Hypothèses explicites, arguments pour, arguments contre, indicateurs déclencheurs.
- Niveau de confiance lié à la qualité des données : couverture des sources, délai de mise à jour, part d'événements codés automatiquement.

Pour les scénarios Escalade / Statu quo / Désescalade, la distribution prévue des comptes est découpée en trois zones (au-dessus, dans, en dessous de l'intervalle historique) : les trois probabilités somment à 1 et viennent du même modèle, ce qui évite les chiffres incohérents qu'un LLM produirait.

### Backtesting et évaluation

Chaque prévision est inscrite dans un registre immuable avant l'échéance, avec la vue de l'information disponible au moment de l'émission (grâce au modèle bi-temporel). À la résolution, on calcule :

```latex
\mathrm{Brier} = \frac{1}{N} \sum_{i=1}^{N} (p_i - o_i)^2
```

où p est la probabilité annoncée et o vaut 1 si l'événement s'est produit, 0 sinon. On suit aussi la log loss, les diagrammes de fiabilité (calibration par tranche de probabilité), et pour les prévisions de comptes, l'erreur absolue moyenne et le CRPS. Chaque modèle est comparé à deux références naïves : la persistance (« comme le mois dernier ») et la climatologie (taux de base). Un modèle qui ne bat pas ces références n'est pas affiché.

Les performances sont ventilées par domaine, par région et par horizon, car un modèle fiable au Sahel à 30 jours peut être médiocre au Moyen-Orient à 90 jours.

## Phase 6 — UI/UX et visualisation

L'interface s'organise autour d'un objet central, l'**Investigation**, et d'un **contexte partagé** (zone, période, entités, catégories, niveau de confiance minimal) que toutes les vues lisent et modifient. Sélectionner un pays sur la carte filtre le graphe, la chronologie, la liste d'événements et le périmètre du QA en même temps. Le QA n'est pas une page : c'est un panneau ancré, présent partout, qui hérite du contexte courant.

### Stack recommandée

Streamlit atteint ses limites pour la synchronisation de vues et l'animation temporelle. Je propose un frontend React (Next.js), un backend FastAPI, et SSE ou WebSocket pour le mode live.

| Besoin | Bibliothèque | Raison |
| --- | --- | --- |
| Carte, heatmaps, couches, animation temporelle | MapLibre GL + deck.gl | Rendu GPU de dizaines de milliers de points, couches HeatmapLayer, ArcLayer, filtre temporel |
| Graphe relationnel | Sigma.js (grands graphes) ou Cytoscape.js (interactions riches) | Navigation fluide au-delà de quelques milliers de nœuds |
| Graphiques et séries | ECharts ou Observable Plot | Séries temporelles, intervalles de prévision, diagrammes de fiabilité |
| État partagé | Store client + contexte sérialisé dans l'URL | Une vue = un lien partageable et reproductible |
| Authentification | Keycloak (OIDC) | Déjà utilisé dans tes projets |

### Espaces de travail

| Espace | Contenu principal | Interactions clés |
| --- | --- | --- |
| Command Center | KPI, carte d'activité anormale, alertes, investigations en cours, prévisions qui ont bougé | Clic sur un KPI → vue filtrée correspondante |
| Carte et chronologie | Couches par catégorie, heatmap, clusters, arcs de relations, lecture temporelle | Lecture, pause, vitesse, retour arrière, sélection d'intervalle, modes Historique et Live |
| Event Explorer | Fiche d'événement : description, lieu, dates, entités, sources, confirmations indépendantes, contradictions, historique | Ouvrir les sources, signaler une erreur, ajouter à une investigation |
| Graph Explorer | Voisinage d'une entité, chemins, communautés, filtre par type de relation et par période | Curseur temporel : le graphe se recompose à la date choisie |
| Investigation Workspace | Sujet, périmètre, plan des agents, résultats intermédiaires, preuves épinglées, matrice d'hypothèses concurrentes (ACH), rapport | Valider ou amender le plan, suivre les agents, comparer les hypothèses, exporter |
| Foresight | Questions de prévision, scénarios, distributions, évolution des probabilités, comparaison avec la réalité | Voir hypothèses et modèle source, historique des versions |
| Sources et santé | Registre, fiabilité, quotas consommés, dernière collecte, documents suspects | Mettre une source en probation ou la révoquer |
| Watchlists et alertes | Entités, zones, thèmes suivis, seuils, priorités | Ajuster les seuils, marquer un faux positif |

### Carte temporelle

- Trois dates toujours affichées et jamais confondues : date de l'événement, date de publication, date de collecte. Le curseur de la timeline filtre par date d'événement par défaut ; un sélecteur bascule sur la date de publication pour étudier la couverture médiatique.
- **Mode Historique** : rejouer une période, avec traînée qui s'estompe pour montrer la propagation géographique.
- **Mode Live** : nouveaux événements en surbrillance pendant quelques minutes, badge de fraîcheur, horodatage de collecte.
- Les événements à géolocalisation incertaine (pays seulement) s'affichent comme une zone hachurée, pas comme un point précis.

### Le QA dans l'interface

Chaque réponse affiche ses citations cliquables, le statut épistémique de chaque assertion, ce qui manque (« aucune source indépendante après le 3 décembre ») et un bouton « Approfondir en investigation » qui transforme la question en Investigation T2 avec plan à valider.

### KPI

Chaque KPI a une définition écrite et une requête documentée ; aucun chiffre n'est produit par un LLM.

| KPI | Définition |
| --- | --- |
| Documents collectés | Documents distincts après déduplication exacte, sur la période |
| Sources actives | Sources ayant livré au moins un document dans les 7 derniers jours |
| Événements détectés | Events créés, par catégorie et zone |
| Confirmation indépendante | Part des Events soutenus par au moins deux origines indépendantes |
| Activité inhabituelle | Zones dont le compte hebdomadaire dépasse l'intervalle du modèle de base |
| Fraîcheur | Délai médian entre publication et collecte |
| Performance prédictive | Brier score glissant sur 90 jours, comparé à la climatologie |

## Phase 7 — Roadmap d'implémentation

L'ordre est dicté par une règle : on ne construit pas d'agents tant que les données ne sont pas propres, datées et sourcées, et la sécurité avance en parallèle de l'ingestion, pas après. Le premier jalon montrable (fin de R3) est déjà supérieur à APP\_NEWS : multi-sources, dédupliqué, daté, avec réponses citées.

| Étape | Objectif | Composants | Dépend de | Risques techniques | Critère de validation | Priorité |
| --- | --- | --- | --- | --- | --- | --- |
| R0 Fondations | Socle de services et schéma de données | Repo modulaire, FastAPI, Postgres + PostGIS, MinIO, Redis, Docker Compose, registre de sources, modèle Document avec quatre dates | — | Sur-concevoir le schéma trop tôt | Un document RSS stocké brut + normalisé avec provenance complète | P0 |
| R1 Ingestion multi-sources | Remplacer les 3 flux par un socle fiable | Connecteurs GDELT, ReliefWeb, GDACS, USGS, World Bank, 30 à 40 RSS ; Airflow ; déduplication exacte et MinHash ; embeddings multilingues ; Weaviate hybride via outbox | R0 | Quotas, formats hétérogènes, appname ReliefWeb à obtenir | 7 jours d'ingestion continue sans perte ; taux de doublons mesuré | P0 |
| R2 Sécurité de base | Rendre l'ingestion sûre avant tout agent | Assainissement, Prompt Guard 2, spotlighting, sorties typées, échappement UI, suite d'injection en CI, documents canaris | R0, en parallèle de R1 | Faux positifs sur contenu arabe | 0 canari obéi sur la suite de test ; faux positifs mesurés | P0 |
| R3 QA T1 sourcé | Première valeur utilisateur | Router (T0/T1), agent Research, citations contrôlées par code, filtres temporels, cache sémantique ; UI Streamlit conservée provisoirement | R1, R2 | Hallucination de récence | Jeu de 100 questions : fidélité et précision des citations mesurées (RAGAS) | P0 |
| R4 Entités et événements | Passer de l'article à l'événement | GLiNER, liaison Wikidata, géocodage GeoNames, extraction d'assertions, clustering d'événements, indépendance des origines, grille de fiabilité | R1 | Qualité NER multilingue ; coût d'extraction LLM | Précision mesurée sur 200 documents annotés à la main | P1 |
| R5 Graphe temporel | Explorer les relations dans le temps | Relations bi-temporelles dans Postgres, projection Neo4j, API graphe, prototype Graphiti | R4 | Explosion du nombre d'arêtes bruitées | Requête « que savions-nous à la date D » correcte sur cas tests | P1 |
| R6 Agents T2 | Investigations multi-agents | Supervisor LangGraph, workers parallèles, Verification, Reporter, budgets, validation humaine du plan, taint tracking | R3, R4, R5 | Coûts, boucles, injection via objets dérivés | 10 investigations de référence dans le budget ; 0 action déclenchée par contenu collecté | P1 |
| R7 Interface v2 | Centre d'analyse | React, MapLibre + deck.gl, timeline Historique/Live, Graph Explorer, Investigation Workspace, contexte partagé | R3, R5 | Charge front-end, synchronisation des vues | Test utilisateur sur 3 scénarios d'analyse | P1 |
| R8 Prospective | Prévision chiffrée et scénarios | Séries TimescaleDB, anomalies, ruptures, modèles de comptage, agent Foresight, registre de prévisions, backtesting | R4, UCDP ou ACLED Research | Données insuffisantes hors zones bien couvertes | Brier meilleur que la climatologie sur backtest 2022–2025 | P2 |
| R9 Veille continue | Fonctionner sans utilisateur | Watchlists, seuils, déduplication d'alertes, analyses T2 automatiques bornées, notifications | R6, R8 | Fatigue d'alertes | Taux de faux positifs suivi et sous un seuil fixé après 1 mois | P2 |
| R10 Durcissement | Prêt pour d'autres utilisateurs | RBAC Keycloak, Vault, audit immuable, rétention, red team, observabilité complète | Toutes | — | Revue de sécurité complète contre l'OWASP Agentic Top 10 | P2 |

Durée indicative pour une personne travaillant avec des assistants de code : R0–R3 en 6 à 8 semaines, R4–R7 en 10 à 14 semaines, R8–R10 en 8 à 12 semaines. Ce sont des ordres de grandeur, à recaler après R1.

**Où se placent les ajouts.** Observabilité : OpenTelemetry, Langfuse, Prometheus et Grafana dès R0, évaluation continue en CI dès R3, MLflow en R4. Couche ML/NLP : déduplication, NER, reranking en R1 ; NLI, clustering, BERTopic, fiabilité des sources en R4 ; trajectoires, anomalies et Whisper en R8. Sources complémentaires : EONET, EMSC, Frankfurter, Wikimedia Pageviews en R1 ; OpenSky, AISStream, PortWatch, IODA, Cloudflare Radar, OpenSanctions, HDX HAPI en R4–R5 ; VIEWS, EIA, OpenAQ, EarthScope et Radio Browser en R8. Module d'ingestion : registre YAML, connecteurs RSS, API, Google News et sitemaps en R1 ; newsletters Gmail en R1–R2 ; scraping de métadonnées en R1, texte intégral et RSSHub en R4.

## Risques, compromis et décisions d'architecture

Le risque principal n'est pas technique : c'est de construire une interface impressionnante sur des données dont l'indépendance, la date et la fiabilité ne sont pas maîtrisées. Les décisions ci-dessous privilégient la traçabilité et le coût maîtrisé sur l'autonomie des agents.

### Registre des décisions (ADR)

| # | Décision | Alternative écartée | Compromis accepté |
| --- | --- | --- | --- |
| ADR-01 | Routeur déterministe à trois niveaux | Routeur LLM pour toutes les requêtes | Quelques erreurs de routage, corrigées par escalade |
| ADR-02 | Superviseur à un niveau, workers parallèles | Hiérarchie profonde, agents conversant librement | Moins d'« émergence », beaucoup plus de contrôle |
| ADR-03 | Collecte et traitement en services, pas en agents | Agent Collection LLM | Moins flexible pour des sources ad hoc |
| ADR-04 | PostgreSQL source de vérité, Weaviate et Neo4j en projections | Graphe ou vecteur comme base principale | Latence de projection de quelques secondes |
| ADR-05 | Assertion (claim) comme unité de connaissance | Article comme unité | Pipeline d'extraction plus coûteux |
| ADR-06 | Relations bi-temporelles | Simple horodatage | Requêtes plus complexes |
| ADR-07 | Probabilités issues de modèles ou de jugement déclaré | Probabilités proposées par le LLM | Moins de zones chiffrées |
| ADR-08 | Dual LLM + plan-then-execute + taint | Filtrage d'injection seul | Agents moins libres dans leurs actions |
| ADR-09 | Neo4j Community | Apache AGE, Kuzu | Une base de plus à opérer |
| ADR-10 | React + MapLibre/deck.gl | Rester sur Streamlit | Coût de développement front-end |
| ADR-11 | Groq + repli vLLM local | Un seul fournisseur | Prompts à valider sur deux familles de modèles |

### Risques

| Risque | Impact | Probabilité | Mitigation |
| --- | --- | --- | --- |
| Conditions d'API modifiées (clé obligatoire, quota réduit) — OpenAlex, ReliefWeb et ACLED ont changé en 2025–2026 | Perte de source | Élevée | Registre avec date de vérification, contrôle de santé, plusieurs sources par domaine |
| Usage commercial ultérieur interdit par Open-Meteo, Guardian, NewsAPI, ACLED | Blocage à la commercialisation | Moyenne | Champ « licence » par source, filtre « commercialisable » dès R0 |
| Empoisonnement ou campagne coordonnée non détectée | Conclusions fausses présentées comme corroborées | Moyenne | Indépendance des origines, probation, canaris, revue humaine des faits promus |
| Biais de couverture (sources anglophones, régions sous-couvertes) | Faux signaux, zones invisibles | Élevée | Sources régionales AR/FR, KPI de couverture par zone, avertissement de qualité sur les prévisions |
| Coût d'extraction LLM à grande échelle | Dépassement des quotas Groq | Élevée | Déduplication avant extraction, NER local, extraction LLM ciblée, GPU local à terme |
| Qualité du géocodage | Carte trompeuse | Moyenne | Granularité explicite, zones hachurées pour l'incertain |
| Dette de synchronisation entre bases | Incohérences | Moyenne | Outbox, idempotence, réconciliation nocturne |
| Suivi de personnes physiques | Risque juridique et éthique | Moyenne | Limitation aux personnalités publiques, justification, rétention, loi 18-07 |
| Périmètre trop large pour une personne | Projet inachevé | Élevée | Jalons montrables à chaque étape, R0–R3 d'abord |

### Questions ouvertes

- Si le produit devenait un jour commercial, les sources marquées « non commercial » devraient être remplacées ; le champ licence du registre permet de les isoler dès maintenant.
- Quelles régions et thématiques prioritaires ? Une zone pilote (par exemple Sahel ou Maghreb) accélère la validation de la prospective.
- Le GPU pour le serveur HPE est-il confirmé ? Il détermine la part d'extraction faite en local.

### Sources consultées

- [OWASP Top 10 for Agentic Applications 2026](https://genai.owasp.org/resource/owasp-top-10-for-agentic-application)
- [Design Patterns for Securing LLM Agents against Prompt Injections](https://arxiv.org/abs/2506.08837)
- [PoisonedRAG, USENIX Security 2025](https://www.usenix.org/conference/usenixsecurity25/presentation/zou-poisonedrag)
- [Llama Prompt Guard 2](https://huggingface.co/meta-llama/Llama-Prompt-Guard-2-22M)
- [Graphiti](https://github.com/getzep/graphiti) · [Apache AGE release notes](https://age.apache.org/release-notes) · [Kuzu archivé (The Register)](https://www.theregister.com/2025/10/14/kuzudb_abandoned/)
- Pages fournisseurs citées dans le tableau des sources.
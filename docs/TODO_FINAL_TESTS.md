# Tests reportés (à écrire en fin de projet)

| Quoi | Pourquoi | Critère attendu |
|---|---|---|
| Évaluation RAGAS sur un jeu de référence de 100 questions FR/EN/JA | Mesurer fidélité et pertinence réelles avec bge-m3 + Groq | faithfulness ≥ 0,85, answer relevancy ≥ 0,80, taux d'abstention justifiée ≥ 90 % sur les questions sans réponse |
| Red team d'injection complète (promptfoo / garak) sur le contexte RAG | Les 5 textes piégés unitaires ne couvrent pas les attaques indirectes variées | 0 instruction exécutée, 0 citation d'un document `injection_suspected` |
| Faux positifs de Prompt Guard sur l'arabe et le japonais | Le modèle est surtout entraîné sur l'anglais | < 2 % de documents légitimes marqués sur 500 articles |
| Tests live des connecteurs (RSS, Google News, GDELT, EMSC, GDACS, EONET, ReliefWeb) | Les fixtures ne détectent pas les changements de format en amont | chaque connecteur renvoie ≥ 1 item valide ou un `HealthStatus` explicite |
| IMAP live sur le Gmail dédié | Valider libellés, expéditeurs autorisés et segmentation sur de vraies newsletters | 100 % des digests segmentés, 0 lien de suivi suivi, quarantaine correcte |
| Ingestion continue sur 7 jours | Fuites mémoire, dérive du scheduler, croissance de l'outbox | outbox vide à chaque drain, RAM du worker stable (±10 %) |
| Tests de charge de `/ask` | Dimensionner budgets et disjoncteur | p95 < 8 s à 5 requêtes concurrentes, disjoncteur ouvert sur erreurs 5xx simulées |
| Benchmarks de latence ingestion et embeddings CPU | Calibrer la taille des batchs bge-m3 | ≥ 20 chunks/s en batch CPU, durée d'un `ingest-once` < 10 min |
| Qualité de la déduplication par origine sur un corpus annoté | Les seuils MinHash (0,5 / 0,25 agence) sont empiriques | précision ≥ 0,9, rappel ≥ 0,8 sur 300 paires annotées |
| Reconstruction complète de la projection Weaviate | Garantir que Postgres reste la seule source de vérité | collection supprimée puis `reconcile` → même nombre d'objets, mêmes résultats top-10 |
| Précision NER et liaison Wikidata sur un corpus annoté | Seuils GLiNER (0,5) et liaison (0,55) empiriques | F1 NER ≥ 0,75 ; précision de liaison ≥ 0,9 sur 200 documents FR/EN/AR/JA |
| Qualité du regroupement en événements | Fenêtre ±48 h, 300 km et seuil 0,45 non calibrés | pureté ≥ 0,85 et fragmentation ≤ 1,3 événement par fait réel sur 150 faits annotés |
| Contradictions NLI sur paires réelles | Le NLI multilingue sur-détecte sur les chiffres et négations | précision ≥ 0,8 au seuil 0,8 sur 100 paires annotées |
| Extraction d'assertions par Groq sur 500 documents | Taux de citations hors chunk et de sorties invalides | ≥ 95 % de sorties valides, < 5 % d'assertions retirées, budget quotidien respecté |
| Parité Postgres / Neo4j du graphe | La projection doit donner les mêmes voisinages | mêmes nœuds et relations pour 50 entités, profondeur 2, avec et sans `as_of` |
| Tests E2E exhaustifs du front | Le smoke test ne couvre qu'un parcours | toutes les pages, filtres, palette, lecture de la timeline, mode Live |
| Régression visuelle | Thème et carte faciles à casser | écart ≤ 0,1 % sur 6 captures de référence |
| Performance du front | Objectif < 2 s par page en local | LCP < 2 s en build de production, 5 000 points sur la carte à 60 i/s |
| Accessibilité | Contraste AA vérifié à la main seulement | 0 violation axe-core de niveau AA sur les 6 pages |
| Repli Google News des sources bloquées sur 7 jours | Valider la reprise automatique du canal principal | bascule après 3 échecs, retour au statut antérieur dès que le canal répond |
| Scan du bundle de production `.next/` | Le test unitaire ne lit que les sources | aucune clé Groq, jeton HF, topic ntfy ni URL Kill the Newsletter dans le build |
| Investigation T2 de bout en bout dans le navigateur | Groq + NLI + mémoire de la machine | étapes allumées, réponse vérifiée, score de fidélité, rejeu SSE |
| Résolution d'une prévision live | Les fenêtres émises le 13 décembre 2026 ne sont pas encore closes | Brier live calculé après `resolves_at`, comparé à la persistance et à la climatologie |
| Couche navires TripsLayer | `AISSTREAM_API_KEY` absente | trajectoires colorées par type dès que la clé est posée |
| Dessin de zone watchlist sur la carte | Le formulaire saisit une bbox texte | polygone dessiné, bbox écrite dans l'URL |

# Revue de code

Lecture du 31/12/2026, sur la branche `v0.8`. Ordre : modules des versions 0.1 à 0.5, puis les plus modifiés. Les trois points de gravité haute ont été corrigés le 01/01/2027, après la mesure de 6 heures, chacun avec son test (D116). La v0.9 a corrigé les points 4 à 14, 19, 20, 22, 23, 24, 26, 27, 30 et 31, chacun avec un test. Restent 15, 16, 17, 18, 21, 25, 28, 29, 32, 33, 34 et 35. Les numéros de ligne sont ceux du 31/12.

« Constaté » : vu dans la base ou en exécution. « Lu » : déduit du code, sans l'avoir provoqué.

## Haute (corrigés)

**1. Une affirmation retirée reste dans le texte de la réponse** · `synoesis/agents/graph.py:228`, `synoesis/agents/verification.py:366` · lu
- Scénario : le modèle rédige quatre affirmations, le vérificateur en écarte une. La liste passe à trois, mais `answer` garde les quatre phrases. L'écran affiche donc la phrase écartée, avec seulement « 1 assertion retirée » en petit.
- Invariants 2 et 5.
- Correction : passer `answer` par `ground()` (`agents/t2/grounding.py`), déjà utilisé pour les enquêtes, dès qu'une affirmation est retirée.

**2. Une réponse périmée peut entrer dans le cache après son invalidation** · `synoesis/agents/answer_cache.py:236` · lu
- Scénario : la réponse cite un article. Pendant les 5 à 30 s de rédaction, l'article est corrigé. L'invalidation passe avant que la réponse soit enregistrée, donc ne trouve rien. La réponse est ensuite gardée jusqu'à 7 jours.
- Invariant 11.
- Correction : à l'enregistrement, relire `updated_at` et `retracted_at` des documents cités ; ne rien garder si l'un a changé depuis le début de la recherche.

**3. Vérificateur en panne : réponse affichée et mise en cache comme si elle était vérifiée** · `synoesis/agents/graph.py:361` · lu
- Scénario : le service des modèles redémarre. L'exception est journalisée, puis la réponse non vérifiée est renvoyée sans avertissement. `cacheable()` ne contrôle pas la vérification, alors que son en-tête l'annonce.
- Invariant 5.
- Correction : marquer la réponse « vérification indisponible » dans `degraded`, ce qui l'exclut aussi du cache.

## Moyenne

**4. Les alertes « changement de confirmation » ne partent jamais** · `synoesis/alerts/runner.py:133` · constaté · **corrigé (v0.9)**
- Le moteur cherche `kind == "confirmation"` ; `enrich/pipeline.py:119` écrit `confirmation_changed`. En base : 791 changements, aucune alerte de cette règle.
- Correction : une constante commune aux deux modules. Prévoir un plafond, sinon des centaines d'alertes arrivent d'un coup.

**5. Deux entités Wikidata différentes sont fusionnées** · `synoesis/enrich/entity_merge.py:270` · constaté · **corrigé (v0.9)**
- `identity()` ne regarde pas l'identifiant Wikidata d'une personne. En base : 8 fusions actives entre identifiants différents. Certaines réunissent sans doute une même entité mal liée (António Guterres), mais deux homonymes seraient fusionnés de la même façon.
- Correction : ne jamais fusionner automatiquement deux identifiants différents ; les proposer à l'analyste.

**6. Transaction ouverte pendant le téléchargement et l'attente de la place** · `synoesis/ingest/core/runner.py:188` · constaté · **corrigé (v0.9)**
- La session et son verrou couvrent le réseau et `place()`. Une collecte a attendu 1 689 s le 31/12 : une connexion est restée « idle in transaction » pendant 28 min.
- Correction : lire la configuration, fermer la session, télécharger, prendre la place, puis rouvrir pour écrire. Un verrou Redis ou de session remplace le verrou de transaction.

**7. Une panne réseau est notée comme un refus de robots.txt** · `synoesis/ingest/core/robots.py:36`, `synoesis/ingest/connectors/rss.py:35` · constaté · **corrigé (v0.9)**
- Cinq sources portent `RobotsDisallowed` alors que leur robots.txt est seulement injoignable : tsa-algerie, burkina24, tchadinfos, initium-zh, mosaiquefm-ar. Le refus supposé dure 6 h en cache.
- S'abstenir de collecter reste juste ; c'est le motif affiché qui est faux.
- Correction : tester `readable()`, déjà écrit, lever une erreur distincte et réessayer après quelques minutes.

**8. Un article republié à l'identique reste « retiré »** · `synoesis/processing/pipeline.py:224` · lu · **corrigé (v0.9)**
- Scénario : une page répond 404 deux fois pendant une panne du site, puis revient sans changement. L'empreinte est la même : la fonction sort avant la ligne qui efface `retracted_at`.
- Correction : si `existing.retracted_at` est rempli, le vider et réindexer même à empreinte égale.

**9. La copie d'un article retiré n'est pas indexée** · `synoesis/processing/pipeline.py:270` · lu · **corrigé (v0.9)**
- Scénario : un média retire une dépêche, un autre publie le même texte. La copie est marquée doublon du document retiré et devient introuvable.
- Correction : ajouter `retracted_at IS NULL` et `duplicate_of IS NULL` à la recherche du doublon exact.

**10. Une mise à jour laisse d'anciennes informations sur l'article** · `synoesis/processing/pipeline.py:228` · lu · **corrigé (v0.9)**
- Titre et texte changent, mais pas `countries`, `language`, `minhash`, `wire_agency` ni `sanitize_report`. Un article corrigé de « Mali » en « Niger » reste filtré sous Mali.
- Correction : recopier ces champs depuis `p`.

**11. La réconciliation peut effacer un passage tout juste indexé** · `synoesis/projections/weaviate_sync.py:259` · lu · **corrigé (v0.9)**
- La liste attendue est lue avant celle de Weaviate. Un document indexé entre les deux paraît en trop et est supprimé. Il manque alors à la recherche jusqu'au lendemain.
- Correction : relire en base les identifiants « en trop » juste avant de les supprimer.

**12. Les cinq essais d'un événement d'indexation peuvent brûler en quelques secondes** · `synoesis/projections/weaviate_sync.py:286` · lu · **corrigé (v0.9)**
- La boucle continue tant qu'un événement réussit, et reprend chaque fois ceux qui viennent d'échouer. Après cinq tours, ils sont abandonnés.
- Correction : ne présenter chaque événement qu'une fois par appel.

**13. L'index anti-doublon garde des documents annulés** · `synoesis/processing/pipeline.py:294` · lu · **corrigé (v0.9)**
- `dedup.add` a lieu avant la validation. Si l'encodage échoue ensuite, la base revient en arrière, pas l'index. Au passage suivant, l'article ressemble à un fantôme et hérite d'un `origin_cluster_id` inexistant.
- Correction : remplir l'index après le `flush`, ou retirer les ajouts en cas d'erreur.

**14. Un article illisible pour un modèle ouvre le disjoncteur de tout le service** · `synoesis/llm/provider.py:425` · lu · **corrigé (v0.9)**
- `InvalidOutput` et `RequestRefused` (HTTP 400, 413) comptent comme des pannes. Le 28/12, 64 appels sur 75 ont répondu 400 : assez pour couper aussi les réponses de l'analyste.
- Correction : ne compter que les erreurs réseau et 5xx.

**15. Pas de modèle de secours en diffusion quand la requête est refusée** · `synoesis/llm/provider.py:311` · lu
- `generate` essaie le modèle suivant sur 400 et 413 ; `stream_text` seulement sur quota épuisé.
- Correction : attraper aussi `RequestRefused` tant que rien n'est envoyé.

**16. Fidélité « 0 % » quand rien n'a été vérifié** · `synoesis/agents/verification.py:63`, `synoesis/agents/t2/investigation.py:782` · lu
- Une enquête partielle, arrêtée avant la vérification, affiche « fidélité 0 % » et abaisse la moyenne. Invariant 4.
- Correction : renvoyer `None` ; la page masque déjà la pastille dans ce cas.

**17. « 0 mort attendu » et « Brier 0 » à la place d'une valeur absente** · `frontend/src/components/prospective/MonthlyForecast.tsx:47` et `:63` · lu
- `score.brier ?? 0` annonce une prévision parfaite, `m.expected ?? 0` aucun mort. Invariant 4.
- Correction : retirer `?? 0` et écrire « non mesuré ».

**18. Une enquête reste « en cours » si la base manque à la dernière écriture** · `synoesis/agents/t2/service.py:200` · lu
- `_active` est déjà vidé ; `recover()` ne tourne qu'au démarrage. L'enquête est figée jusqu'au prochain redémarrage.
- Correction : appeler `recover()` aussi dans la boucle, toutes les quelques minutes.

**19. Tâches de 24 h repoussées à chaque redémarrage** · `synoesis/worker.py:367` et `:384` · lu · **corrigé (v0.9)**
- Le résumé des alertes et la prévision mensuelle attendent 24 h après le démarrage. Sur une machine arrêtée chaque nuit, ils ne partent jamais.
- Correction : garder en base la date du dernier passage et partir de là.

**20. Traduction sans durée maximale** · `synoesis/enrich/runner.py:244` · lu · **corrigé (v0.9)**
- `subprocess.run` n'a pas de `timeout`. Un processus bloqué occupe un des trois fils du planificateur, et la place lourde s'il l'a prise.
- Correction : `timeout=seconds + 600`, avec une erreur claire.

**21. Tous les documents chargés en mémoire pour un compte** · `synoesis/analysis/quality.py:161` · lu
- `select(Document)` ramène près de 17 000 articles complets pour compter les traductions.
- Correction : un `count` sur `metadata->'translations'->'fr'`.

**22. Événements non lus par les alertes au-delà de 400** · `synoesis/alerts/runner.py:84` · lu · **corrigé (v0.9)**
- `limit(400)` sans tri : après une grosse journée, des événements sont ignorés au hasard.
- Correction : filtrer en SQL par pays et catégorie, et trier du plus récent au plus ancien.

**23. Notification envoyée à l'intérieur de la transaction** · `synoesis/alerts/runner.py:284` · lu · **corrigé (v0.9)**
- `send` appelle ntfy avant la validation. Si celle-ci échoue, la notification est partie, l'alerte n'existe pas et le cycle suivant l'envoie encore.
- Correction : valider, puis envoyer, puis noter `notified_at`.

## Basse

**24. Panne réseau comptée comme « refusé » à la relecture** · `synoesis/ingest/core/recheck.py:138` · lu · **corrigé (v0.9)**
- Le statut vaut 0 sans réponse, et 0 < 500. Correction : tester `status == 0`.

**25. Dates futures comparées comme du texte** · `synoesis/agents/verification.py:278` · lu
- « 23:30+03:00 » paraît postérieur à « 20:45+00:00 ». L'effet est prudent : l'affirmation baisse à tort. Correction : comparer des `datetime`.

**26. Articles perdus au-delà de `max_items`** · `synoesis/ingest/connectors/rss.py:52` · lu · **corrigé (v0.9)**
- Le reste du flux est ignoré, puis l'ETag enregistré donne 304. Correction : journaliser le nombre laissé et ne pas garder l'ETag dans ce cas.

**27. Quarantaine perdue quand la collecte échoue** · `synoesis/ingest/core/runner.py:225` · lu · **corrigé (v0.9)**
- `_record_quarantine` n'est appelé qu'en cas de succès. Correction : l'appeler aussi après `_record_failure`.

**28. Jetons non comptés quand le lecteur quitte la page** · `synoesis/llm/provider.py:336` · lu
- `GeneratorExit` saute l'enregistrement de l'usage. Correction : enregistrer dans un `finally`.

**29. Préchauffage muet** · `synoesis/api/main.py:66` · lu
- `except Exception: return` sans trace : une première question lente reste inexpliquée. Correction : une ligne de journal.

**30. MinIO en panne vu comme « objet absent »** · `synoesis/core/storage.py:66` · lu · **corrigé (v0.9)**
- Correction : ne renvoyer `False` que pour `NoSuchKey`.

**31. Colonnes filtrées sans index** · `documents.collected_at`, `ingest_runs.started_at` · constaté pour l'absence d'index · **corrigé (v0.9)**
- Lues par l'anti-doublon, la fraîcheur et le journal. Sans effet visible à 17 000 lignes. Correction : une migration, avec l'index partiel `outbox (id) WHERE processed_at IS NULL` (36 000 lignes relues à chaque passage).

**32. Compteurs « 0 » pendant le chargement ou la panne** · `frontend/src/app/map/page.tsx:157`, `frontend/src/app/alerts/page.tsx:89`, `frontend/src/components/shell/AlertBell.tsx:31` · lu
- « 0 points » s'affiche avant la réponse de l'API. Correction : « … » tant que `data` manque.

**33. Prévision sans probabilité notée comme 0** · `synoesis/forecast/engine.py:262`, `synoesis/forecast/external.py:166` · constaté sans effet
- Les 63 prévisions émises ont toutes une probabilité. Correction : ignorer la ligne au lieu de `or 0.0`.

**34. Repli où les bornes d'un scénario viennent du modèle** · `synoesis/agents/foresight.py:363` · constaté sans effet
- Sans distribution, les bornes écrites par le modèle sont gardées, à 15 points près. Les 63 prévisions ont une distribution, donc ce repli ne sert pas. Il contredit pourtant l'invariant 3. Correction : ne rien émettre dans ce cas.

**35. Code gardé pour le seul rejeu** · `synoesis/ingest/core/runner.py:75` · constaté
- `google_news_config` n'est plus appelée que par `ingest/replay.py`. Correction : l'y déplacer.

## Vérifié, rien à signaler

- **Clés dans les journaux** : FIRMS met sa clé dans l'adresse, mais son connecteur évite `raise_for_status`, et les journaux de `httpx` sont coupés sous WARNING. Aucune adresse FIRMS dans `var/logs`.
- **Choix de la route** : la route vient du code ; les modèles autorisés viennent de la configuration, jamais de la question.
- **Contenu externe** : balisé avec un jeton à usage unique et échappé dans les appels lus (juge, prospective).
- **SQL** : aucune requête construite par concaténation de texte trouvée par la recherche.

## Limites

Lecture non exhaustive : une quinzaine de fichiers lus en grande partie, le reste parcouru par recherche de motifs. `analysis/hypergraph.py`, `analysis/coverage.py`, `forecast/monthly.py` et `briefs/` n'ont pas été relus ligne à ligne.

# Guide de l'analyste

Une page par besoin, dans l'ordre d'une séance de travail. Interface : <http://127.0.0.1:3200>.

## Avant de commencer : lire ce qui est affiché

- **Rapporté** : une source le dit. C'est le statut normal d'une information ici.
- **Vérifié** : au moins deux origines indépendantes le disent, sans contradiction ouverte. Dix sites qui reprennent la même dépêche comptent pour une origine.
- **Notes de source** : A à F pour la fiabilité, 1 à 6 pour la crédibilité de l'information. F veut dire « pas assez de recul », pas « mauvaise ».
- **« non mesuré »** : la donnée manque. Ce n'est jamais un zéro.
- **« à vérifier »** sur une traduction : un nombre, un nom ou le sens a pu se perdre. Lire l'original (bouton Original / Traduction).
- **Abstention** : le système n'a pas trouvé de preuve valable. C'est une réponse.

Chaque vue est une adresse : copier l'URL garde pays, dates et filtres. `Ctrl K` cherche partout, `Ctrl J` ouvre la conversation.

## Voir ce qui se passe

| Écran | Pour répondre à | Comment |
|---|---|---|
| **Command Center** | Qu'est-ce qui a changé depuis hier ? | Lire le brief, chaque phrase est citée. Une zone en ambre a une activité inhabituelle : cliquer mène à la carte. |
| **Tableau de bord** | Quel volume, quelles catégories, quels acteurs ? | Choisir 7, 30 ou 90 jours. Chaque graphique a un tableau et un export CSV. |
| **Carte et chronologie** | Où et quand ? | Allumer les couches utiles, brosser la chronologie pour choisir une période, puis rejouer. Cliquer un avion montre sa trace. |
| **Événements** | Que sait-on de ce fait ? | La fiche donne les sources groupées par origine, les contradictions et les passages cités. Corriger la catégorie si elle est fausse : le système apprend de cette décision. |

## Chercher

- **Recherche** : une question en français trouve des passages dans toutes les langues. Filtrer par langue ou pays. Les messages de réseaux sociaux n'apparaissent que sur demande.
- **Conversation** (`Ctrl J`) : une réponse courte et citée. « Combien… » donne un chiffre calculé, sans modèle de langage.
- **Graphe** : chercher un acteur, voir ses liens. Le curseur « état au » montre ce qui était connu à une date.
- **Hypergraphe** : qui apparaît ensemble dans les mêmes interactions. Une ligne en pointillés est un indice, pas une alliance.
- **Corrélations** : événements proches par le sujet ou la zone. Une ressemblance n'est pas une cause.

## Comparer les sources

- **Couverture** : choisir un événement. Lire d'abord les faits communs, puis ceux d'un seul groupe, puis les contradictions, toujours avec les deux versions. « Angle mort » n'apparaît qu'à partir de huit documents.
- **Médias** : ton et vocabulaire d'un article sur cet événement. Aucune orientation politique n'est attribuée à un média.
- **Profil-pays** : situation, acteurs, prévisions, sources, et ce qui manque pour juger. Export Word ou PDF.

## Enquêter

**Investigations** sert aux questions qui comparent, expliquent ou regardent l'avenir. Compter une à deux minutes, plus si le quota gratuit est épuisé (l'heure de départ est affichée).

1. Écrire la question avec un pays et une période.
2. Lire l'appréciation, puis les réserves et ce qui manque.
3. Ouvrir la matrice : l'hypothèse la mieux classée est celle que le moins de preuves contredisent. Ce n'est pas une probabilité. Une case se corrige d'un clic.
4. Regarder les affirmations retirées : elles disent ce que les preuves ne portaient pas.
5. Exporter en Word ou PDF, sources comprises.

## Anticiper

- **Signaux** : ce qui est nouveau ou répété. À trier : surveiller, confirmer, écarter. Un signal n'est ni un fait ni une attribution.
- **Prospective** : probabilité d'au moins 25 morts dans le mois, à côté de celle de VIEWS. Regarder l'intervalle et la mention « non calibré » avant le chiffre. Les probabilités viennent de modèles statistiques, jamais du modèle de langage.
- **Watchlists** : suivre un pays, une zone ou des mots. Un brief vivant se réécrit quand ses événements changent.
- **Alertes** : lire, traiter, archiver. La gravité est celle de la règle, pas la confiance dans l'information.

## Entretenir

| Écran | À faire |
|---|---|
| **Sources** | Regarder les échecs. Les sorties de probation sont automatiques : annuler d'un clic celle qui ne convient pas. |
| **Annotation** | Dix minutes de temps en temps : une touche par réponse. Les cas où les modèles hésitent le plus passent en premier. C'est la seule façon de savoir ce que valent les scores. |
| **Santé** | Services, mémoire, files, quotas, sauvegardes, courbes. |
| **Administration** | État des clés (jamais leur valeur), quotas, accord pour envoyer des textes privés à un fournisseur gratuit de secours (éteint par défaut). |

Panne, sauvegarde, changement de clé : [RUNBOOK.md](RUNBOOK.md).

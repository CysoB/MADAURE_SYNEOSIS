# Installer sur un autre poste

Pour une personne qui installe la plateforme sur une autre machine, modeste ou puissante. Rien n'est réglé pour un poste précis : la machine est mesurée, puis un profil est proposé.

## 1. Installer

Suivre « Premier démarrage » du [README](../README.md). Docker Desktop doit être ouvert. Chaque poste crée son propre `.env` : ne jamais recopier celui d'un autre.

La collecte et l'analyse sont **arrêtées** au premier lancement. Rien ne part sur le réseau avant votre accord.

## 2. Mesurer la machine

Écran **Administration → Ingestion et analyse**, bouton « Recalibrer », ou :

```bash
python -m synoesis.ops calibrate
```

Une à dix minutes. Chaque étape est essayée sur 16 textes inventés, puis tout est effacé. Le résultat donne, par étape, le nombre d'articles par minute et la mémoire prise. À refaire après un changement de matériel.

## 3. Choisir un profil

| | léger | standard | puissant |
|---|---|---|---|
| Pour | 8 Go de mémoire, ou poste très occupé | 16 Go | 32 Go et plus |
| Mémoire réservée au plus | 3 Go | 5 Go | 12 Go |
| Cœurs | 2 | 4 | 8 |
| Part du temps occupée | 70 % | 80 % | 100 % |
| Traduction | titres | titre et début | texte entier |
| Carte graphique | non | non | si elle est utilisable |

Le profil conseillé porte une étiquette verte. Changer de profil remplace les valeurs de ce tableau, la taille des lots et les parts de calcul. Les horaires, la fraîcheur, les sources, les pays suivis et le quota des modèles de langue ne bougent pas. Le budget couvre les modèles d'analyse ; la base, Weaviate et l'interface s'y ajoutent (environ 2,5 Go).

La carte graphique demande `onnxruntime-gpu` et un pilote compatible CUDA. Sans eux, l'écran dit pourquoi elle n'est pas utilisée, et le calcul reste sur le processeur.

## 4. Importer ses réglages

Sur l'ancien poste : **Exporter**. Sur le nouveau : **Importer**. Le fichier contient les réglages et les pays ou acteurs suivis, jamais une clé. Une valeur inconnue fait refuser tout le fichier. Recalibrer après l'import : les vitesses de l'ancien poste ne valent rien ici. La collecte et l'analyse gardent l'état du nouveau poste.

Les données se déplacent avec une sauvegarde : voir « Sauvegarder et restaurer » dans le [RUNBOOK](RUNBOOK.md).

## 5. Lancer

Dans le même écran, activer **Collecte** et **Analyse**. L'estimation annonce les articles attendus, ceux que la machine peut lire et le délai pour vider la file. Si la file grandit, l'écran Santé désigne le réglage le plus utile.

`python -m synoesis.ops supervisor` installe, sous Windows, la tâche qui relance un programme arrêté.

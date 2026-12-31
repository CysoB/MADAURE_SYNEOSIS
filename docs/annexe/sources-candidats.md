# Sources de remplacement : proposition

Rien n'est appliqué : le registre n'a pas été modifié. Les fiches prêtes à copier sont dans [sources-candidats.yaml](sources-candidats.yaml).

Vérifié le 31/12/2026, avec le User-Agent du projet, robots.txt lu d'abord, une requête par seconde et par site. Aucun refus n'a été contourné.

**À décider en premier : ReliefWeb.** Ses flux officiels répondent à nouveau (16 flux du registre testés, tous en HTTP 200, robots.txt favorable). Ils avaient été coupés le 12/12/2026 parce que le site répondait « 406 Blocked due to bot activity ». Les 14 variantes qui passent par Google News sont, elles, interdites par robots.txt et ne donnent rien. Les réactiver suppose de vérifier que l'éditeur accepte bien les robots ; si le 406 revient, il faut les couper de nouveau.

## Sources en échec

« Refus » : l'éditeur dit non. « Injoignable » : aucune réponse depuis cette adresse, en deux passages ; ce n'est pas un refus.

| Source | Pays, langue | État réel | Remplaçante proposée |
|---|---|---|---|
| ouest-france | FR, fr | Refus, robots.txt | sudouest, ladepeche |
| marianne | FR, fr | Refus, HTTP 403 | humanite, causeur |
| japan-times | JP, en | Refus, HTTP 403 | mainichi-en, nippon-com-en |
| politico-playbook | US, en | Refus, HTTP 403 | rollcall |
| gnews-algerie-fr | DZ, fr | Refus, robots.txt ; déjà désactivée | algerie360 |
| reliefweb-gnews et 13 pays | en | Refus, robots.txt de Google News | flux ReliefWeb officiels du registre ; ocha-en en appoint |
| tsa-algerie | DZ, fr | Injoignable | algerie360 |
| burkina24 | BF, fr | Injoignable | netafrique (lefaso et sidwaya déjà au registre) |
| tchadinfos | TD, fr | Injoignable | lepays-tchad, ndjamena-hebdo |
| mosaiquefm-ar | TN, ar | Injoignable | babnet-ar |
| initium-zh | HK, zh | Injoignable | aucune : hk01-zh et mingpao-zh couvrent déjà Hong Kong en chinois |
| ami-mr-ar | MR, ar | Répond : 10 articles, le dernier du jour | aucune, la panne est passée |
| gdelt-maghreb-sahel, signal-gdelt-volume | en | API injoignable | fichiers officiels de `data.gdeltproject.org`, HTTP 200 ; demande un nouveau connecteur |
| signal-portwatch | en | Le service répond ; la requête du projet échoue | aucune : le défaut est à chercher dans la requête |

Le registre note « RobotsDisallowed » pour les cinq sources injoignables : c'est un motif erroné, décrit au point 7 de la [revue](revue.md). Elles peuvent revenir seules.

## Candidates gardées

Toutes sont gratuites, avec robots.txt favorable et HTTP 200.

| Id | Dernier article (UTC) | Langue vue | Propriétaire publié | Preuve |
|---|---|---|---|---|
| algerie360 | 31/12 20:20 | français | « Société éditrice d'Algerie360 », sans autre nom | [contact](https://www.algerie360.com/contact/) |
| humanite | 31/12 19:59 | français | Société nouvelle du journal L'Humanité, Saint-Denis | [mentions légales](https://www.humanite.fr/mentions-legales) |
| causeur | 31/12 15:58 | français | SAS Causeur.fr, détenue par la société Cantio, Paris | [mentions légales](https://www.causeur.fr/mentions-legales) |
| sudouest | 31/12 19:57 | français | SAPESO, Bordeaux | [mentions légales](https://www.sudouest.fr/mentions-legales/) |
| ladepeche | 31/12 20:08 | français | Groupe La Dépêche du Midi, Toulouse | [mentions légales](https://www.ladepeche.fr/page/mentions-legales) |
| mainichi-en | 31/12 05:29 | anglais | The Mainichi Newspapers | [société](https://www.mainichi.co.jp/company/) |
| nippon-com-en | 30/12 21:00 | anglais | Nippon Communications Foundation | [accueil](https://www.nippon.com/en/) |
| rollcall | 31/12 06:30 | anglais | FiscalNote | [à propos](https://rollcall.com/about/) |
| netafrique | 31/12 18:07 | français | Société au capital de 1 000 000 FCFA, Ouagadougou ; nom non publié | [accueil](https://netafrique.net/) |
| lepays-tchad | 31/12 14:56 | français | non publié | |
| ndjamena-hebdo | 31/12 13:03 | français | non publié | |
| babnet-ar | 31/12 20:22 | arabe | non trouvé | |
| ocha-en | 31/12 17:28 | anglais | Nations unies | [site](https://www.unocha.org/) |

- `babnet-ar` est la seule source arabe : elle remplace mosaiquefm-ar.
- `netafrique` mêle actualité et publicité : note de départ D.
- Statut privé pour toutes, sauf nippon-com-en (fondation) et ocha-en (organisation internationale).

## Candidates écartées

| Candidate | Motif |
|---|---|
| Axios | robots.txt refuse |
| Actu.fr, Le Télégramme, The Collective HK, Tunisie Numérique | HTTP 403 |
| InMedia HK | flux ouvert, mais le site répond 403 aux robots : traité comme un refus |
| The Hill | flux ouvert, mais pages en 403 : traité comme un refus |
| Libreinfo.net (BF) | page d'accueil avec des textes de casino en espagnol, signe probable de piratage |
| Tchad One | dernier article du 29/11 |
| Journal du Tchad | dernier article du 29/12, moins actif que les deux retenus |
| Visa-Algérie | sujet trop étroit (visas, devises) |
| Le Matin d'Algérie, Dzair Daily, Interlignes, Reporters, El Watan | injoignables ou connexion coupée |
| AIB, L'Économiste du Faso, Wakat Séra | injoignables |
| Shems FM, Kapitalis en arabe, TAP | injoignables |
| APS, Jawhara FM, Asahi AJW, Le Point, L'Obs, Radio Mauritanie | pas de flux à l'adresse testée |
| Yomiuri (Japan News) | HTTP 202 sans contenu |
| RTHK (HK), 20 Minutes, PBS, NPR Politics | valables, mais non nécessaires : autre statut ou pays déjà couvert |

## Sources sans pays

| Source | Pays proposé | Preuve |
|---|---|---|
| nl-grand-continent | FR | Groupe d'études géopolitiques, 45 rue d'Ulm, Paris ([informations légales](https://legrandcontinent.eu/fr/informations-legales/)) |
| nl-rest-of-world, rest-of-world | à confirmer | la page « à propos » dit « nonprofit », sans pays |
| semafor | à confirmer | la page « à propos » ne donne pas d'adresse |
| noonpost-ar | à confirmer | « équipe de plusieurs pays arabes », sans siège publié |
| nl-reuters-daily-briefing | non vérifié | lu par un service de relais, pas sur le site de l'éditeur |
| un-news, onu-info-ar, onu-info-afrique-fr, reliefweb-* | aucun, volontairement | organisation internationale |
| gdacs-alerts | aucun, volontairement | cadre commun ONU et Commission européenne ([à propos](https://www.gdacs.org/About/overview.aspx)) |
| emsc, eonet, usgs, firms, ucdp, reference-views, signal-*, bluesky, manual-upload, tg-api | aucun, volontairement | capteurs, bases ou canaux mondiaux : un pays fausserait les filtres |

Bilan : 1 source résolue avec preuve, 5 à confirmer (dont Reuters), les autres laissées sans pays à raison.

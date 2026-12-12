---
name: ops-centre-frontend
description: Système visuel et d’interaction du frontend MADAURE SYNOESIS. Centre d’opérations sombre, précis, sobre. Réutilisable comme skill pour d’autres applications d’analyse, de supervision ou d’OSINT.
---

# Skill frontend — Centre d’opérations

Document de référence pour reconstruire, étendre ou transposer le frontend de **MADAURE SYNOESIS**. Il décrit le langage visuel, les composants, les tokens, les layouts et les règles d’interaction. Il sert aussi de skill : un agent ou un développeur peut s’en servir pour concevoir une autre application dans le même registre.

Source de vérité du code : `frontend/src/app/globals.css`, `frontend/src/components/`, `frontend/src/lib/`.

---

## 1. Quand utiliser ce skill

Appliquer ce système quand le produit est un **outil d’analyse**, pas une vitrine :

- centre de commandement, salle d’opérations, tableau de bord de veille ;
- exploration de données datées, sourcées, géolocalisées ;
- interface destinée à un analyste qui passe longtemps à l’écran ;
- besoin de densité, de lisibilité et de confiance, plus que d’effet marketing.

Ne pas appliquer tel quel à : site vitrine, landing marketing, produit grand public coloré, interface « SaaS pastel ».

### Ce qui est transposable

| Garder | Adapter au nouveau métier |
| --- | --- |
| Tokens de couleur, typographie, rayons, grain, grille | Taxonomie (catégories, statuts, types d’entités) |
| Shell : sidebar + zone principale + overlays | Pages et libellés de navigation |
| Primitives : `Panel`, `Badge`, `Button`, `KpiTile`, `Empty`, `Kbd`, `Tip` | Contenu des KPI et définitions |
| Palette sémantique (cyan / violet / ambre / rouge / vert) | Mapping métier des tons |
| Contexte dans l’URL, raccourcis clavier, dates UTC | Schéma des filtres |
| Contenu collecté rendu en texte, liens `http(s)` seulement | Sources de données |

### Ce qui est propre à SYNOESIS

Les six pages, le globe des événements, le statut épistémique, les trois dates (événement / publication / collecte), le graphe d’entités, le panneau Question. Pour une autre application, conserver le **cadre** et remplacer le **vocabulaire métier**.

---

## 2. Intention visuelle

**Nom du langage :** centre d’opérations.

**Caractère :** sobre, précis, sombre par défaut. L’écran ressemble à une salle de veille : fond presque noir, lignes cyan très faibles, panneaux vitrés, chiffres en mono, titres de panneau en petites capitales.

**Ce que l’interface doit communiquer :**

1. On lit des faits datés, pas une narration.
2. Chaque chiffre a une définition.
3. Chaque assertion a un statut et une source.
4. L’état de l’analyse (zone, période, entité) est visible et partageable.

**Ce que l’interface évite :**

- dégradés décoratifs, illustrations, ombres portées génériques ;
- cartes identiques empilées sans hiérarchie ;
- dates locales ambiguës ;
- HTML issu des sources affiché tel quel ;
- mouvement décoratif (fade-and-slide sur chaque section au scroll).

Le seul moment « mémorable » est le **globe** (Command Center et carte). Le reste de l’UI reste calme.

---

## 3. Stack

| Rôle | Choix |
| --- | --- |
| Framework | Next.js 16, App Router, TypeScript strict |
| UI | React 19, Tailwind CSS 4 (`@theme`) |
| Polices | Geist Sans + Geist Mono, paquet `geist`, servies localement |
| Icônes | `lucide-react`, taille `size-4` dans la nav, `size-3.5` dans les listes |
| Primitives accessibles | `radix-ui` (Dialog, Tooltip) |
| Classes | `clsx` + `tailwind-merge` via `cn()` |
| Variantes | `class-variance-authority` (présent, peu utilisé : les tons sont des objets `Record`) |
| Données serveur | TanStack Query (`staleTime` 30 s, `retry` 1, pas de refetch au focus) |
| URL | `nuqs` : le contexte analyste vit dans la query string |
| État UI local | Zustand (`questionOpen`, `paletteOpen`, `sidebarCollapsed`, `live`) |
| Palette de commandes | `cmdk` |
| Toasts | `sonner`, thème dark, position bas-gauche |
| Motion | `motion` (ex-Framer), toujours derrière `useReducedMotion` |
| Carte | MapLibre GL + deck.gl |
| Graphe | Sigma.js v3 + Graphology + ForceAtlas2 |
| Graphiques | ECharts (canvas, tree-shaking des modules) |
| Listes longues | TanStack Virtual |
| Client API | `openapi-fetch` généré depuis l’OpenAPI |

Aucune clé n’atteint le navigateur. Seule variable publique utile : `NEXT_PUBLIC_API_BASE_URL`.

---

## 4. Palette

Fond de référence : `--color-bg` = `#05070D`. Contrastes WCAG mesurés contre ce fond, documentés dans `globals.css`.

### 4.1 Surfaces et texte

| Token Tailwind | Valeur | Rôle | Contraste vs fond |
| --- | --- | --- | --- |
| `bg` | `#05070D` | Fond de page, ciel du globe, halo des labels carte | — |
| `surface` | `rgb(10 15 27 / 0.66)` | Panneaux translucides | — |
| `surface-solid` | `#0A0F1B` | Sidebar, overlays, tooltips, fiches | — |
| `raised` | `rgb(18 26 44 / 0.7)` | Champs, hover de ligne, badges muted | — |
| `line` | `rgb(34 211 238 / 0.14)` | Bordures de repos | — |
| `line-strong` | `rgb(34 211 238 / 0.38)` | Bordures actives, overlays, liens | — |
| `fg` | `#E6EDF7` | Texte principal | 17.1 (AA) |
| `muted` | `#8A9BB4` | Texte secondaire, titres de panneau | 7.1 (AA) |
| `faint` | `#5B6B84` | Métadonnées, placeholders, raccourcis | 3.7 — **grands textes et décoration seulement** |

### 4.2 Accents sémantiques

| Token | Hex | Contraste | Usage |
| --- | --- | --- | --- |
| `cyan` | `#22D3EE` | 11.1 | Accent principal : navigation active, liens, focus, live utile, séries |
| `violet` | `#8B5CF6` | 4.8 | Accent secondaire : inférence, heatmap basse, arcs |
| `violet-text` | `#A78BFA` | 7.4 | Texte violet lisible (badges, titres « informations manquantes ») |
| `amber` | `#F59E0B` | 9.4 | Attention : source unique, hypothèse, zone inhabituelle, probation dégradée |
| `red` | `#F43F5E` | 5.5 | Alerte : contradiction, prévision, échecs, statut dégradé critique |
| `green` | `#10B981` | 7.9 | Succès / live : point live, fait vérifié, largement rapporté, source active |

**Règle :** le violet plein (`#8B5CF6`) ne porte pas de petit texte. Pour du texte violet, utiliser `violet-text`.

**Règle :** `faint` n’est jamais le seul porteur d’une information critique (erreur, statut, valeur KPI).

### 4.3 Tons de badge (`Tone`)

Les badges et puces utilisent six tons. Chaque ton = texte + bordure 40 % + fond 10 % :

```
cyan    → text-cyan border-cyan/40 bg-cyan/10
violet  → text-violet-text border-violet/40 bg-violet/10
amber   → text-amber border-amber/40 bg-amber/10
red     → text-red border-red/40 bg-red/10
green   → text-green border-green/40 bg-green/10
muted   → text-muted border-line bg-raised
```

### 4.4 Palette carte (fond de carte)

Restyle client du style vectoriel (`basemap.ts`). Indépendant des tuiles : OpenFreeMap dark, ou Protomaps PMTiles hors ligne.

| Rôle | Valeur |
| --- | --- |
| Terre | `#070B14` |
| Eau | `#0A1628` |
| Frontières | `rgba(34, 211, 238, 0.35)`, léger flou |
| Routes | `#0E1626`, opacité 0.45 |
| Bâtiments | `#0B1220`, opacité 0.35 |
| Labels | `#6B7C96`, halo `#05070D` |
| Ciel globe | `#05070D` |
| Horizon | `#0B2A3A` |
| Brouillard | `#05070D` |

Heatmap deck.gl (violet → cyan → blanc) :

```
[139, 92, 246, 0]
[139, 92, 246, 90]
[124, 108, 246, 150]
[34, 211, 238, 190]
[125, 232, 247, 225]
[255, 255, 255, 255]
```

Arcs : source cyan `rgba(34, 211, 238, 0.67)`, cible violet `rgba(139, 92, 246, 0.67)`.

Pulse live des points de moins d’une heure : anneau vert `rgb(16, 185, 129)` qui s’estompe.

### 4.5 Couleurs de taxonomie (métier SYNOESIS)

Ces couleurs **ne sont pas** des tokens de chrome. Elles identifient des catégories sur la carte, les listes et le graphe. Pour une autre application, remplacer la table, garder le principe : une pastille ronde de 8 px + libellé.

**Catégories d’événement**

| Clé | Libellé | Couleur |
| --- | --- | --- |
| `political_violence` | Violence politique | `#F43F5E` |
| `protest` | Manifestation | `#F59E0B` |
| `diplomacy` | Diplomatie | `#8B5CF6` |
| `economy` | Économie | `#22D3EE` |
| `natural_disaster` | Catastrophe naturelle | `#FB923C` |
| `cyber` | Cyber | `#10B981` |
| `health` | Santé | `#F472B6` |
| `other` | Autre | `#94A3B8` |

**Types d’entité**

| Type | Couleur |
| --- | --- |
| Personne | `#22D3EE` |
| Organisation | `#8B5CF6` |
| Groupe armé | `#F43F5E` |
| Lieu / ville | `#10B981` |
| Pays | `#34D399` |
| Infrastructure | `#F59E0B` |
| Événement nommé | `#FB923C` |
| Inconnu | `#94A3B8` |

**Arêtes du graphe**

| Relation | Couleur |
| --- | --- |
| `participant_in` | `rgba(34, 211, 238, 0.45)` |
| `located_in` | `rgba(16, 185, 129, 0.45)` |
| `co_mentioned` | `rgba(139, 92, 246, 0.4)` |
| `related_event` | `rgba(245, 158, 11, 0.5)` |
| `claim` | `rgba(230, 237, 247, 0.45)` |

### 4.6 Mapping statut → ton

**Confirmation**

| Niveau | Libellé | Ton |
| --- | --- | --- |
| `single_source` | Source unique | amber |
| `corroborated` | Corroboré | cyan |
| `widely_reported` | Largement rapporté | green |

**Statut épistémique**

| Statut | Libellé | Ton |
| --- | --- | --- |
| `verified_fact` | Fait vérifié | green |
| `reported_claim` | Assertion rapportée | cyan |
| `inference` | Inférence | violet |
| `hypothesis` | Hypothèse | amber |
| `prediction` | Prévision | red |

**Santé des sources**

| Statut | Ton |
| --- | --- |
| `active` | green |
| `probation` | cyan |
| `degraded` | amber |
| `retired` | muted |
| Repli actif / erreurs | amber |
| Échecs consécutifs | red |

---

## 5. Typographie

Deux familles, rôles distincts.

| Famille | Token | Rôle |
| --- | --- | --- |
| Geist Sans | `font-sans` | Interface, titres, corps, navigation |
| Geist Mono | `font-mono` | Chiffres, dates UTC, identifiants, badges, raccourcis, KPI |

`html` porte `lang="fr"` et la classe `dark`. `body` est `antialiased`.

### Échelle observée

| Usage | Classes typiques |
| --- | --- |
| Titre de panneau | `text-xs font-medium tracking-wide text-muted uppercase` |
| Titre de fiche | `text-sm leading-snug font-medium` |
| Corps | `text-sm` ou `text-xs` |
| Métadonnée | `font-mono text-[10px] text-faint` ou `text-[11px]` |
| Badge | `font-mono text-[11px] leading-none` |
| KPI | `font-mono text-2xl font-semibold tabular-nums` |
| Label KPI | `text-[11px] tracking-wide text-muted uppercase` |
| Unité KPI | `text-xs font-normal text-faint` |
| Marque sidebar | `text-xs font-semibold tracking-[0.2em]` + sous-titre `font-mono text-[10px] text-faint` |
| En-tête de tableau | `text-[10px] tracking-wide text-faint uppercase` |
| Tooltip | `text-xs` |

Les titres de panneau sont en capitales **parce qu’ils sont des étiquettes de chrome**, pas des titres éditoriaux. Ne pas étendre ce traitement aux titres d’événement ni au corps.

Chiffres : toujours `tabular-nums` + mono. Nombres formatés `fr-FR`. Valeur absente : `—`.

---

## 6. Fond, grain, chrome global

### Fond

```css
background-color: var(--color-bg);
background-image:
  linear-gradient(rgb(34 211 238 / 0.03) 1px, transparent 1px),
  linear-gradient(90deg, rgb(34 211 238 / 0.03) 1px, transparent 1px);
background-size: 48px 48px;
```

Grille cyan à 3 % d’opacité, pas de 48 px. Elle donne l’échelle « instrument » sans concurrencer le contenu.

### Grain

`body::after` : bruit fractal SVG, opacité 0.05, `pointer-events: none`, `z-index: 100`. Couche fixe au-dessus de tout, sans intercepter les clics.

### Sélection, scroll, focus

- Sélection : `rgb(34 211 238 / 0.3)`.
- Scrollbar WebKit : 8 px, pouce `rgb(34 211 238 / 0.18)`, rayon 8 px.
- Focus visible des boutons : `outline-2 outline-cyan`.
- Champs : bordure `line`, focus `border-line-strong`, pas d’anneau bleu navigateur.

### Mouvement réduit

```css
@media (prefers-reduced-motion: reduce) {
  *, *::before, *::after {
    animation: none !important;
    transition: none !important;
    scroll-behavior: auto !important;
  }
}
```

Côté JS : `useReducedMotion()` coupe l’entrée échelonnée, la rotation du globe, le pulse des points, l’animation des KPI, et calcule ForceAtlas2 en synchrone.

---

## 7. Tokens de forme

| Token / motif | Valeur | Usage |
| --- | --- | --- |
| `--radius-panel` | `12px` | Panneaux, cadre de carte |
| Boutons, liens de nav, chips | `rounded-lg` (8 px) | Contrôles |
| Badges, Kbd, petits chips | `rounded-md` (6 px) | Étiquettes |
| Pastilles | `rounded-full` | Catégories, entités, live-dot |
| Padding page | `p-3` | Toutes les vues |
| Gap entre panneaux | `gap-3` | Grilles de page |
| Gap interne dense | `gap-1.5` / `gap-2` | Filtres, badges |
| Hauteur viewport | `h-dvh` + `overflow-hidden` | Shell plein écran |

### Classe `.panel`

```css
.panel {
  background: var(--color-surface);
  border: 1px solid var(--color-line);
  border-radius: var(--radius-panel);
  backdrop-filter: blur(14px);
}
```

### Classe `.glow`

Réservée à l’état **actif / live**, pas à la décoration :

```css
.glow {
  box-shadow:
    0 0 0 1px rgb(34 211 238 / 0.45),
    0 0 18px rgb(34 211 238 / 0.22);
}
```

Usages : item de navigation actif, panneau `live`.

### Classe `.live-dot`

Point vert 8 px, halo vert, pulse 1.6 s. Signifie « flux connecté » ou « élément de moins d’une heure ». Toujours accompagné d’un libellé ou d’un `aria-label`.

---

## 8. Layout : le Shell

Fichier : `frontend/src/components/shell/Shell.tsx`.

```
┌──────────┬─────────────────────────────────────────────┐
│  MS      │                                             │
│ SYNOESIS │              zone principale                │
│          │              (page courante)                │
│  nav 1–6 │                                             │
│          │                          ┌────────────────┐ │
│  Ctrl K  │                          │ Question       │ │
│  Ctrl J  │                          │ (overlay droit)│ │
│  [       │                          └────────────────┘ │
└──────────┴─────────────────────────────────────────────┘
                 ┌──────────────────────────┐
                 │ Palette Ctrl K (centre)  │
                 └──────────────────────────┘
```

### Sidebar

- Largeur : `w-56` ouverte, `w-14` repliée.
- Fond : `bg-surface-solid/70`, `border-r border-line`, `backdrop-blur`.
- Marque : carré `MS` mono cyan, titre `SYNOESIS`, sous-titre `MADAURE · v0.2`.
- Item actif : `glow border-cyan/50 bg-cyan/10 text-cyan`.
- Item inactif : `border-transparent text-muted hover:text-fg`.
- Raccourci affiché à droite : `⌥1` … `⌥6` en `font-mono text-[10px] text-faint`.
- Pied : Rechercher (`Ctrl K`), Question (`Ctrl J`), Replier (`[`).

### Navigation (SYNOESIS)

| Touche | Route | Libellé | Icône |
| --- | --- | --- | --- |
| Alt+1 | `/` | Command Center | `LayoutDashboard` |
| Alt+2 | `/map` | Carte et chronologie | `Globe2` |
| Alt+3 | `/events` | Événements | `ListTree` |
| Alt+4 | `/graph` | Graphe | `Network` |
| Alt+5 | `/sources` | Sources | `Radar` |
| Alt+6 | `/admin` | Administration | `Settings2` |

Pour une autre application : garder 4 à 7 entrées, une icône, un raccourci `Alt+n`, un libellé métier clair.

### Raccourcis globaux

| Raccourci | Action |
| --- | --- |
| `Ctrl/Cmd + K` | Ouvrir la palette |
| `Ctrl/Cmd + J` | Basculer le panneau Question |
| `Alt + 1…6` | Changer de page (ignoré si le focus est dans un champ) |
| `[` | Replier / déplier la sidebar |
| `Espace` | Lecture / pause de la timeline (page carte, hors champ, hors mode Live) |
| `Entrée` | Envoyer la question (`Maj+Entrée` = nouvelle ligne) |

Les raccourcis sans modificateur ne s’appliquent pas pendant la saisie (`input`, `textarea`, `select`, `contenteditable`).

### Zone principale

`main` : `relative min-w-0 flex-1 overflow-hidden`. Chaque page gère son propre scroll interne. Le shell ne scrolle pas.

---

## 9. Catalogue des composants

Arborescence :

```
frontend/src/components/
  shell/       Shell, nav, Providers, CommandPalette
  ui/          primitives, badges, kpi, dates, Staggered
  command/     CommandCenter
  map/         OpsMap, layers, basemap
  timeline/    Timeline
  events/      EventList, EventSheet, Filters
  graph/       GraphView
  qa/          QuestionPanel, ClaimItem, useAskStream
```

### 9.1 Primitives (`ui/primitives.tsx`)

#### `Panel`

Conteneur standard. En-tête optionnel : titre en capitales muted, actions à droite, point live si `live`. Corps `min-h-0 flex-1`.

Utiliser pour toute zone titrée (liste, santé des sources, graphe, registre). La carte et le globe sont des cadres `rounded-[12px] border border-line`, pas forcément des `Panel`.

#### `Badge`

Puce mono 11 px. Toujours un `tone`. Le contenu est court : statut, compteur, code pays.

#### `Button`

Trois tons :

| Ton | Apparence | Quand |
| --- | --- | --- |
| `default` | bordure `line`, fond `raised`, texte `fg` | Action secondaire |
| `primary` | bordure cyan 60 %, fond cyan 15 %, texte cyan | Action principale (Envoyer, Lecture, Ajouter) |
| `ghost` | sans bordure, texte muted | Fermer, actions discrètes |

Taille compacte : `px-2.5 py-1.5 text-xs`. Désactivé : `opacity-40`.

#### `ExternalLink`

N’accepte que `http://` ou `https://`. Sinon, le texte s’affiche sans lien. `target="_blank"`, `rel="noopener noreferrer"`. Soulignement `decoration-line-strong`, hover cyan.

#### `Tip`

Tooltip Radix, délai 150 ms, contenu dans un `.panel` `bg-surface-solid/95`. Utilisé pour les définitions de KPI, les extraits de citation, la formule de fiabilité.

#### `Kbd`

Touche clavier : bordure `line`, fond `raised`, mono 10 px muted.

#### `Empty`

Message centré `text-sm text-muted`, padding vertical. L’état vide **oriente** : « Sélectionnez un événement… », « Choisissez une entité… », « Aucun événement pour ces filtres. »

### 9.2 Badges métier (`ui/badges.tsx`)

- `ConfirmationBadge` : niveau + nombre d’origines indépendantes.
- `EpistemicBadge` : statut de l’assertion.
- `CategoryBadge` : pastille couleur + libellé, sans fond de badge.

### 9.3 KPI (`ui/kpi.tsx`)

`KpiTile` : panneau compact, label en capitales, valeur animée en mono, unité faint. La définition s’affiche au survol (`Tip`). Aucun KPI n’est produit par un LLM.

`AnimatedNumber` : interpolation 0,9 s `easeOut`. Si mouvement réduit, affichage immédiat.

### 9.4 Dates (`ui/dates.tsx`)

`ThreeDates` : trois colonnes (ou une ligne compacte). Labels : Événement, Publication, Collecte. Valeurs UTC mono. Les trois dates ne sont jamais fusionnées.

### 9.5 Entrée (`ui/Staggered.tsx`)

Entrée des blocs du Command Center : opacité 0 → 1, `y: 8`, durée 0,35 s, délai `index * 0.06`. Désactivée si mouvement réduit. Ne pas réutiliser pour chaque carte d’une liste.

### 9.6 Filtres de contexte (`events/Filters.tsx`)

Puces de catégorie : pastille + libellé, `aria-pressed`. Actif : `border-line-strong bg-raised text-fg`. Inactif : `border-line text-muted`. Pays actifs : badge cyan avec `×`. Zone bbox : badge violet `zone ×`. Tout écrit dans l’URL.

### 9.7 Liste d’événements (`events/EventList.tsx`)

Liste virtualisée, hauteur de ligne 72 px. Ligne sélectionnée : `bg-cyan/10` + barre inset cyan 2 px à gauche. Fraîcheur < 1 h : `live-dot`. Métadonnées : lieu · date UTC en mono faint.

### 9.8 Fiche d’événement (`events/EventSheet.tsx`)

Panneau latéral `bg-surface-solid/92`, bordure `line-strong`. Ordre de lecture :

1. Badges (catégorie, confirmation, épistémique, contradictions).
2. Titre.
3. Lieu + précision + coordonnées.
4. Trois dates.
5. Sources groupées par origine (reprises d’une même dépêche = une origine).
6. Contradictions (cadre rouge).
7. Entités (chips vers le graphe).
8. Assertions citées (statut, taint, citation).
9. Historique (timeline verticale).

### 9.9 Carte (`map/OpsMap.tsx` + `layers.ts`)

- Chargement dynamique, `ssr: false`.
- Centre initial `[12, 28]`, zoom 1.4 (Command Center) ou 1.6 (carte).
- Projection `globe`, bascule Mercator au zoom (MapLibre).
- Contrôle de navigation sans boussole, en haut à droite.
- Couches : heatmap, points, arcs, zones imprécises.
- Rayon du point = niveau de confirmation : 4 / 6,5 / 9 px.
- Localisation pays seulement : disque ~260 km, remplissage hachuré, jamais un point « précis ».
- Zoom ≤ 2.2 : agrégation H3, le bbox URL est vidé.
- Command Center : rotation lente du globe si zoom < 3, pause au drag, coupée si mouvement réduit.
- Overlay HUD : compteur 24 h, alertes de zones inhabituelles, panneau Couches.

### 9.10 Timeline (`timeline/Timeline.tsx`)

Histogramme ECharts, barres cyan 55 %. Brush `dataZoom`. Modes Historique / Live (Live = vert). Lecture ×1 à ×16. Sélecteur de date de référence : événement ou publication. Fenêtre écrite dans l’URL (`from`, `to`).

### 9.11 Graphe (`graph/GraphView.tsx`)

Sigma, labels Geist 11 px `#C7D2E3`. Nœud focus taille 14. Taille d’entité liée au log des mentions. Layout ForceAtlas2, arrêt après 2,5 s. Survol : panneau flottant en haut à droite. Clic nœud : recentre l’entité ou ouvre l’événement.

### 9.12 Question (`qa/QuestionPanel.tsx`)

Overlay droit, largeur `min(460px, 100vw - 1.5rem)`, ancré `top-3 right-3 bottom-3`, `z-40`. Entrée `x: 40` / 0,2 s.

Structure :

1. En-tête + raccourci.
2. Bandeau de contexte (pays, période, entité).
3. Suggestions si vide.
4. Stream : curseur cyan clignotant.
5. Badges tier / intent / TTFT.
6. Abstention (cadre ambre).
7. Preuves par événement.
8. Assertions citées + puces `[n]`.
9. Données T0 en `<pre>` mono.
10. Informations manquantes (cadre violet).
11. Assertions retirées (texte faint).
12. Zone de saisie + case « sources en probation » + Envoyer / Arrêter.

Le panneau hérite du contexte URL. Il n’est pas une page.

### 9.13 Citations (`qa/ClaimItem.tsx`)

Contenu collecté rendu en **texte** (React échappe). Puce de citation : `[n]` cyan, tooltip avec titre, source, fiabilité, date, extrait. URL non `http(s)` : pas de lien.

### 9.14 Palette (`shell/CommandPalette.tsx`)

Dialog centré, `top: 18vh`, largeur `min(620px, 92vw)`. Overlay `bg-bg/70 backdrop-blur-sm`. Recherche : pages, « Poser une question… », entités (≥ 2 caractères), événements. Item sélectionné : `bg-cyan/10`.

### 9.15 Providers (`shell/Providers.tsx`)

QueryClient, adaptateur `nuqs`, `Tooltip.Provider`, `Toaster` dark bas-gauche, toasts en `.panel`.

---

## 10. Pages

Chaque page : `p-3`, grille pleine hauteur, `Suspense` si elle lit l’URL.

### Command Center `/`

```
┌──────────────────────────────────────────────┐
│ KPI  KPI  KPI  KPI  KPI  KPI  KPI            │
├────────────────────────────┬─────────────────┤
│                            │ Fil live        │
│         Globe 24 h         │ Activité        │
│                            │ Entités         │
│                            │ Santé sources   │
└────────────────────────────┴─────────────────┘
```

`xl:grid-cols-[1fr_360px]`. KPI : 2 / 4 / 7 colonnes selon la largeur. Globe : heatmap + points, arcs et zones coupés. Fil live SSE. Entrée échelonnée des blocs.

### Carte `/map`

```
┌─────────────────────────────┬──────────────┐
│ Couches          Carte      │ Liste ou     │
│                             │ fiche        │
│ Filtres catégories          │              │
├─────────────────────────────┴──────────────┤
│ Timeline  Historique / Live  brush         │
└────────────────────────────────────────────┘
```

`lg:grid-cols-[minmax(0,1fr)_380px]`. La carte ignore le bbox (monde entier filtré). La liste suit la zone visible. Clic point → `event` dans l’URL → fiche à la place de la liste.

### Événements `/events`

Liste filtrable à gauche, fiche à droite (`minmax(380px, 40%)`). Sans sélection : panneau vide « Sélectionnez un événement pour ouvrir sa fiche. »

### Graphe `/graph`

Colonne 300 px (recherche d’entité + chronologie) + panneau graphe. Contrôles : profondeur 1–2, filtres de relation, curseur « État au » (0–30 jours).

### Sources `/sources`

Formulaire d’ajout (validation → healthcheck → probation → test) puis tableau du registre. Fiabilité : note A–F + score, formule au survol.

### Administration `/admin`

KPI LLM (jetons, budget, 429, TTFT client), histogramme entrée/sortie, tableau par modèle, traces JSONL.

---

## 11. Contexte partagé (URL)

Fichier : `frontend/src/lib/context.ts`.

**Une vue = un lien.** Le contexte analyste n’est pas un store opaque.

| Paramètre | Type | Rôle |
| --- | --- | --- |
| `bbox` | string | Zone visible (carte, zoom > 2.2) |
| `country` | string[] | Codes pays |
| `cat` | string[] | Catégories |
| `from` / `to` | ISO datetime | Fenêtre temporelle |
| `dateField` | `event` \| `published` | Date de référence |
| `entity` | string | Entité focus |
| `event` | string | Événement ouvert |

`history: "replace"` : les filtres ne polluent pas l’historique.

Le panneau Question lit `country`, `from`, `to`, `entity` et les envoie à l’API.

État purement UI (ouvertures, sidebar, live) : Zustand, **pas** l’URL.

Pour une autre application : identifier 4 à 8 dimensions de contexte métier, les sérialiser, faire lire ces dimensions par toutes les vues et par le panneau d’assistance.

---

## 12. Données, live, formatage

### Fetch

- Client typé OpenAPI.
- `unwrap()` : payload ou exception ; TanStack Query gère retry et erreur.
- `placeholderData: keepPreviousData` sur carte, histogramme, événements : pas de flash vide pendant un filtre.
- KPI et sources : refetch 60 s. Admin : 30 s.

### Live

- `EventSource` sur `/stream/live`.
- Fil Command Center : 60 items max.
- Invalidation groupée des queries après 2 s (évite le thrashing).
- Mode Live carte : fenêtre glissante 24 h, lecture timeline désactivée.

### Question en streaming

POST `/ask/stream`, lecture SSE manuelle (`readSse`) car `EventSource` ne fait que du GET. Événements : `meta`, `token`, `result`, `error`. TTFT mesuré dans le navigateur, renvoyé à `/admin/client-timing`.

### Dates

Toujours UTC, libellé explicite :

- avec heure : `YYYY-MM-DD HH:MM UTC`
- sans heure : `YYYY-MM-DD`
- absente : `inconnue`
- âge relatif : `à l'instant`, `il y a N min`, `il y a N h`, `il y a N j`
- fraîcheur : moins d’une heure

### Nombres

`toLocaleString("fr-FR")`. Absent : `—`.

---

## 13. Motion

| Moment | Traitement |
| --- | --- |
| Entrée Command Center | Stagger 60 ms, 350 ms, `y: 8` |
| Ouverture Question | slide 40 px + fondu, 200 ms |
| KPI | compteur 900 ms |
| Live dot | pulse 1.6 s |
| Globe Command Center | rotation lente, pause à l’interaction |
| Points < 1 h | anneau qui s’étend |
| Stream de réponse | curseur cyan `animate-pulse` |
| Hover / focus | `transition-colors` seulement |

Pas d’animation d’entrée sur les listes virtualisées, les tableaux, les pages Sources et Admin.

---

## 14. Accessibilité et sécurité d’affichage

- Contraste AA sur le texte utile (voir §4). `faint` limité.
- `aria-label` sur la nav, la carte, la fiche, la question, les boutons icône.
- `aria-pressed` sur les filtres à bascule.
- `aria-live="polite"` sur le texte streamé.
- Titre de dialog en `sr-only` pour la palette.
- Focus clavier visible (cyan).
- `prefers-reduced-motion` respecté en CSS et en JS.
- Contenu collecté : jamais `dangerouslySetInnerHTML`. Test unitaire : HTML hostile reste du texte, `javascript:` n’est pas un lien.
- Liens externes : `noopener noreferrer`, pas de referrer (`Referrer-Policy: no-referrer`).
- CSP : scripts `'self'`, réseau limité à l’API et aux tuiles, pas de frames, pas d’objets.
- `robots: noindex`.

---

## 15. Voix de l’interface

Langue : **français**. Ton : factuel, court, sans marketing.

| Situation | Exemple |
| --- | --- |
| Action | « Envoyer », « Ajouter puis tester », « Arrêter » |
| Vide | « En attente de nouveaux éléments… » |
| Erreur | « Événement introuvable. », message API brut |
| Abstention | « Abstention : … » (ambre, raison explicite) |
| Manque | « Informations manquantes » + texte |
| Citation retirée | « N assertion(s) retirée(s) : citation absente ou hors contexte. » |

Les libellés nomment ce que l’analyste comprend : « Sources par origine », « État au », « Date de référence ». Pas de jargon d’implémentation dans le chrome (pas de « webhook », pas de « payload »).

Les titres de panneau peuvent rester en capitales. Les phrases d’aide restent en casse de phrase.

---

## 16. Recettes CSS / Tailwind à copier

### Tokens Tailwind 4

```css
@import "tailwindcss";

@theme {
  --color-bg: #05070d;
  --color-surface: rgb(10 15 27 / 0.66);
  --color-surface-solid: #0a0f1b;
  --color-raised: rgb(18 26 44 / 0.7);
  --color-line: rgb(34 211 238 / 0.14);
  --color-line-strong: rgb(34 211 238 / 0.38);
  --color-fg: #e6edf7;
  --color-muted: #8a9bb4;
  --color-faint: #5b6b84;
  --color-cyan: #22d3ee;
  --color-violet: #8b5cf6;
  --color-violet-text: #a78bfa;
  --color-amber: #f59e0b;
  --color-red: #f43f5e;
  --color-green: #10b981;
  --font-sans: var(--font-geist-sans), ui-sans-serif, system-ui, sans-serif;
  --font-mono: var(--font-geist-mono), ui-monospace, monospace;
  --radius-panel: 12px;
}
```

### Champ texte

```
rounded-md border border-line bg-raised px-2 py-1 text-xs
placeholder:text-faint focus:border-line-strong focus:outline-none
```

### Ligne de liste

```
hover:bg-raised
sélection : bg-cyan/10 shadow-[inset_2px_0_0_var(--color-cyan)]
```

### Chip d’entité

```
inline-flex items-center gap-1.5 rounded-md border border-line px-2 py-0.5 text-xs
hover:border-line-strong
+ pastille size-1.5 ou size-2 rounded-full
```

### Overlay

```
panel border-line-strong bg-surface-solid/90 (ou /95) shadow-2xl
```

### Segmented control

```
flex rounded-lg border border-line p-0.5
actif : bg-cyan/15 text-cyan   (ou bg-green/15 text-green pour Live)
```

### Tableau

```
w-full text-xs
thead : text-[10px] tracking-wide text-faint uppercase
tr : border-b border-line/60 hover:bg-raised/60
cellules numériques : font-mono
```

### ECharts (thème maison)

- Fond tooltip `#0A0F1B`, bordure `rgba(34,211,238,0.35)`, texte `#E6EDF7`.
- Axes `#8A9BB4`, lignes `rgba(34,211,238,0.2)` ou `0.08`.
- Série principale `#22D3EE`, série secondaire `#8B5CF6`.
- `animation: false` sur la timeline (le brush doit rester immédiat).

---

## 17. Checklist pour une nouvelle application

1. Copier les tokens, le fond grille, le grain, `.panel`, `.glow`, `.live-dot`, le reduced-motion.
2. Charger Geist Sans + Mono localement. `lang` de la langue produit. Thème sombre unique au départ.
3. Poser le Shell : sidebar repliable, 4–7 routes, `Alt+n`, `Ctrl+K`, un overlay d’assistance `Ctrl+J` si le produit en a un.
4. Implémenter les primitives avant les pages : `Panel`, `Badge`, `Button`, `Empty`, `Kbd`, `Tip`, `ExternalLink`.
5. Définir la taxonomie métier (couleurs de pastilles) **séparée** des tons sémantiques.
6. Mettre le contexte partageable dans l’URL. Garder l’état d’ouverture en store local.
7. Toute valeur chiffrée : mono, `tabular-nums`, définition au survol, `—` si absente.
8. Toute date : fuseau explicite, jamais fusionner des horodatages de natures différentes.
9. Contenu externe : texte échappé, liens `http(s)` seulement.
10. Cartes / graphes / charts : restyler vers la palette maison, tooltips `#0A0F1B`.
11. Motion : un seul moment d’entrée par vue d’accueil ; le reste répond à une action.
12. Vérifier contraste, focus, `aria-*`, reduced-motion, mobile (`grid-cols-1` puis breakpoints `md` / `lg` / `xl`).
13. Aucune clé API dans le bundle client.
14. Toasts bas-gauche, classe `panel`, thème dark.

---

## 18. Anti-patterns (à ne pas introduire)

- Fond crème, accent terracotta, serif display : autre langage.
- Mode clair improvisé sans recalculer les contrastes.
- `violet` (`#8B5CF6`) en petit texte.
- `faint` pour une erreur ou un KPI.
- Glow sur tous les panneaux.
- Point live sans signification temporelle ou de connexion.
- Dates locales sans fuseau.
- Fusionner « publié » et « collecté ».
- Afficher du HTML de source.
- Lien `javascript:` ou `data:`.
- Filtres uniquement en mémoire (vue non partageable).
- Page dédiée pour l’assistance si le contexte doit suivre l’analyste.
- Animation d’entrée sur chaque ligne de liste.
- Ombres `rgba(0,0,0,.1)` génériques à la place des bordures cyan.
- Icônes sans libellé accessible.
- KPI sans définition.

---

## 19. Fichiers de référence

| Sujet | Fichier |
| --- | --- |
| Tokens, grain, panel, glow, motion CSS | `frontend/src/app/globals.css` |
| Layout racine, polices, métadonnées | `frontend/src/app/layout.tsx` |
| Shell et raccourcis | `frontend/src/components/shell/Shell.tsx` |
| Navigation | `frontend/src/components/shell/nav.ts` |
| Palette de commandes | `frontend/src/components/shell/CommandPalette.tsx` |
| Providers | `frontend/src/components/shell/Providers.tsx` |
| Primitives | `frontend/src/components/ui/primitives.tsx` |
| Badges métier | `frontend/src/components/ui/badges.tsx` |
| KPI | `frontend/src/components/ui/kpi.tsx` |
| Trois dates | `frontend/src/components/ui/dates.tsx` |
| Taxonomie et couleurs métier | `frontend/src/lib/taxonomy.ts` |
| Contexte URL | `frontend/src/lib/context.ts` |
| Format dates / nombres | `frontend/src/lib/format.ts` |
| Store UI | `frontend/src/lib/store.ts` |
| Carte | `frontend/src/components/map/` |
| Timeline | `frontend/src/components/timeline/Timeline.tsx` |
| Question | `frontend/src/components/qa/` |
| CSP et en-têtes | `frontend/next.config.ts` |
| Décision stack front | `docs/DECISIONS.md` (D26–D28, D30) |

---

## 20. Comment un agent doit s’en servir

Quand on demande une nouvelle UI « dans le style SYNOESIS » ou « centre d’opérations » :

1. Lire ce document en entier avant d’écrire du CSS.
2. Partir des tokens et des primitives, pas d’un kit shadcn par défaut.
3. Dessiner d’abord le shell et une page dense, puis les overlays.
4. Nommer les couleurs par token (`bg-bg`, `text-muted`, `border-line`), jamais par hex ad hoc, sauf taxonomie métier et canvas (carte, graphe, ECharts) où le hex est inévitable.
5. Si le brief impose un autre métier, remplacer taxonomie, pages et copy ; conserver palette, typo, densité, URL-contexte et règles de sécurité d’affichage.
6. Si le brief impose un autre langage visuel, ne pas mélanger : ce skill ne s’applique plus.

Fin du skill.

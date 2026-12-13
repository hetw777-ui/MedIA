---
name: TikTok Ego Dimensions
description: >-
  Utiliser ce skill pour produire une vidéo TikTok verticale 9:16 en français
  sans effet 8-bit, dans le style de la vidéo d'Ego sur les dimensions (voix
  ElevenLabs Adrian Laurent, stickman N&B, plans cinéma variés, effets immersifs
  et ludiques).
---
# Production de vidéos TikTok — Style Ego Dimensions (Stickman Noir & Blanc, 9:16, français)

Recette pour produire une vidéo TikTok verticale 9:16 (30 s à 1 min 05) **sans aucun effet 8-bit**, inspirée de la direction artistique et narrative de la vidéo d'Ego *« Les dimensions expliquées par un stickman »* : noir et blanc minimaliste façon papier/crayon, stickman expressif façon « Steve », plans cinéma variés à chaque nouvelle idée, effets immersifs et ludiques, schémas géométriques au trait fin et humour pince-sans-rire.

## 1. Script et narration (Audio-First)
1. **Accroche obligatoire** : toujours commencer dès la première seconde par une **question intéressante** qui intrigue immédiatement.
2. **Ton et mise en scène façon Ego (Dimensions)** :
   - Le narrateur joue un **« savant » posé, drôle et pince-sans-rire** qui mène une expérience sur un stickman (type « Steve ») et lui parle directement, ainsi qu'au public.
   - Phrases courtes, claires, rythmées, pédagogiques mais amusantes, conclues par une chute ou un mini « rapport d'expérience ».
3. **Voix-off (Audio-First)** :
   - **Voix officielle ElevenLabs** : **Adrian Laurent - Documentary Narrator** (`voice_id`: `dA8FBAV3PyQ1kS8tHqyE`, modèle `eleven_multilingual_v2`, `generations_count: 1`). En dernier recours si ElevenLabs est indisponible, `edge-tts` (`fr-FR-HenriNeural`, vitesse `0%`). Ne **jamais** utiliser le clonage local XTTS-v2.
   - Séparer `display_text` et `tts_text` (nombres/heures normalisés en français) pour garantir zéro bug de prononciation.
   - Générer l'audio en premier, mesurer chaque phrase et piloter 100 % des animations depuis `timeline.json`.

## 2. Mise en scène : Plans cinéma variés (Obligatoire)
1. **Changer de plan cinéma à chaque nouvelle idée ou explication** : ne **jamais** rester figé dans le même cadrage frontal fixe d'un bout à l'autre de la vidéo.
2. Alterner consciemment des cadrages cinématographiques nets entre chaque segment :
   - **Plan large d'ensemble** (salle d'expérience derrière la vitre avec cadran gradué, ou vue globale de la pièce),
   - **Plan moyen** (action du stickman et des objets au centre),
   - **Gros plan / insert très serré** (visage/yeux blancs du personnage, détail d'un objet, main/patte qui pousse un élément, aiguille du cadran qui tourne),
   - **Vue du dessus / plongée** (plan architectural, trajectoire, schéma géométrique vu de haut),
   - **Contre-plongée ou zoom/travelling lent** pour les moments dramatiques ou comiques (y compris bascule en négatif fond noir / traits blancs).

## 3. Direction artistique & effets immersifs (Noir & Blanc intégral, Haute Définition 1080×1920)
1. **Résolution native** : rendre directement en **1080×1920** (30 fps, traits vectoriels/dessinés nets avec antialiasing propre, **zéro effet pixel art / 8-bit**).
2. **Palette strictement Noir, Blanc et Gris** : fond papier légèrement texturé (`#F7F7F5` / `#ECECE8`), encre noire (`#111111`), gris d'ombrage (`#6E6E6E`, `#BDBDBD`), séquences en négatif noir (`#0B0B0B`) + traits blancs (`#F7F7F5`), et accent rouge griffonné ultra-rare (`#D92626`) pour une flèche ou un mot-clé.
3. **Le Stickman (façon « Steve »)** : silhouette noire pleine, grosse tête ronde, **deux petits yeux blancs en points**, membres épais arrondis, très expressif.
4. **Effets immersifs et ludiques sur les éléments montrés** : donner vie aux schémas et objets à l'écran avec des effets dessinés ludiques (lignes de vitesse, ondes de choc concentriques, rebonds élastiques, flèches et annotations qui se tracent à la main, petites étincelles/gouttes d'expression autour du stickman, secousses de caméra sur les chocs, bascules en négatif et compteurs/cadrans animés).
5. **Repères visuels & mise en page 9:16** : petite étiquette sobre d'étape en coin, vitre d'observation et cadran gradué utilisés sur les plans d'ensemble ou en insert dédié (sans figer tous les plans dans le même cadre), sous-titres sobres bien aérés et placés assez haut pour rester clairement au-dessus de l'interface basse TikTok (`y = 1320..1500`, zone basse `y > 1520` libre).

## 4. Ambiance sonore et mixage
1. Musique légère, discrète et un peu décalée/curieuse (~−20 dB sous la voix) + bruitages ludiques et immersifs synchronisés aux effets visuels (pop, whoosh, griffonnage craie/crayon, pas, chocs, clics de cadran/levier).
2. Mixage propre : −15 LUFS, crête ≤ −2 dB, zéro saturation. Encodage H.264 `yuv420p`, AAC 192 kb/s, `-movflags +faststart`.

## 5. Vérification obligatoire avant livraison
1. Inspecter une planche contact (6 captures) avec `Read` : vérifier la **variété réelle des plans cinéma**, les effets ludiques, le centrage strict, les traits N&B nets, et l'espace propre autour des sous-titres.
2. Vérifier le MP4 final avec `videoReview` (prononciation propre, synchro audio-visuelle, variété des plans, humour/clarté).
3. Livrer la vidéo en pièce jointe **avant** le message texte contenant le script utilisé.

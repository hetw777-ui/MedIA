---
name: TikTok Ego OpenAI
description: >-
  Utiliser ce skill par défaut pour produire une vidéo TikTok verticale 9:16 en
  français sans effet 8-bit, avec la qualité HD épurée style Ego, la voix
  officielle ElevenLabs Adrian Laurent, un univers visuel et une structure
  conçus sur mesure pour chaque sujet (jamais répétitif), des plans cinéma
  variés toutes les 3–5 s et des effets immersifs et ludiques.
---
# Production de vidéos TikTok — Style Ego (Motion Design HD sur mesure, 9:16, français)

Recette pour produire une vidéo TikTok verticale 9:16 **sans aucun effet 8-bit**, inspirée de la qualité narrative et graphique d'Ego : motion design HD épuré et cinématographique, plans cinéma variés, effets immersifs et ludiques, rythme calibré sur la rétention TikTok et synchronisation exacte audio-animation — **avec un univers visuel et une structure conçus sur mesure pour chaque sujet (jamais un template répétitif)**.

## 1. Durée, rétention & script (Audio-First)
1. **Accroche obligatoire (< 2 s)** : toujours commencer dès la première seconde par une **question intéressante** + mouvement visuel immédiat pour franchir la fenêtre critique de scroll (2–3 s).
2. **Rythme calibré sur la concentration moyenne** : introduire une relance visuelle (changement de plan cinéma ou effet immersif) toutes les **3 à 5 secondes** pour maintenir l'attention sans lasser.
3. **Durée instructive et rentable** :
   - Si l'utilisateur ne fixe pas de durée, calibrer entre **35–45 s** pour maximiser le taux de complétion viral, ou **61–65 s** quand l'objectif vise la monétisation directe TikTok (seuil > 1 min), en laissant toujours assez de secondes pour délivrer une vraie valeur instructive.
4. **Narration non linéaire et adaptée au sujet** :
   - Ton posé, précis, immersif, phrases courtes et percutantes.
   - Varier la construction narrative d'un short à l'autre (démarrer in medias res, par un contraste visuel, un paradoxe, une scène concrète ou un chiffre choc plutôt que toujours la même progression linéaire).
5. **Voix-off (Audio-First)** :
   - **Voix officielle ElevenLabs (par défaut)** : **Adrian Laurent - Documentary Narrator** (`voice_id`: `dA8FBAV3PyQ1kS8tHqyE`, modèle `eleven_multilingual_v2`, `generations_count: 1`, générée en un seul appel). En dernier recours si ElevenLabs est indisponible, `edge-tts` (`fr-FR-HenriNeural`, vitesse `0%`). Ne **jamais** utiliser le clonage local XTTS-v2.
   - Séparer `display_text` et `tts_text` (normalisé phonétiquement) pour éviter tout bug de prononciation.
   - Générer l'audio en premier, mesurer chaque phrase et construire `timeline.json` pour piloter toutes les animations sans aucun décalage.

## 2. Direction artistique sur mesure (Zéro template répétitif, HD 1080×1920)
1. **Règle d'or — Adapter chaque short à son sujet** : ne **jamais** réutiliser mécaniquement le même schéma (couloir blanc → cube noir → terminal) d'une vidéo à l'autre. Concevoir des décors, objets, métaphores visuelles et touches de couleur spécifiques au thème (ex. : scène/trophées/néons stylisés pour le gaming, architecture/cartes/dossiers pour une enquête, laboratoire/cubes LED uniquement si le sujet est l'IA ou la tech, schémas physiques/objets du quotidien pour la science ou la culture).
2. **Résolution native** : rendre directement en **1080×1920** (30 fps, antialiasing propre et net, aucun effet pixel art).
3. **ADN graphique commun** : design vectoriel/3D épuré, fort contraste, lisibilité immédiate, typographie moderne centrée (`x = 540`) avec beaucoup de vide autour, sous-titres bien aérés au-dessus de la zone basse TikTok (`y < 1560`).
4. **Plans cinéma variés (toutes les 3 à 5 s)** : alterner plan large d'ensemble, plan moyen, gros plan / insert serré, plongée / vue du dessus, contre-plongée, split-screen, travelling ou zoom dynamique avec inertie.
5. **Effets immersifs et ludiques sur les éléments montrés** : animer vivement les objets à l'écran (impulsions lumineuses, micro-animations physiques avec rebond/inertie, surlignages progressifs, compteurs dynamiques, particules discrètes, transitions visuelles créatives d'un plan à l'autre synchronisées sur la voix).

## 3. Ambiance sonore et mixage
1. Musique d'ambiance adaptée au sujet (ou issue de la galerie Suno de l'utilisateur dès qu'elle est fournie), mixée ~−20 dB sous la voix + effets sonores immersifs et ludiques synchronisés aux actions visuelles (whoosh, pops, clics, impacts), toujours nettement sous la voix (−15 à −20 dB) pour ne jamais masquer un mot.
2. Mixage propre : −15 LUFS, crête ≤ −2 dB, zéro saturation. Encodage H.264 `yuv420p`, AAC 192 kb/s, `-movflags +faststart`.

## 4. Vérification obligatoire et livraison
1. Inspecter une planche contact (6 captures) avec `Read` : vérifier l'originalité visuelle adaptée au sujet, la variété des plans cinéma, le centrage strict et l'espace généreux autour du texte.
2. Vérifier le MP4 final avec `videoReview` (prononciation propre, mixage audio clair, synchro audio-visuelle, esthétique sur mesure).
3. Livrer la vidéo en pièce jointe **avant** le message texte contenant le script utilisé + une **légende et des hashtags TikTok prêts à copier-coller**.

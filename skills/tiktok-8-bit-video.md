---
name: TikTok 8-bit Video
description: >-
  Utiliser ce skill pour produire une vidéo TikTok verticale 9:16 en pixel art
  8-bit (NES/Game Boy, 5 couleurs) commençant toujours par une question
  intéressante, avec plans cinéma variés, effets immersifs et ludiques, voix-off
  en français, musique chiptune discrète, centrage rigoureux et synchronisation
  exacte audio-animation.
---
# Production de vidéos TikTok 8-bit (9:16, français)

Recette complète pour produire en une seule passe une vidéo TikTok verticale 9:16 (35 s à 1 min 05, léger dépassement toléré si demandé) en pixel art 8-bit style NES/Game Boy, avec voix-off en français, musique chiptune discrète, plans cinéma variés, effets immersifs et ludiques, et synchronisation stricte entre audio, animations et sous-titres.

## 1. Script et préparation TTS (Audio-First)
1. **Accroche obligatoire** : toujours commencer la vidéo par une **question intéressante** (courte, percutante et qui pique la curiosité dès la première seconde).
2. Rédiger un script rythmé en français (phrases courtes, style explainer/tuto), découpé en 5 à 6 segments cohérents.
3. Séparer systématiquement pour chaque phrase :
   - `display_text` : texte propre affiché dans la boîte de sous-titres (avec accents français `É È Ê À Ç Ô Î Ù Œ`).
   - `tts_text` : texte normalisé pour la synthèse vocale afin d'éviter tout bug de prononciation sur les acronymes, chiffres ou anglicismes (ex. `8-bit` → `huit bits`, `CRM` → `C R M`, `IA` → `I A`, `CPU` → `C P U`, `99 %` → `quatre-vingt-dix-neuf pour cent`).
4. Générer l'audio **en premier**, phrase par phrase, avec **ElevenLabs** (modèle `eleven_multilingual_v2`, `generations_count: 1`, voix validée) ou `edge-tts` (`fr-FR-HenriNeural`, vitesse naturelle `rate="+0%"`, ne **jamais** accélérer au-delà de `+2%`, ne pas utiliser le clonage local XTTS-v2) :
   - Capturer les durées exactes (`ffprobe`) et les word-boundaries de chaque phrase, avec un silence propre de 150 à 250 ms entre phrases.
   - Vérifier qu'aucun fichier audio n'est vide, tronqué ou anormalement court/long par rapport au nombre de mots.

## 2. Synchronisation stricte (Zéro décalage)
1. Construire un fichier `timeline.json` unique à partir des durées audio réellement mesurées.
2. Chaque animation visuelle et chaque changement de plan doit être déclenché par l'index de la phrase ou du mot (`phrase.start`, `phrase.end`, `t_rel = t - phrase.start`), **jamais** par un timestamp codé en dur indépendamment de l'audio.
3. Si une phrase énumère plusieurs éléments visuels, caler chaque allumage sur le timestamp exact du mot correspondant.

## 3. Plans cinéma variés, Effets ludiques & Grille visuelle 8-bit
1. **Plans cinéma obligatoires** : changer de cadrage à chaque nouvelle idée ou explication au lieu de garder un plan fixe identique toute la vidéo. Varier entre plan large d'ensemble, plan moyen, gros plan / insert sur un détail ou un visage/écran, vue du dessus (plongée), contre-plongée, et travellings/zooms nets en pixel art.
2. **Effets immersifs et ludiques en pixel art** : dynamiser les éléments montrés (étoiles/particules pixelisées, flashs d'impact, mini-secousses d'écran rétro, barres de vie/progression animées, ondes de signal cyan/magenta, bulles « ! » ou « ? », transitions rideau/scanline NES synchronisées sur la voix).
3. **Canvas basse résolution** : dessiner chaque image sur une grille exacte `135×240` (ratio 9:16), sans aucun antialiasing, puis agrandir en `1080×1920` par facteur entier `8×` avec `Image.NEAREST`.
4. **Palette stricte de 5 couleurs uniquement** :
   - Noir `#000000`
   - Dark Teal `#0B3B49`
   - Cyan `#00F0FF`
   - Blanc `#FFFFFF`
   - Magenta `#FF00AA`
5. **Police bitmap pixel** : police 5×7 dessinée pixel par pixel supportant tous les accents français, sans flou.
6. **Centrage rigoureux** :
   - Centre horizontal absolu : `CX = 67` (`x = (135 - w) // 2`). Ne jamais placer un élément central à l'œil.
   - Zone de scène principale : `y = 26..132` (`CY = 79`).
7. **Aération de la case texte (boîte RPG NES)** :
   - Barre HUD haute : `y = 8..18`.
   - Marge respirante obligatoire : au moins **14 pixels logiques** d'espace vide entre `y = 132` et `y = 146`.
   - Case texte : `y = 146..192`, centrée horizontalement (`x = 10..124`), padding généreux, 2 à 3 lignes courtes max.
   - Zone basse TikTok (`y = 194..239`) laissée libre.

## 4. Musique chiptune et mixage
1. Synthétiser une boucle chiptune 8-bit discrète (onde carrée + onde triangle + percussions bruit blanc) et des effets sonores rétro ludiques synchronisés aux animations (bips, power-ups, pièces, lasers doux, whoosh 8-bit).
2. Mixer la voix clairement en avant : musique environ −20 dB sous la voix, normalisation autour de −15 LUFS, crête max ≤ −2 dB, aucune saturation.
3. Encoder en MP4 prêt pour TikTok : `1080×1920`, H.264 `yuv420p`, `30 fps`, AAC stéréo 44,1 kHz 192 kb/s, `-movflags +faststart`.

## 5. Vérification qualité obligatoire avant livraison
1. Générer une planche contact de 6 captures (une par segment) et l'inspecter avec `Read` (variété des plans cinéma, effets ludiques, centrage, espace autour de la case texte, accents français, zéro débordement).
2. Faire relire le MP4 final par `videoReview` (prononciation, synchro, variété visuelle).
3. Envoyer la vidéo finale en pièce jointe **avant** le message texte contenant le script utilisé.

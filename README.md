# MedIA

Application personnelle, en français, pour produire des vidéos TikTok verticales **9:16** et les envoyer sur TikTok. Elle réunit trois agents :

- **TIK TOK VIDEOS** — explications (tech, jeux, actu). Styles : Documentaire HD (défaut), Croquis Stickman, 8-bit.
- **TIK TOK MUSIC** — boucle visuelle pour un morceau (fichier audio, paroles facultatives), sans personnage.
- **TIK TOK ENTREPRISE** — mini-pub illustrée pour une marque ou un produit.

L'application n'ouvre pas les assistants de chat. Elle embarque leurs skills et fait elle-même le script, la voix, le rendu et l'envoi.

## Démarrage local

```bash
cp .env.example .env
# Éditez .env si vous avez des clés. Sans clé, le mode démo suffit.
docker compose up --build
```

Ouvrez `http://localhost:8080` (page publique) puis le studio sur `http://localhost:8080/studio`. Sans `APP_PASSWORD`, le mot de passe local est **studio**. Changez-le avant toute mise en ligne.

Pages publiques, sans mot de passe, pour la revue TikTok :

- `https://votre-domaine/`
- `https://votre-domaine/terms`
- `https://votre-domaine/privacy`

Le bouton **Idées**, à côté du sujet, propose 6 à 8 pistes selon l'agent (explications Ego, boucles Suno, mini-pubs réalistes). Un clic remplit le sujet, que vous pouvez encore modifier avant de lancer. Les résultats restent en cache une heure ; **Actualiser** relance la recherche. Avec `LLM_API_KEY`, Grok interroge le web et X (`web_search`, `x_search`). Si cette recherche échoue et que `TAVILY_API_KEY` est définie, Tavily prend le relais. Sinon le modèle répond seul et le panneau indique « tendances non vérifiées ». Sans clé, ce sont des exemples de démo.

Le mode démo (pas de `LLM_API_KEY`) affiche une réflexion simulée, adaptée au sujet, et **rend une vraie vidéo** avec le moteur Python (Pillow, ffmpeg, espeak-ng ou edge-tts). Avec les clés, le même écran appelle Grok et ElevenLabs.

Sans Docker, avec ffmpeg et espeak-ng installés :

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export DATA_DIR=./data APP_PASSWORD=studio DEMO_STREAM_DELAY_MS=0
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

## Ce que produit une vidéo

- 1080×1920, 30 images par seconde, H.264 `yuv420p`, AAC 192 kb/s, `+faststart`
- question d'accroche dès la première seconde (vidéos et entreprise)
- changement de plan toutes les 3 à 5 secondes, univers visuel choisi selon le sujet
- sous-titres centrés au-dessus de `y = 1560`
- mixage visé à **−15 LUFS**, crête **≤ −2 dB**
- musique environ −18 dB sous la voix, bruitages plus bas
- style 8-bit : grille 135×240, 5 couleurs, agrandissement ×8 sans flou
- musique : une seule scène qui évolue, boucle audio fondue, pas de coupe
- sigles : « GTA 6 » se dit « GTA six » (Ego). En 8-bit, le skill espace les sigles (« I A »)

La voix, s'il y a une clé : **une seule** génération ElevenLabs réussie, voix de bibliothèque Adrian Laurent `dA8FBAV3PyQ1kS8tHqyE`, modèle `eleven_multilingual_v2`. Si cette voix n'est pas encore sur le compte, MedIA l'ajoute via l'API. Plusieurs clés se mettent dans `ELEVENLABS_API_KEYS` (séparées par des virgules) ; `ELEVENLABS_API_KEY` reste acceptée et est essayée en premier. En cas de quota épuisé, de clé refusée ou de réponse 429, le compte suivant est utilisé. Une génération déjà réussie n'est pas relancée. L'onglet Réglages montre l'index du compte et les caractères restants, jamais la clé. Sinon edge-tts (`fr-FR-HenriNeural`), puis espeak-ng hors ligne.

## Variables d'environnement

| Variable | Rôle |
| --- | --- |
| `APP_PASSWORD` | Mot de passe de l'interface. Obligatoire sur Railway. |
| `APP_BASE_URL` | URL publique, sans slash final. Sert à l'URI TikTok. |
| `DATA_DIR` | Vidéos, skills modifiés, jeton TikTok. Dans Docker : `/data`. |
| `LLM_API_KEY` | Clé xAI. Vide = mode démo. |
| `LLM_BASE_URL` | Défaut `https://api.x.ai/v1`. |
| `LLM_MODEL` | Défaut `grok-4.7`. |
| `TAVILY_API_KEY` | Recherche web facultative. Sans clé : Wikipédia pour les faits, et pas de repli Tavily pour les idées. |
| `WEB_SEARCH` | `auto` (défaut) ou `off`. |
| `ELEVENLABS_API_KEY` | Une clé voix. Essayée en premier si elle est définie. |
| `ELEVENLABS_API_KEYS` | Clés supplémentaires, séparées par des virgules. |
| `ELEVENLABS_VOICE_ID` | Défaut `dA8FBAV3PyQ1kS8tHqyE`. |
| `ELEVENLABS_MODEL` | Défaut `eleven_multilingual_v2`. |
| `TIKTOK_CLIENT_KEY` | Clé client de l'application TikTok. |
| `TIKTOK_CLIENT_SECRET` | Secret client. |
| `TIKTOK_APP_AUDITED` | `false` tant que l'app n'est pas auditée. La publication directe reste en `SELF_ONLY`. |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Client OAuth Web Google pour YouTube Shorts (redirection `/api/youtube/callback`). |
| `YOUTUBE_APP_AUDITED` | `false` tant que le projet Google n'a pas passé l'audit de l'API YouTube (vidéos verrouillées en privé). |
| `META_APP_ID` / `META_APP_SECRET` | Application Meta pour Instagram Reels et Facebook Reels (redirection `/api/meta/callback`). |
| `META_CONFIG_ID` | Facultatif : configuration Facebook Login for Business. Voir `docs/PUBLICATION_RESEAUX.md`. |
| `WHISPER_MODEL` | `tiny` par défaut. |
| `WHISPER_ENABLED` | `auto` n'aligne avec Whisper que si le modèle est déjà téléchargé. `on` le télécharge au premier usage. |
| `RENDER_PRESET` | `veryfast` (défaut) ou `medium`. |
| `DEMO_STREAM_DELAY_MS` | Rythme de la réflexion simulée. |

Les clés ne sont jamais écrites dans le code ni dans le dépôt. Copiez `.env.example`.

## Déploiement Railway

1. Branchez le dépôt GitHub, branche `main`. `railway.toml` indique le Dockerfile à la racine. Railway ne crée pas le volume depuis ce fichier : dans le tableau de bord, attachez un volume monté sur `/data`.
2. Le conteneur écoute `$PORT` (Railway le fournit). Le contrôle de santé est `GET /health`, qui répond 200.
3. `DATA_DIR` vaut `/data` dans l'image. Sans le volume, les vidéos et le jeton TikTok disparaissent à chaque déploiement.
4. `APP_PASSWORD` est obligatoire : sans elle, l'API répond 503. `APP_BASE_URL` doit être l'URL HTTPS Railway, sans slash final.

Valeurs à poser sur Railway. Les secrets n'ont pas de valeur par défaut.

| Variable | Valeur |
| --- | --- |
| `APP_PASSWORD` | à choisir (obligatoire) |
| `APP_BASE_URL` | URL HTTPS du service, sans slash final |
| `DATA_DIR` | `/data` (déjà dans l'image) |
| `PORT` | fourni par Railway, ne pas le fixer |
| `LLM_API_KEY` | clé xAI |
| `LLM_BASE_URL` | `https://api.x.ai/v1` |
| `LLM_MODEL` | `grok-4.7` |
| `TAVILY_API_KEY` | vide |
| `WEB_SEARCH` | `auto` |
| `ELEVENLABS_API_KEY` | vide, ou une clé |
| `ELEVENLABS_API_KEYS` | vide, ou plusieurs clés séparées par des virgules |
| `ELEVENLABS_VOICE_ID` | `dA8FBAV3PyQ1kS8tHqyE` |
| `ELEVENLABS_MODEL` | `eleven_multilingual_v2` |
| `TIKTOK_CLIENT_KEY` | clé client TikTok |
| `TIKTOK_CLIENT_SECRET` | secret client TikTok |
| `TIKTOK_APP_AUDITED` | `false` |
| `WHISPER_MODEL` | `tiny` |
| `WHISPER_ENABLED` | `auto` |
| `RENDER_PRESET` | `veryfast` |
| `DEMO_STREAM_DELAY_MS` | `16` |

Railway n'a pas besoin d'une commande de démarrage autre que celle du Dockerfile.

## Application développeur TikTok

1. Sur [developers.tiktok.com](https://developers.tiktok.com/), créez une application.
2. Ajoutez le produit **Login Kit** et **Content Posting API**.
3. Scopes : `user.info.basic`, `video.publish`, `video.upload`.
4. URI de redirection, exactement :
   `https://votre-domaine/api/tiktok/callback`
   En local : `http://localhost:8080/api/tiktok/callback` si TikTok accepte cette URI pour votre app.
5. URL du site, conditions et confidentialité (pages publiques, sans mot de passe) :
   `https://votre-domaine/`, `https://votre-domaine/terms`, `https://votre-domaine/privacy`.
6. Copiez la clé et le secret dans `TIKTOK_CLIENT_KEY` et `TIKTOK_CLIENT_SECRET`.
7. Dans le studio : onglet TikTok → Connecter. Le flux PKCE échange le code contre un jeton, puis interroge `creator_info`.
8. **Publication directe** (`video.publish`) : choix du niveau de confidentialité, envoi du MP4 en morceaux, suivi du statut.
9. **Brouillon** (`video.upload`, endpoint inbox) : la vidéo arrive dans la boîte de réception de l'application TikTok. Vous la terminez sur le téléphone.

### Application pas encore auditée

Tant que TikTok n'a pas audité l'app, la publication directe n'accepte que `SELF_ONLY` (visible par vous). Le studio le dit dans l'onglet TikTok, force ce niveau, et propose le brouillon. Quand l'audit est passé, mettez `TIKTOK_APP_AUDITED=true` : les niveaux renvoyés par `creator_info` deviennent sélectionnables.

## Skills

Page **Skills** : chaque agent a ses textes (importés depuis `skills/`). Vous pouvez les lire, les modifier, les dupliquer et en ajouter. La génération recharge le texte enregistré. Les garde-fous de format (résolution, LUFS, zone des sous-titres, durée des plans) restent dans le moteur.

## Limites connues

- Le rendu est du motion design (Pillow), pas de la vidéo filmée. Les personnages d'entreprise sont des aplats, pour éviter un visage « IA ».
- Sans clé ElevenLabs, la voix de démo est robotique (espeak) ou celle d'edge-tts si le réseau Microsoft répond.
- Une vidéo de 40 secondes se calcule image par image : comptez un peu de temps sur un petit conteneur.
- TikTok peut refuser une URI, un scope ou un niveau de confidentialité. Le message renvoyé par l'API est affiché en français quand le code est connu.


## Lien de l'entreprise (agent Entreprise)
Le champ « Lien de l'entreprise » lit le site (adresses publiques seulement, 10 s, 1,5 Mo, redirections revérifiées) et en tire nom, activité, services, prix affichés, contact, lieu, ton, logo, images et couleurs. Si le site est vide ou illisible, Grok (web_search) complète quand LLM_API_KEY est définie. La fiche apparaît dans le panneau de réflexion, nourrit le script, la palette, la carte finale (logo + adresse), la légende et les hashtags.

## Publication TikTok
Le panneau « Publier » propose une légende modifiable et des hashtags (chips, ajout libre, suggestions). Le titre envoyé à TikTok est la légende suivie des hashtags, limité à 2200 caractères. Les modifications sont enregistrées par vidéo.

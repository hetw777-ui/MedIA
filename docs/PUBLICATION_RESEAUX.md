# Publier sur YouTube Shorts, Instagram Reels et Facebook Reels

Adresse publique de MedIA : https://media-production-2eedc128.up.railway.app (doit être égale à APP_BASE_URL).

URI de redirection à recopier à l'identique :

- YouTube (Google) : https://media-production-2eedc128.up.railway.app/api/youtube/callback
- Meta (Facebook + Instagram) : https://media-production-2eedc128.up.railway.app/api/meta/callback

Variables Railway :

| Variable | Rôle |
| --- | --- |
| GOOGLE_CLIENT_ID | ID client OAuth « Application Web » Google |
| GOOGLE_CLIENT_SECRET | Code secret de ce client |
| YOUTUBE_APP_AUDITED | false par défaut ; true après l'audit de conformité de l'API YouTube |
| META_APP_ID | ID de l'application Meta |
| META_APP_SECRET | Clé secrète de l'application Meta |
| META_CONFIG_ID | Facultatif : ID de configuration « Facebook Login for Business » (remplace la liste de permissions) |
| META_GRAPH_VERSION | Facultatif, v27.0 par défaut |
| SOCIAL_TOKEN_SECRET | Facultatif : clé de chiffrement des jetons (sinon dérivée du secret de session) |

Sans GOOGLE_* ou META_*, le bouton affiche « Configuration requise » au lieu de lancer la connexion.

## A. Google Cloud / YouTube

1. https://console.cloud.google.com/ > sélecteur de projet > **Nouveau projet** (ex. « MedIA »). Créer.
2. **API et services > Bibliothèque** > « YouTube Data API v3 » > **Activer**.
3. **Google Auth Platform** (ex-« Écran de consentement OAuth ») > **Commencer** :
   - Nom de l'application « MedIA », e-mail d'assistance : m.david.resende@gmail.com.
   - Audience : **Externe**.
   - Coordonnées du développeur : votre e-mail. Accepter les règles, Créer.
4. **Branding** : page d'accueil https://media-production-2eedc128.up.railway.app/, règles de confidentialité …/privacy, conditions …/terms, domaine autorisé « up.railway.app » (ou votre domaine).
5. **Accès aux données** > Ajouter des champs d'application : https://www.googleapis.com/auth/youtube.upload et https://www.googleapis.com/auth/youtube.readonly. Enregistrer.
6. **Audience** : laisser l'état « Test » et, dans **Utilisateurs test**, ajouter le compte Google propriétaire de la chaîne YouTube (100 testeurs max).
7. **Clients** > **Créer un client** > type **Application Web**, nom « MedIA Railway » :
   - Origines JavaScript autorisées : https://media-production-2eedc128.up.railway.app
   - URI de redirection autorisés : https://media-production-2eedc128.up.railway.app/api/youtube/callback
   - Créer, puis copier l'ID client et le code secret dans GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET sur Railway.
8. Le compte Google doit avoir une chaîne YouTube (youtube.com > Créer une chaîne). Dans MedIA : Publier > Connecter YouTube > choisir le compte > écran « Application non validée » > Continuer > cocher les deux autorisations.

À savoir :
- En mode « Test », Google annule l'autorisation au bout de 7 jours : il faut reconnecter YouTube chaque semaine, jusqu'à la publication de l'application (« Publier l'application », puis validation Google des champs d'application sensibles).
- Tant que le projet n'a pas passé l'**audit de conformité de l'API YouTube** (formulaire « YouTube API Services – Audit and Quota Extension »), toutes les vidéos envoyées par l'API sont verrouillées en **privé**. Après l'audit, mettre YOUTUBE_APP_AUDITED=true.
- Quota : chaque envoi compte dans le compartiment « Video Uploads » (100 envois par jour par projet).

## B. Meta (Facebook + Instagram)

Prérequis côté comptes : une **Page Facebook** dont vous êtes administrateur, et un compte **Instagram professionnel** (Business ou Créateur) relié à cette Page (Instagram > Paramètres > Type de compte et outils > Passer à un compte professionnel ; puis Page Facebook > Paramètres > Comptes liés > Instagram). Un compte Instagram personnel ne peut pas publier par l'API.

1. https://developers.facebook.com/apps > **Créer une app**. Nom « MedIA », e-mail de contact.
2. Cas d'utilisation : choisir **Autre**, puis type d'app **Entreprise** (Business). Associer un portefeuille business si proposé (sinon plus tard, requis pour l'examen).
3. Tableau de bord > **Ajouter des produits** :
   - **Facebook Login for Business** (ou « Facebook Login » si proposé) > Paramètres > **URI de redirection OAuth valides** : https://media-production-2eedc128.up.railway.app/api/meta/callback. Laisser « Connexion OAuth client » et « Connexion OAuth Web » activés, « Mode strict pour les URI » activé.
   - **Instagram** > « API setup with Facebook login » (API Instagram avec connexion Facebook).
4. **Paramètres de l'app > Général** : domaine de l'app « media-production-2eedc128.up.railway.app », URL de la politique de confidentialité …/privacy, conditions …/terms, icône 1024×1024, catégorie. Copier l'**ID de l'app** et la **Clé secrète** dans META_APP_ID / META_APP_SECRET.
5. Permissions demandées par MedIA : pages_show_list, pages_read_engagement, pages_manage_posts, instagram_basic, instagram_content_publish, business_management.
   - Si la fenêtre Facebook répond « Invalid Scopes » (fréquent pour les apps Entreprise) : Facebook Login for Business > **Configurations** > Créer > type de jeton « Jeton d'accès utilisateur » > cocher ces 6 permissions et les actifs Pages + comptes Instagram > copier l'ID de configuration dans **META_CONFIG_ID**.
6. **Rôles de l'app > Rôles** : votre compte Facebook est administrateur. Ajouter d'autres testeurs si besoin (ils acceptent l'invitation sur developers.facebook.com).
7. Laisser l'app en mode **Développement** pour les tests : seuls les comptes ayant un rôle sur l'app peuvent se connecter et publier, sur leurs propres Pages / comptes Instagram.
8. Dans MedIA : Publier > Connecter Facebook / Instagram > cocher la Page **et** le compte Instagram > choisir la Page dans la liste.
9. Mise en production (publier pour d'autres comptes) : **Examen de l'app** > demander l'accès **avancé** pour pages_show_list, pages_read_engagement, pages_manage_posts, instagram_basic, instagram_content_publish, business_management, avec une vidéo de démonstration (connexion, choix de Page, publication) et une description de chaque usage. Prérequis : **vérification de l'entreprise** et **vérification d'accès** (Access Verification) pour les fournisseurs techniques. Puis passer l'app en mode **Direct**.

À savoir :
- Le jeton utilisateur Meta dure 60 jours : reconnecter avant l'échéance (la date est affichée dans MedIA). Les jetons de Page qui en découlent n'expirent pas tant que l'autorisation est valide.
- Instagram télécharge la vidéo depuis un lien MedIA signé et temporaire (2 h) : APP_BASE_URL doit être l'adresse https publique.
- Limite Instagram : 100 publications par l'API sur 24 heures glissantes. Reels : 3 s à 15 min, MP4 H.264/AAC.

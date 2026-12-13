"""YouTube Shorts : OAuth 2.0 Google (web) + envoi reprenable (videos.insert, YouTube Data API v3).

Un projet Google non audité ne peut publier qu'en privé : YouTube verrouille la vidéo en « privée »
tant que le projet n'a pas passé l'audit de conformité de l'API.
"""

from __future__ import annotations

import os
import time
from urllib.parse import urlencode

import httpx

from app.config import env

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
CHANNELS_URL = "https://www.googleapis.com/youtube/v3/channels"
UPLOAD_URL = "https://www.googleapis.com/upload/youtube/v3/videos"
SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
CALLBACK_PATH = "/api/youtube/callback"

UNVERIFIED_MESSAGE = (
    "Projet Google non audité : YouTube verrouille en « privée » toutes les vidéos envoyées par l'API "
    "tant que le projet n'a pas passé l'audit de conformité de l'API YouTube. Vous pourrez la rendre publique "
    "à la main dans YouTube Studio (la vidéo reste parfois bloquée en privé jusqu'à l'audit)."
)


def credentials() -> tuple[str, str]:
    return env("GOOGLE_CLIENT_ID"), env("GOOGLE_CLIENT_SECRET")


def configured() -> bool:
    cid, secret = credentials()
    return bool(cid and secret)


def audited() -> bool:
    return env("YOUTUBE_APP_AUDITED", "false").lower() in {"1", "true", "yes", "on"}


def authorize_url(redirect_uri: str, state: str) -> str:
    cid, _ = credentials()
    return AUTH_URL + "?" + urlencode({
        "client_id": cid,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
        "state": state,
    })


def explain_google_error(payload: dict | None, status: int = 0) -> str:
    payload = payload or {}
    err = payload.get("error")
    if isinstance(err, str):
        desc = str(payload.get("error_description") or "")
        if err == "invalid_grant":
            return ("Google a refusé le jeton (invalid_grant) : l'autorisation a été retirée, a expiré "
                    "(en mode « Test », Google l'annule après 7 jours) ou l'adresse de retour ne correspond pas. Reconnectez YouTube.")
        if err == "invalid_client":
            return "Google refuse GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET (invalid_client). Vérifiez les variables sur Railway."
        if err == "redirect_uri_mismatch":
            return "L'adresse de retour n'est pas enregistrée dans le client OAuth Google (redirect_uri_mismatch)."
        return f"Google a refusé la demande ({err}). {desc}".strip()
    if not isinstance(err, dict):
        return f"YouTube a répondu HTTP {status}." if status >= 300 else ""
    message = str(err.get("message") or "")
    reasons = [str(e.get("reason") or "") for e in (err.get("errors") or []) if isinstance(e, dict)]
    reason = reasons[0] if reasons else str(err.get("status") or "")
    mapping = {
        "quotaExceeded": "Le quota quotidien de l'API YouTube du projet Google est épuisé. Réessayez demain.",
        "uploadLimitExceeded": "Cette chaîne a atteint sa limite d'envois YouTube pour le moment.",
        "youtubeSignupRequired": "Ce compte Google n'a pas de chaîne YouTube. Créez la chaîne sur youtube.com, puis reconnectez.",
        "forbidden": "YouTube refuse l'envoi pour ce compte (forbidden).",
        "insufficientPermissions": "Le compte n'a pas accordé l'autorisation youtube.upload. Reconnectez YouTube en cochant toutes les permissions.",
        "invalidTitle": "Titre refusé par YouTube (vide, trop long ou caractères < >).",
        "invalidDescription": "Description refusée par YouTube (trop longue ou caractères < >).",
        "invalidTags": "Mots-clés refusés par YouTube (plus de 500 caractères au total).",
        "invalidCategoryId": "Catégorie YouTube refusée.",
        "authError": "La connexion YouTube a expiré. Reconnectez YouTube.",
        "unauthorized": "La connexion YouTube a expiré. Reconnectez YouTube.",
        "rateLimitExceeded": "YouTube limite les appels. Patientez une minute.",
        "accessNotConfigured": "L'API YouTube Data v3 n'est pas activée dans le projet Google Cloud.",
        "SERVICE_DISABLED": "L'API YouTube Data v3 n'est pas activée dans le projet Google Cloud.",
    }
    text = mapping.get(reason) or ("YouTube a refusé la demande" + (f" ({reason})." if reason else "."))
    if message:
        text += f" (YouTube : {message[:300]})"
    return text


class YouTubeClient:
    def __init__(self, client_id: str, client_secret: str, transport: httpx.AsyncBaseTransport | None = None):
        self.client_id = client_id
        self.client_secret = client_secret
        self.transport = transport

    def _http(self, timeout: float = 60) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, transport=self.transport)

    async def exchange_code(self, code: str, redirect_uri: str) -> dict:
        async with self._http() as client:
            r = await client.post(TOKEN_URL, data={
                "code": code, "client_id": self.client_id, "client_secret": self.client_secret,
                "redirect_uri": redirect_uri, "grant_type": "authorization_code",
            })
        return _json(r)

    async def refresh(self, refresh_token: str) -> dict:
        async with self._http() as client:
            r = await client.post(TOKEN_URL, data={
                "client_id": self.client_id, "client_secret": self.client_secret,
                "refresh_token": refresh_token, "grant_type": "refresh_token",
            })
        return _json(r)

    async def revoke(self, token: str) -> None:
        async with self._http(30) as client:
            await client.post(REVOKE_URL, data={"token": token})

    async def channel(self, access_token: str) -> dict:
        async with self._http() as client:
            r = await client.get(CHANNELS_URL, params={"part": "snippet", "mine": "true"},
                                 headers={"Authorization": f"Bearer {access_token}"})
        return _json(r)

    async def upload(self, access_token: str, path: str, metadata: dict, notify_subscribers: bool = True) -> dict:
        """Session reprenable puis envoi du fichier en une requête. Retourne la ressource vidéo ou {'error': ...}."""
        size = os.path.getsize(path)
        params = {"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "true" if notify_subscribers else "false"}
        async with self._http(120) as client:
            init = await client.post(UPLOAD_URL, params=params, json=metadata, headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Length": str(size),
                "X-Upload-Content-Type": "video/mp4",
            })
            if init.status_code >= 300 or not init.headers.get("location"):
                data = _json(init)
                data.setdefault("_http_status", init.status_code)
                if "error" not in data:
                    data["error"] = {"message": init.text[:300], "errors": []}
                return data
            session_url = init.headers["location"]
        async with self._http(900) as client:
            with open(path, "rb") as handle:
                r = await client.put(session_url, content=handle.read(), headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "video/mp4",
                    "Content-Length": str(size),
                })
        data = _json(r)
        data["_http_status"] = r.status_code
        if r.status_code >= 300 and "error" not in data:
            data["error"] = {"message": r.text[:300], "errors": []}
        return data


def _json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except Exception:
        data = {"error": {"message": response.text[:300], "errors": []}} if response.status_code >= 300 else {}
    if not isinstance(data, dict):
        data = {"data": data}
    return data


def token_record(token: dict, previous: dict | None = None) -> dict:
    previous = previous or {}
    return {
        "access_token": token.get("access_token") or "",
        "refresh_token": token.get("refresh_token") or previous.get("refresh_token") or "",
        "expires_at": time.time() + max(60, int(token.get("expires_in") or 3600)) - 120,
        "scope": token.get("scope") or previous.get("scope") or "",
        "channel_id": previous.get("channel_id") or "",
        "channel_title": previous.get("channel_title") or "",
        "connected_at": previous.get("connected_at") or time.time(),
    }

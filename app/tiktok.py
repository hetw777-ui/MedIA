"""Client TikTok Login Kit + Content Posting API.

Publication directe : scope video.publish, init puis envoi du fichier.
Brouillon dans l'application : scope video.upload, endpoint inbox.
Une application non auditée ne peut poster qu'en SELF_ONLY.
"""

from __future__ import annotations

import base64
import hashlib
import math
import secrets
from urllib.parse import urlencode

import httpx

AUTH_URL = "https://www.tiktok.com/v2/auth/authorize/"
TOKEN_URL = "https://open.tiktokapis.com/v2/oauth/token/"
REVOKE_URL = "https://open.tiktokapis.com/v2/oauth/revoke/"
CREATOR_URL = "https://open.tiktokapis.com/v2/post/publish/creator_info/query/"
DIRECT_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/video/init/"
INBOX_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"
STATUS_URL = "https://open.tiktokapis.com/v2/post/publish/status/fetch/"
SCOPES = "user.info.basic,video.publish,video.upload"

PRIVACY_LABELS = {
    "PUBLIC_TO_EVERYONE": "Public",
    "MUTUAL_FOLLOW_FRIENDS": "Amis mutuels",
    "FOLLOWER_OF_CREATOR": "Abonnés",
    "SELF_ONLY": "Privé (vous seul)",
}

UNAUDITED_MESSAGE = (
    "Cette application TikTok n'est pas encore auditée. "
    "La publication directe est limitée au mode privé : la vidéo n'est visible que par vous (SELF_ONLY). "
    "Vous pouvez aussi l'envoyer en brouillon dans l'application TikTok, puis la publier depuis votre téléphone."
)


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return verifier, challenge


def authorize_url(client_key: str, redirect_uri: str, state: str, code_challenge: str) -> str:
    query = urlencode({
        "client_key": client_key,
        "scope": SCOPES,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    })
    return f"{AUTH_URL}?{query}"


def token_error_message(token: dict, client_key: str = "") -> str:
    """Message lisible pour un échec de /v2/oauth/token/ (jamais le secret)."""
    code = str((token or {}).get("error") or "")
    detail = str((token or {}).get("error_description") or (token or {}).get("message") or "")[:200]
    if code == "invalid_client":
        return (
            "TikTok refuse le couple clé / secret (invalid_client). "
            f"TIKTOK_CLIENT_SECRET doit être le Client secret de l'application Sandbox (clé {client_key or 'sandbox'}), "
            "pas celui de la production. Corrigez la variable sur Railway puis réessayez."
        )
    if code == "invalid_grant":
        return "Le code d'autorisation TikTok est expiré ou déjà utilisé, ou l'adresse de retour ne correspond pas. Relancez la connexion."
    if code:
        return f"TikTok a refusé l'échange du jeton ({code}). {detail}".strip()
    return "TikTok n'a pas renvoyé de jeton. " + detail


def resolve_privacy(requested: str | None, creator_options: list[str] | None, audited: bool) -> tuple[str, str | None]:
    """Choisit un niveau accepté par TikTok. Retourne (niveau, avertissement)."""
    options = list(creator_options or [])
    if not audited:
        warning = None if (requested in (None, "", "SELF_ONLY")) else (
            "Le niveau demandé a été ramené au mode privé, parce que l'application n'est pas auditée."
        )
        if warning is None:
            warning = UNAUDITED_MESSAGE
        return "SELF_ONLY", warning
    choice = requested or "SELF_ONLY"
    if options and choice not in options:
        fallback = "SELF_ONLY" if "SELF_ONLY" in options else options[0]
        return fallback, "Ce niveau n'est pas disponible sur ce compte. Un niveau autorisé a été choisi."
    return choice, None


def chunk_plan(video_size: int) -> tuple[int, int]:
    """Un seul morceau sous 64 Mo, sinon des morceaux de 10 Mo (sauf le dernier)."""
    if video_size <= 0:
        raise ValueError("fichier vidéo vide")
    limit = 64 * 1024 * 1024
    if video_size <= limit:
        return video_size, 1
    chunk = 10 * 1024 * 1024
    count = int(math.ceil(video_size / chunk))
    return chunk, count


def direct_init_body(video_size: int, caption: str, privacy: str, comment: bool, duet: bool, stitch: bool) -> dict:
    chunk, count = chunk_plan(video_size)
    return {
        "post_info": {
            "title": (caption or "")[:2200],
            "privacy_level": privacy,
            "disable_comment": not comment,
            "disable_duet": not duet,
            "disable_stitch": not stitch,
            "video_cover_timestamp_ms": 1000,
        },
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": video_size,
            "chunk_size": chunk,
            "total_chunk_count": count,
        },
    }


def inbox_init_body(video_size: int) -> dict:
    chunk, count = chunk_plan(video_size)
    return {
        "source_info": {
            "source": "FILE_UPLOAD",
            "video_size": video_size,
            "chunk_size": chunk,
            "total_chunk_count": count,
        }
    }


def explain_tiktok_error(payload: dict) -> str:
    error = (payload or {}).get("error") or {}
    code = error.get("code") or ""
    message = error.get("message") or ""
    if code in {"ok", ""} and not message:
        return ""
    mapping = {
        "unaudited_client_can_only_post_to_private_accounts": UNAUDITED_MESSAGE,
        "privacy_level_option_mismatch": "Ce niveau de confidentialité n'est pas autorisé pour ce compte.",
        "spam_risk_too_many_posts": "TikTok limite le nombre de publications pour le moment. Réessayez plus tard.",
        "access_token_invalid": "La connexion TikTok a expiré. Reconnectez le compte.",
        "scope_not_authorized": "Le compte n'a pas accordé les permissions video.publish et video.upload.",
        "rate_limit_exceeded": "TikTok limite les appels. Patientez une minute.",
    }
    if code in mapping:
        return mapping[code]
    if code and code != "ok":
        return f"TikTok a répondu « {code} ». {message}".strip()
    return message


class TikTokClient:
    def __init__(self, client_key: str, client_secret: str):
        self.client_key = client_key
        self.client_secret = client_secret

    async def exchange_code(self, code: str, redirect_uri: str, code_verifier: str) -> dict:
        async with httpx.AsyncClient(timeout=40) as client:
            response = await client.post(TOKEN_URL, data={
                "client_key": self.client_key,
                "client_secret": self.client_secret,
                "code": code,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
                "code_verifier": code_verifier,
            })
        return response.json()

    async def refresh(self, refresh_token: str) -> dict:
        async with httpx.AsyncClient(timeout=40) as client:
            response = await client.post(TOKEN_URL, data={
                "client_key": self.client_key,
                "client_secret": self.client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            })
        return response.json()

    async def revoke(self, token: str) -> None:
        async with httpx.AsyncClient(timeout=30) as client:
            await client.post(REVOKE_URL, data={
                "client_key": self.client_key,
                "client_secret": self.client_secret,
                "token": token,
            })

    async def _bearer(self, token: str, method: str, url: str, json_body: dict | None = None) -> dict:
        async with httpx.AsyncClient(timeout=60) as client:
            response = await client.request(
                method, url,
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=UTF-8"},
                json=json_body if json_body is not None else {},
            )
        try:
            return response.json()
        except Exception:
            return {"error": {"code": "bad_response", "message": response.text[:300]}}

    async def creator_info(self, token: str) -> dict:
        return await self._bearer(token, "POST", CREATOR_URL, {})

    async def init_direct(self, token: str, body: dict) -> dict:
        return await self._bearer(token, "POST", DIRECT_INIT_URL, body)

    async def init_inbox(self, token: str, body: dict) -> dict:
        return await self._bearer(token, "POST", INBOX_INIT_URL, body)

    async def status(self, token: str, publish_id: str) -> dict:
        return await self._bearer(token, "POST", STATUS_URL, {"publish_id": publish_id})

    async def upload_file(self, upload_url: str, path: str, video_size: int) -> None:
        chunk, count = chunk_plan(video_size)
        with open(path, "rb") as handle:
            for index in range(count):
                start = index * chunk
                handle.seek(start)
                data = handle.read(chunk if index < count - 1 else video_size - start)
                end = start + len(data) - 1
                headers = {
                    "Content-Type": "video/mp4",
                    "Content-Length": str(len(data)),
                    "Content-Range": f"bytes {start}-{end}/{video_size}",
                }
                async with httpx.AsyncClient(timeout=180) as client:
                    response = await client.put(upload_url, content=data, headers=headers)
                if response.status_code not in (200, 201, 206):
                    raise RuntimeError(
                        f"Envoi TikTok refusé ({response.status_code}). {response.text[:240]}"
                    )

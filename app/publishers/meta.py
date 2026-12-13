"""Meta : connexion Facebook (OAuth), jeton longue durée, Pages et compte Instagram professionnel lié.

Instagram Reels et Facebook Reels passent par graph.facebook.com avec le jeton de la Page choisie.
"""

from __future__ import annotations

import time
from urllib.parse import urlencode

import httpx

from app.config import env

CALLBACK_PATH = "/api/meta/callback"
SCOPES = [
    "pages_show_list",
    "pages_read_engagement",
    "pages_manage_posts",
    "instagram_basic",
    "instagram_content_publish",
    "business_management",
]
NEEDS_IG_MESSAGE = (
    "Instagram exige un compte professionnel (Business ou Créateur) relié à une Page Facebook. "
    "Dans l'appli Instagram : Paramètres > Type de compte > Passer à un compte professionnel, puis reliez-le à votre Page "
    "(Page Facebook > Paramètres > Comptes liés > Instagram), et reconnectez Meta."
)


def version() -> str:
    return env("META_GRAPH_VERSION", "v27.0") or "v27.0"


def graph() -> str:
    return f"https://graph.facebook.com/{version()}"


def credentials() -> tuple[str, str]:
    return env("META_APP_ID"), env("META_APP_SECRET")


def configured() -> bool:
    app_id, secret = credentials()
    return bool(app_id and secret)


def authorize_url(redirect_uri: str, state: str) -> str:
    app_id, _ = credentials()
    params = {"client_id": app_id, "redirect_uri": redirect_uri, "state": state, "response_type": "code"}
    config_id = env("META_CONFIG_ID")
    if config_id:
        # Facebook Login for Business : la configuration remplace « scope ».
        params["config_id"] = config_id
    else:
        params["scope"] = ",".join(SCOPES)
    return f"https://www.facebook.com/{version()}/dialog/oauth?" + urlencode(params)


def explain_meta_error(payload: dict | None, status: int = 0) -> str:
    payload = payload or {}
    err = payload.get("error")
    if not isinstance(err, dict):
        if isinstance(err, str):
            return f"Meta a refusé la demande ({err})."
        return f"Meta a répondu HTTP {status}." if status >= 300 else ""
    code = err.get("code")
    sub = err.get("error_subcode")
    message = str(err.get("error_user_msg") or err.get("message") or "")
    trace = str(err.get("fbtrace_id") or "")
    try:
        code = int(code)
    except (TypeError, ValueError):
        code = 0
    if code == 190:
        text = "La connexion Meta a expiré ou a été retirée. Reconnectez Facebook / Instagram."
    elif code in (10, 200, 3) or (200 <= code < 300):
        text = ("Permission manquante côté Meta. Reconnectez en acceptant toutes les autorisations, et vérifiez que vous êtes "
                "administrateur de la Page (et testeur / admin de l'application tant qu'elle n'a pas passé l'examen de Meta).")
    elif code in (4, 17, 32, 613) or code == 80001:
        text = "Meta limite les appels pour le moment. Réessayez dans quelques minutes."
    elif code == 368:
        text = "Meta a bloqué l'action, jugée abusive ou non autorisée pour ce compte."
    elif code == 9004 or sub == 2207052:
        text = "Instagram n'a pas pu télécharger la vidéo depuis MedIA (adresse non publique ou expirée)."
    elif code == 9007 or sub == 2207027:
        text = "La vidéo Instagram n'est pas encore prête à être publiée. Réessayez dans un instant."
    elif sub == 2207026:
        text = "Format vidéo refusé par Instagram (MP4 H.264/AAC, 3 s à 15 min, 23–60 i/s, 1080×1920 conseillé)."
    elif sub == 2207042 or code == 9:
        text = "Limite de publications Instagram atteinte (100 publications par l'API sur 24 heures)."
    elif code == 100:
        text = "Meta a refusé un paramètre de la demande."
    elif code == 1 or code == 2:
        text = "Erreur temporaire chez Meta, réessayez."
    else:
        text = "Meta a refusé la demande."
    detail = []
    if code:
        detail.append(f"code {code}" + (f"/{sub}" if sub else ""))
    if message:
        detail.append(message[:300])
    if trace:
        detail.append("fbtrace_id " + trace)
    if detail:
        text += " (Meta : " + " — ".join(detail) + ")"
    return text


def _json(response: httpx.Response) -> dict:
    try:
        data = response.json()
    except Exception:
        data = {"error": {"message": response.text[:300]}} if response.status_code >= 300 else {}
    if not isinstance(data, dict):
        data = {"data": data}
    data["_http_status"] = response.status_code
    return data


class MetaClient:
    def __init__(self, app_id: str, app_secret: str, transport: httpx.AsyncBaseTransport | None = None):
        self.app_id = app_id
        self.app_secret = app_secret
        self.transport = transport

    def _http(self, timeout: float = 60) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, transport=self.transport)

    async def get(self, path: str, params: dict) -> dict:
        async with self._http() as client:
            r = await client.get(path if path.startswith("http") else f"{graph()}/{path.lstrip('/')}", params=params)
        return _json(r)

    async def post(self, path: str, data: dict) -> dict:
        async with self._http(120) as client:
            r = await client.post(path if path.startswith("http") else f"{graph()}/{path.lstrip('/')}", data=data)
        return _json(r)

    async def exchange_code(self, code: str, redirect_uri: str) -> dict:
        return await self.get("oauth/access_token", {
            "client_id": self.app_id, "client_secret": self.app_secret,
            "redirect_uri": redirect_uri, "code": code,
        })

    async def long_lived(self, short_token: str) -> dict:
        return await self.get("oauth/access_token", {
            "grant_type": "fb_exchange_token", "client_id": self.app_id,
            "client_secret": self.app_secret, "fb_exchange_token": short_token,
        })

    async def me(self, token: str) -> dict:
        return await self.get("me", {"fields": "id,name", "access_token": token})

    async def pages(self, token: str) -> dict:
        """Pages gérées + compte Instagram professionnel lié. Suit la pagination (100 pages max)."""
        items: list[dict] = []
        params = {
            "fields": "id,name,access_token,tasks,instagram_business_account{id,username,profile_picture_url}",
            "limit": "50", "access_token": token,
        }
        data = await self.get("me/accounts", params)
        if data.get("error"):
            return data
        items += data.get("data") or []
        next_url = ((data.get("paging") or {}).get("next")) or ""
        while next_url and len(items) < 100:
            data = await self.get(next_url, {})
            if data.get("error"):
                break
            items += data.get("data") or []
            next_url = ((data.get("paging") or {}).get("next")) or ""
        return {"data": items}

    async def revoke(self, user_id: str, token: str) -> None:
        async with self._http(30) as client:
            await client.delete(f"{graph()}/{user_id}/permissions", params={"access_token": token})


def account_record(user_token: str, expires_in: int | None, user: dict, pages: list[dict], previous: dict | None = None) -> dict:
    previous = previous or {}
    clean_pages = []
    for page in pages:
        ig = page.get("instagram_business_account") or {}
        clean_pages.append({
            "id": str(page.get("id") or ""),
            "name": page.get("name") or "",
            "access_token": page.get("access_token") or "",
            "tasks": page.get("tasks") or [],
            "ig_id": str(ig.get("id") or ""),
            "ig_username": ig.get("username") or "",
        })
    selected = previous.get("page_id") or ""
    if not any(p["id"] == selected for p in clean_pages):
        selected = clean_pages[0]["id"] if len(clean_pages) == 1 else ""
    return {
        "user_token": user_token,
        "user_id": str(user.get("id") or ""),
        "user_name": user.get("name") or "",
        "expires_at": (time.time() + int(expires_in)) if expires_in else 0,
        "pages": clean_pages,
        "page_id": selected,
        "connected_at": time.time(),
    }


def selected_page(record: dict | None) -> dict | None:
    if not record:
        return None
    for page in record.get("pages") or []:
        if page.get("id") == record.get("page_id"):
            return page
    return None


def public_pages(record: dict | None) -> list[dict]:
    return [
        {"id": p["id"], "name": p["name"], "ig_id": p.get("ig_id") or "", "ig_username": p.get("ig_username") or ""}
        for p in (record or {}).get("pages") or []
    ]

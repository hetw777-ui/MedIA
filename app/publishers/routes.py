"""Routes YouTube / Meta (Instagram + Facebook) : connexion, choix de Page, publication, suivi, URL signées."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse

from app import config as app_config
from app.captions import normalize_tags
from app.db import get_video
from app.publishers import adapt, facebook, instagram, meta, store, youtube

log = logging.getLogger("studio.social")
router = APIRouter()
_TASKS: set[asyncio.Task] = set()
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{4,40}$")
PLATFORMS = ("youtube", "instagram", "facebook")
NAMES = {"youtube": "YouTube", "instagram": "Instagram", "facebook": "Facebook", "meta": "Meta"}

# Points de test : remplacés par des faux clients dans les tests.
def youtube_client() -> youtube.YouTubeClient:
    cid, secret = youtube.credentials()
    return youtube.YouTubeClient(cid, secret)


def meta_client() -> meta.MetaClient:
    app_id, secret = meta.credentials()
    return meta.MetaClient(app_id, secret)


def base_url() -> str:
    return app_config.APP_BASE_URL.rstrip("/")


def _back(platform: str, ok: bool, message: str = "") -> RedirectResponse:
    params = {"vue": "tiktok", "social": platform}
    if ok:
        params["connecte"] = "1"
    else:
        params["erreur"] = platform
        params["message"] = message
    return RedirectResponse("/studio?" + urlencode(params), status_code=302)


def _video_path(video_id: str):
    if not VIDEO_ID.match(video_id or ""):
        return None
    path = app_config.DATA / "videos" / video_id / "video.mp4"
    return path if path.exists() else None


# --- État des plateformes -----------------------------------------------------------------------

@router.get("/api/social/config")
def social_config():
    yt = store.get_account("youtube")
    mt = store.get_account("meta")
    page = meta.selected_page(mt)
    meta_expired = bool(mt and mt.get("expires_at") and mt["expires_at"] < time.time())
    yt_conf, mt_conf = youtube.configured(), meta.configured()
    return {
        "youtube": {
            "configured": yt_conf,
            "missing": [] if yt_conf else [n for n in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET") if not app_config.env(n)],
            "connected": bool(yt and yt.get("access_token")),
            "account": (yt or {}).get("channel_title") or "",
            "redirect_uri": base_url() + youtube.CALLBACK_PATH,
            "audited": youtube.audited(),
            "warning": None if youtube.audited() else youtube.UNVERIFIED_MESSAGE,
        },
        "meta": {
            "configured": mt_conf,
            "missing": [] if mt_conf else [n for n in ("META_APP_ID", "META_APP_SECRET") if not app_config.env(n)],
            "connected": bool(mt and mt.get("user_token")) and not meta_expired,
            "expired": meta_expired,
            "expires_at": (mt or {}).get("expires_at") or 0,
            "user": (mt or {}).get("user_name") or "",
            "redirect_uri": base_url() + meta.CALLBACK_PATH,
            "pages": meta.public_pages(mt),
            "page_id": (mt or {}).get("page_id") or "",
            "needs_ig": meta.NEEDS_IG_MESSAGE,
        },
        "instagram": {
            "ready": bool(page and page.get("ig_id")) and not meta_expired,
            "account": ("@" + page["ig_username"]) if page and page.get("ig_username") else "",
            "warning": None if (page and page.get("ig_id")) or not mt else meta.NEEDS_IG_MESSAGE,
        },
        "facebook": {
            "ready": bool(page) and not meta_expired,
            "account": (page or {}).get("name") or "",
        },
    }


# --- YouTube ------------------------------------------------------------------------------------

@router.get("/api/youtube/login")
def youtube_login():
    if not youtube.configured():
        return _back("youtube", False, "Configuration requise : ajoutez GOOGLE_CLIENT_ID et GOOGLE_CLIENT_SECRET sur Railway.")
    state = store.new_state("youtube")
    return RedirectResponse(youtube.authorize_url(base_url() + youtube.CALLBACK_PATH, state), status_code=302)


@router.get("/api/youtube/callback")
async def youtube_callback(code: str = "", state: str = "", error: str = ""):
    if error or not code:
        return _back("youtube", False, "L'autorisation Google a été refusée ou interrompue" + (f" ({error})" if error else "") + ". Relancez la connexion.")
    if not store.pop_state(state, "youtube"):
        return _back("youtube", False, "La demande de connexion YouTube a expiré. Cliquez de nouveau sur Connecter YouTube.")
    client = youtube_client()
    try:
        token = await client.exchange_code(code, base_url() + youtube.CALLBACK_PATH)
    except Exception:
        log.exception("echange jeton youtube")
        return _back("youtube", False, "Google n'a pas répondu à l'échange du jeton. Réessayez.")
    if not token.get("access_token"):
        log.warning("youtube token error=%s", str(token.get("error") or "")[:80])
        return _back("youtube", False, youtube.explain_google_error(token))
    granted = str(token.get("scope") or "")
    if granted and "youtube.upload" not in granted:
        return _back("youtube", False, "Google n'a pas accordé l'autorisation d'envoyer des vidéos (youtube.upload). Reconnectez en cochant la case.")
    record = youtube.token_record(token, store.get_account("youtube"))
    try:
        channel = await client.channel(record["access_token"])
        items = channel.get("items") or []
        if items:
            record["channel_id"] = items[0].get("id") or ""
            record["channel_title"] = ((items[0].get("snippet") or {}).get("title")) or ""
        elif not channel.get("error"):
            record["channel_title"] = ""
    except Exception:
        log.info("nom de chaîne youtube indisponible")
    store.save_account("youtube", record)
    return _back("youtube", True)


@router.post("/api/youtube/disconnect")
async def youtube_disconnect():
    record = store.get_account("youtube")
    if record and youtube.configured():
        try:
            await youtube_client().revoke(record.get("refresh_token") or record.get("access_token") or "")
        except Exception:
            log.info("retrait du jeton youtube ignoré")
    store.clear_account("youtube")
    return {"ok": True}


async def youtube_token() -> str:
    record = store.get_account("youtube")
    if not record or not record.get("access_token"):
        raise RuntimeError("Connectez YouTube d'abord.")
    if record.get("expires_at", 0) > time.time():
        return record["access_token"]
    if not record.get("refresh_token"):
        store.clear_account("youtube")
        raise RuntimeError("La session YouTube a expiré. Reconnectez YouTube.")
    refreshed = await youtube_client().refresh(record["refresh_token"])
    if not refreshed.get("access_token"):
        if refreshed.get("error") == "invalid_grant":
            store.clear_account("youtube")
        raise RuntimeError(youtube.explain_google_error(refreshed))
    store.save_account("youtube", youtube.token_record(refreshed, record))
    return refreshed["access_token"]


# --- Meta ---------------------------------------------------------------------------------------

@router.get("/api/meta/login")
def meta_login():
    if not meta.configured():
        return _back("meta", False, "Configuration requise : ajoutez META_APP_ID et META_APP_SECRET sur Railway.")
    state = store.new_state("meta")
    return RedirectResponse(meta.authorize_url(base_url() + meta.CALLBACK_PATH, state), status_code=302)


@router.get("/api/meta/callback")
async def meta_callback(code: str = "", state: str = "", error: str = "", error_description: str = "", error_reason: str = ""):
    if error or not code:
        detail = (error_description or error_reason or error)[:200]
        return _back("meta", False, "L'autorisation Facebook a été refusée ou interrompue" + (f" ({detail})" if detail else "") + ". Relancez la connexion.")
    if not store.pop_state(state, "meta"):
        return _back("meta", False, "La demande de connexion Meta a expiré. Cliquez de nouveau sur Connecter Facebook / Instagram.")
    client = meta_client()
    try:
        short = await client.exchange_code(code, base_url() + meta.CALLBACK_PATH)
        if not short.get("access_token"):
            return _back("meta", False, meta.explain_meta_error(short, short.get("_http_status", 0)) or "Meta n'a pas renvoyé de jeton.")
        long = await client.long_lived(short["access_token"])
        token = long.get("access_token") or short["access_token"]
        expires_in = long.get("expires_in") if long.get("access_token") else short.get("expires_in")
        user = await client.me(token)
        pages = await client.pages(token)
    except Exception:
        log.exception("connexion meta")
        return _back("meta", False, "Meta n'a pas répondu pendant la connexion. Réessayez.")
    if pages.get("error"):
        return _back("meta", False, meta.explain_meta_error(pages, pages.get("_http_status", 0)))
    record = meta.account_record(token, expires_in, user, pages.get("data") or [], store.get_account("meta"))
    store.save_account("meta", record)
    if not record["pages"]:
        return _back("meta", False, "Connexion réussie, mais aucune Page Facebook n'a été partagée avec MedIA. Reconnectez et cochez votre Page (et le compte Instagram lié).")
    return _back("meta", True)


@router.post("/api/meta/select")
async def meta_select(request: Request):
    body = await request.json()
    record = store.get_account("meta")
    if not record:
        raise HTTPException(401, "Connectez Facebook / Instagram d'abord.")
    page_id = str(body.get("page_id") or "")
    if not any(p["id"] == page_id for p in record.get("pages") or []):
        raise HTTPException(400, "Page inconnue.")
    record["page_id"] = page_id
    store.save_account("meta", record)
    return social_config()


@router.post("/api/meta/disconnect")
async def meta_disconnect():
    record = store.get_account("meta")
    if record and record.get("user_id") and meta.configured():
        try:
            await meta_client().revoke(record["user_id"], record.get("user_token") or "")
        except Exception:
            log.info("retrait des autorisations meta ignoré")
    store.clear_account("meta")
    return {"ok": True}


def _meta_page(need_ig: bool) -> dict:
    record = store.get_account("meta")
    if not record or not record.get("user_token"):
        raise RuntimeError("Connectez Facebook / Instagram d'abord.")
    if record.get("expires_at") and record["expires_at"] < time.time():
        raise RuntimeError("La connexion Meta a expiré (60 jours). Reconnectez Facebook / Instagram.")
    page = meta.selected_page(record)
    if not page:
        raise RuntimeError("Choisissez la Page Facebook à utiliser.")
    if need_ig and not page.get("ig_id"):
        raise RuntimeError(meta.NEEDS_IG_MESSAGE)
    return page


# --- URL signée pour Instagram (publique, temporaire) ------------------------------------------

@router.get("/api/media/{video_id}.mp4")
def signed_media(video_id: str, exp: str = "", sig: str = ""):
    if not store.media_signature_ok(video_id, exp, sig):
        raise HTTPException(403, "Lien expiré ou invalide.")
    path = _video_path(video_id)
    if not path:
        raise HTTPException(404, "Fichier absent.")
    return FileResponse(path, media_type="video/mp4")


# --- Publication ---------------------------------------------------------------------------------

def _caption_and_tags(row: dict, body: dict) -> tuple[str, list[str]]:
    if "caption" in body or "hashtags" in body:
        return str(body.get("caption") or "").strip(), normalize_tags(body.get("hashtags") or [])
    if row.get("publish_caption") is not None:
        return str(row["publish_caption"] or ""), normalize_tags(row.get("publish_hashtags") or [])
    return str(row.get("caption") or ""), normalize_tags(row.get("hashtags") or [])


async def run_youtube(record_id: str, path: str, caption: str, tags: list[str], options: dict) -> None:
    privacy = str(options.get("privacy") or "private")
    try:
        token = await youtube_token()
        payload = adapt.youtube_payload(caption, tags, str(options.get("title") or ""), privacy, ai_disclosure=options.get("ai_disclosure", True) is not False)
        store.update_publish(record_id, "UPLOADING", "Envoi à YouTube")
        result = await youtube_client().upload(token, path, payload)
        if result.get("error") or not result.get("id"):
            store.update_publish(record_id, "FAILED", "Échec", youtube.explain_google_error(result, result.get("_http_status", 0)))
            return
        vid = result["id"]
        final = ((result.get("status") or {}).get("privacyStatus")) or privacy
        detail = ""
        if not youtube.audited():
            detail = youtube.UNVERIFIED_MESSAGE
        elif final != privacy:
            detail = f"YouTube a enregistré la vidéo en « {final} »."
        label = {"public": "Publiée (publique)", "unlisted": "Publiée (non répertoriée)", "private": "Envoyée (privée)"}.get(final, "Envoyée")
        store.update_publish(record_id, "DONE", label, detail, f"https://youtube.com/shorts/{vid}")
    except RuntimeError as exc:
        store.update_publish(record_id, "FAILED", "Échec", str(exc))
    except Exception as exc:
        log.exception("publication youtube")
        store.update_publish(record_id, "FAILED", "Échec", f"Erreur inattendue pendant l'envoi YouTube : {type(exc).__name__}.")


async def run_instagram(record_id: str, video_id: str, caption: str, tags: list[str]) -> None:
    try:
        page = _meta_page(need_ig=True)
        base = base_url()
        if not base.startswith("https://"):
            raise RuntimeError("Instagram doit télécharger la vidéo depuis une adresse publique en https : définissez APP_BASE_URL.")
        url = base + store.signed_media_path(video_id, ttl=7200)

        async def progress(status: str, label: str) -> None:
            store.update_publish(record_id, status, label)

        store.update_publish(record_id, "UPLOADING", "Envoi à Instagram")
        result = await instagram.publish_reel(meta_client(), page["ig_id"], page["access_token"], url, adapt.instagram_caption(caption, tags), progress)
        if result.get("ok"):
            store.update_publish(record_id, "DONE", "Publiée", "", result.get("url") or "")
        else:
            store.update_publish(record_id, "FAILED", "Échec", result.get("error") or "Instagram a refusé la publication.")
    except RuntimeError as exc:
        store.update_publish(record_id, "FAILED", "Échec", str(exc))
    except Exception as exc:
        log.exception("publication instagram")
        store.update_publish(record_id, "FAILED", "Échec", f"Erreur inattendue pendant la publication Instagram : {type(exc).__name__}.")


async def run_facebook(record_id: str, path: str, caption: str, tags: list[str]) -> None:
    try:
        page = _meta_page(need_ig=False)

        async def progress(status: str, label: str) -> None:
            store.update_publish(record_id, status, label)

        result = await facebook.publish_reel(meta_client(), page["id"], page["access_token"], path, adapt.facebook_description(caption, tags), progress)
        if result.get("ok"):
            label = "Publiée" if not result.get("pending") else "Publiée (Facebook termine le traitement)"
            store.update_publish(record_id, "DONE", label, "", result.get("url") or "")
        else:
            store.update_publish(record_id, "FAILED", "Échec", result.get("error") or "Facebook a refusé la publication.")
    except RuntimeError as exc:
        store.update_publish(record_id, "FAILED", "Échec", str(exc))
    except Exception as exc:
        log.exception("publication facebook")
        store.update_publish(record_id, "FAILED", "Échec", f"Erreur inattendue pendant la publication Facebook : {type(exc).__name__}.")


def _spawn(coro) -> None:
    task = asyncio.create_task(coro)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


@router.post("/api/social/publish")
async def social_publish(request: Request):
    body = await request.json()
    video_id = str(body.get("video_id") or "")
    row = get_video(video_id) if VIDEO_ID.match(video_id) else None
    path = _video_path(video_id)
    if not row or not path:
        raise HTTPException(404, "Vidéo introuvable.")
    platforms = [p for p in (body.get("platforms") or []) if p in PLATFORMS]
    if not platforms:
        raise HTTPException(400, "Choisissez au moins une plateforme.")
    caption, tags = _caption_and_tags(row, body)
    results = []
    for platform in platforms:
        record_id = store.create_publish(video_id, platform)
        if platform == "youtube":
            _spawn(run_youtube(record_id, str(path), caption, tags, body.get("youtube") or {}))
        elif platform == "instagram":
            _spawn(run_instagram(record_id, video_id, caption, tags))
        else:
            _spawn(run_facebook(record_id, str(path), caption, tags))
        results.append({"platform": platform, "id": record_id})
    return {"publishes": results}


@router.get("/api/social/publishes/{record_id}")
def social_publish_status(record_id: str):
    row = store.get_publish(record_id)
    if not row:
        raise HTTPException(404, "Publication introuvable.")
    return {
        "platform": row["platform"], "status": row["status"], "label": row["label"],
        "detail": row["detail"], "url": row["url"], "done": row["status"] in {"DONE", "FAILED"},
    }

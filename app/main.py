"""Interface et API de MedIA."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import time
from urllib.parse import urlencode
from pathlib import Path

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.convertors import Convertor, register_url_convertor

from app.auth import COOKIE, make_session, password_ok, request_ok
from app.config import (
    APP_BASE_URL,
    DATA,
    LLM_API_KEY,
    LLM_BASE_URL,
    LLM_MODEL,
    elevenlabs_keys,
    SKILLS_DIR,
    STATIC_DIR,
    TIKTOK_APP_AUDITED,
    TIKTOK_CLIENT_KEY,
    TIKTOK_CLIENT_SECRET,
    app_password,
    demo_mode,
)
from app.brand import UnsafeURL, normalize_url
from app.captions import (
    TITLE_LIMIT, build_title, grok_caption, load_brand as load_video_brand, local_caption,
    normalize_tags, suggest_tags, title_length,
)
from app.db import (
    clear_tiktok_token,
    create_skill,
    get_skill,
    get_tiktok_token,
    get_video,
    init_db,
    list_skills,
    list_videos,
    pop_oauth_state,
    save_oauth_state,
    save_publish,
    save_publish_draft,
    save_skill,
    save_tiktok_token,
    seed_skills,
    update_video,
    rename_builtin_skills,
    clean_skill_texts,
    update_publish,
)
from app.elevenlabs import list_account_credits
from app.ideas import AGENTS, get_ideas
from app.pipeline import Job, run_job
from app.publishers.routes import router as social_router
from app.tiktok import (
    FAIL_REASONS,
    tiktok_error_parts,
    token_error_message,
    PRIVACY_LABELS,
    TikTokClient,
    UNAUDITED_MESSAGE,
    authorize_url,
    direct_init_body,
    explain_tiktok_error,
    inbox_init_body,
    pkce_pair,
    resolve_privacy,
)

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
log = logging.getLogger("studio")


class TikTokVerifyConvertor(Convertor[str]):
    regex = r"tiktok[A-Za-z0-9_-]*\.txt"

    def convert(self, value: str) -> str:
        return value

    def to_string(self, value: str) -> str:
        return value


register_url_convertor("tiktokfile", TikTokVerifyConvertor())

SEED = [
    ("tiktok-ego-openai", "videos", "ego", SKILLS_DIR / "tiktok-ego-openai.md"),
    ("tiktok-ego-dimensions", "videos", "dimensions", SKILLS_DIR / "tiktok-ego-dimensions.md"),
    ("tiktok-8-bit-video", "videos", "8bit", SKILLS_DIR / "tiktok-8-bit-video.md"),
    ("tiktok-music", "music", "music", SKILLS_DIR / "tiktok-music.md"),
    ("tiktok-entreprise", "entreprise", "entreprise", SKILLS_DIR / "tiktok-entreprise.md"),
    ("documentaire-archives", "videos", "archives", SKILLS_DIR / "documentaire-archives.md"),
    ("motion-explicatif-neon", "videos", "neon", SKILLS_DIR / "motion-explicatif-neon.md"),
    ("duel-split-screen", "videos", "splitscreen", SKILLS_DIR / "duel-split-screen.md"),
    ("vitrine-lieu-15s", "videos", "vitrine", SKILLS_DIR / "vitrine-lieu-15s.md"),
    ("promo-cinema-pov", "videos", "pov", SKILLS_DIR / "promo-cinema-pov.md"),
    ("pub-dynamique-produit", "videos", "pub-dynamique", SKILLS_DIR / "pub-dynamique-produit.md"),
]

JOBS: dict[str, Job] = {}
RUNNING = False

app = FastAPI(title="MedIA", docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
app.include_router(social_router)
# Retours OAuth YouTube / Meta et vidéo signée (lien temporaire vérifié par signature) : sans session.
PUBLIC_SOCIAL_PATHS = {"/api/youtube/callback", "/api/meta/callback"}


@app.on_event("startup")
def startup() -> None:
    init_db()
    seed_skills(SEED)
    rename_builtin_skills()
    clean_skill_texts()
    if app_password() is None:
        log.error("APP_PASSWORD est obligatoire sur Railway.")
    elif not __import__("os").environ.get("APP_PASSWORD"):
        log.warning("Mot de passe local par défaut : studio. Définissez APP_PASSWORD avant de publier.")


def _locked() -> JSONResponse | None:
    if app_password() is None:
        return JSONResponse({"detail": "Définissez APP_PASSWORD avant d'ouvrir le studio."}, status_code=503)
    return None


@app.middleware("http")
async def auth_middleware(request: Request, call_next):
    path = request.url.path
    if path in {"/", "/studio", "/terms", "/privacy", "/health"} or path.startswith("/static") or path.startswith("/api/login") or path.startswith("/api/tiktok/callback") or path in PUBLIC_SOCIAL_PATHS or path.startswith("/api/media/"):
        return await call_next(request)
    if path.startswith("/api/"):
        locked = _locked()
        if locked:
            return locked
        if not request_ok(request):
            return JSONResponse({"detail": "Connexion requise."}, status_code=401)
    return await call_next(request)


@app.get("/health")
def health():
    return {"ok": app_password() is not None, "demo": demo_mode()}


@app.get("/")
def home():
    return FileResponse(STATIC_DIR / "home.html")


@app.get("/studio")
def studio():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/terms")
def terms():
    return FileResponse(STATIC_DIR / "terms.html")


@app.get("/privacy")
def privacy():
    return FileResponse(STATIC_DIR / "privacy.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return FileResponse(STATIC_DIR / "favicon.ico", media_type="image/x-icon")


@app.get("/{filename:tiktokfile}", include_in_schema=False)
def tiktok_site_verification(filename: str):
    """Fichiers de vérification TikTok, servis à la racine, sans authentification."""
    root = (STATIC_DIR / "verification").resolve()
    path = (root / filename).resolve()
    if path.parent != root or not path.is_file():
        raise HTTPException(404, "Fichier introuvable.")
    return Response(content=path.read_bytes(), media_type="text/plain")


@app.post("/api/login")
async def login(request: Request):
    locked = _locked()
    if locked:
        return locked
    body = await request.json()
    if not password_ok(str(body.get("password") or "")):
        raise HTTPException(401, "Mot de passe incorrect.")
    response = JSONResponse({"ok": True})
    response.set_cookie(
        COOKIE, make_session(), httponly=True, samesite="lax", max_age=60 * 60 * 24 * 30,
        secure=APP_BASE_URL.startswith("https"), path="/",
    )
    return response


@app.post("/api/logout")
def logout():
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE, path="/")
    return response


@app.get("/api/me")
def me():
    return {"ok": True}


@app.get("/api/config")
def config():
    token = get_tiktok_token()
    return {
        "demo": demo_mode(),
        "elevenlabs": bool(elevenlabs_keys()),
        "elevenlabs_accounts": len(elevenlabs_keys()),
        "tiktok_configured": bool(TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET),
        "tiktok_connected": bool(token and token.get("access_token")),
        "audited": TIKTOK_APP_AUDITED,
        "unaudited_message": None if TIKTOK_APP_AUDITED else UNAUDITED_MESSAGE,
        "privacy_labels": PRIVACY_LABELS,
        "default_password": app_password() == "studio",
    }


def _sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@app.get("/api/ideas")
async def ideas(agent: str = "", refresh: int = 0, stream: int = 0):
    if agent not in AGENTS:
        raise HTTPException(400, "Agent inconnu.")
    if not stream:
        try:
            return await get_ideas(agent, refresh=bool(refresh))
        except RuntimeError:
            log.exception("idées")
            raise HTTPException(502, "Les idées n'ont pas pu être préparées.")

    async def body():
        queue: asyncio.Queue = asyncio.Queue()

        async def on_status(text: str) -> None:
            await queue.put({"type": "token", "step": "recherche", "text": text})

        async def run() -> None:
            try:
                result = await get_ideas(agent, refresh=bool(refresh), on_status=on_status)
                await queue.put({"type": "ideas", **result})
            except Exception:
                log.exception("idées")
                await queue.put({"type": "error", "message": "Les idées n'ont pas pu être préparées."})
            await queue.put(None)

        task = asyncio.create_task(run())
        try:
            while True:
                item = await queue.get()
                if item is None:
                    break
                yield _sse(item)
        finally:
            if not task.done():
                task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    return StreamingResponse(body(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/elevenlabs/accounts")
async def elevenlabs_accounts():
    return {"accounts": await list_account_credits()}


@app.get("/api/skills")
def skills():
    return {"skills": list_skills()}


@app.get("/api/skills/{skill_id}")
def skill_one(skill_id: str):
    row = get_skill(skill_id)
    if not row:
        raise HTTPException(404, "Skill introuvable.")
    return row


@app.put("/api/skills/{skill_id}")
async def skill_save(skill_id: str, request: Request):
    body = await request.json()
    row = save_skill(skill_id, str(body.get("name") or ""), str(body.get("body") or ""), body.get("description"))
    if not row:
        raise HTTPException(404, "Skill introuvable.")
    mirror = DATA / "skills"
    mirror.mkdir(parents=True, exist_ok=True)
    (mirror / f"{skill_id}.md").write_text(row["body"], encoding="utf-8")
    return row


@app.post("/api/skills")
async def skill_create(request: Request):
    body = await request.json()
    source = body.get("duplicate_of")
    if source:
        original = get_skill(source)
        if not original:
            raise HTTPException(404, "Skill à dupliquer introuvable.")
        return create_skill(
            original["agent"], original["style"],
            str(body.get("name") or f"Copie de {original['name']}"),
            original["body"],
        )
    agent = str(body.get("agent") or "videos")
    if agent not in {"videos", "music", "entreprise"}:
        raise HTTPException(400, "Agent inconnu.")
    name = str(body.get("name") or "Nouveau skill").strip()
    text = str(body.get("body") or f"---\nname: {name}\n---\n\n# {name}\n")
    return create_skill(agent, "custom", name, text)


@app.post("/api/jobs")
async def create_job(
    agent: str = Form(...),
    style: str = Form("ego"),
    subject: str = Form(...),
    skill_id: str = Form(""),
    duration: str = Form(""),
    lyrics: str = Form(""),
    company_url: str = Form(""),
    audio: UploadFile | None = File(None),
):
    if agent not in {"videos", "music", "entreprise"}:
        raise HTTPException(400, "Agent inconnu.")
    if agent == "videos" and style not in {"ego", "dimensions", "8bit", "pub-dynamique"}:
        style = "ego"
    if agent == "music":
        style = "music"
    if agent == "entreprise":
        style = "entreprise"
    subject = subject.strip()
    company = ""
    if agent == "entreprise" and company_url.strip():
        try:
            company = normalize_url(company_url)
        except UnsafeURL as exc:
            raise HTTPException(400, f"Lien de l'entreprise refusé : {exc}")
    if len(subject) < 3 and not company:
        raise HTTPException(400, "Indiquez un sujet ou le lien de l'entreprise.")
    hint = None
    if duration.strip():
        try:
            hint = float(duration.replace(",", "."))
        except ValueError:
            raise HTTPException(400, "Durée invalide.")
        if not 6 <= hint <= 75:
            raise HTTPException(400, "La durée doit être entre 6 et 75 secondes.")
    audio_path = None
    job_id = secrets.token_hex(8)
    if audio and audio.filename:
        incoming = DATA / "incoming"
        incoming.mkdir(parents=True, exist_ok=True)
        audio_path = incoming / f"{job_id}-{Path(audio.filename).name}"
        content = await audio.read()
        if len(content) > 30 * 1024 * 1024:
            raise HTTPException(400, "Fichier audio trop lourd (30 Mo maximum).")
        audio_path.write_bytes(content)
    global RUNNING
    if RUNNING:
        raise HTTPException(409, "Une vidéo est déjà en cours.")
    RUNNING = True
    job = Job(asyncio.get_running_loop())
    JOBS[job_id] = job

    async def runner():
        global RUNNING
        try:
            await run_job(job, {
                "agent": agent,
                "style": style,
                "subject": subject,
                "skill_id": skill_id,
                "duration": hint,
                "lyrics": lyrics,
                "company_url": company,
            }, audio_path)
        finally:
            RUNNING = False

    asyncio.create_task(runner())
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}/events")
async def job_events(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Tâche introuvable.")

    async def stream():
        index = 0
        while True:
            while index >= len(job.events):
                async with job.cond:
                    if index < len(job.events):
                        break
                    try:
                        await asyncio.wait_for(job.cond.wait(), timeout=15)
                    except asyncio.TimeoutError:
                        yield "data: {\"type\":\"ping\"}\n\n"
                        continue
            event = job.events[index]
            index += 1
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            if event.get("type") in {"done", "error"}:
                break

    return StreamingResponse(stream(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@app.get("/api/videos")
def videos():
    return {"videos": list_videos()}


@app.get("/api/videos/{video_id}")
def video_one(video_id: str):
    row = get_video(video_id)
    if not row:
        raise HTTPException(404, "Vidéo introuvable.")
    folder = DATA / "videos" / video_id
    stills = sorted(p.name for p in folder.glob("still_*.jpg")) if folder.exists() else []
    row["stills"] = stills
    return row


@app.get("/api/videos/{video_id}/file")
def video_file(video_id: str):
    path = DATA / "videos" / video_id / "video.mp4"
    if not path.exists():
        raise HTTPException(404, "Fichier absent.")
    return FileResponse(path, media_type="video/mp4", filename=f"tiktok-{video_id}.mp4")


@app.get("/api/videos/{video_id}/stills/{name}")
def video_still(video_id: str, name: str):
    if not name.startswith("still_") or not name.endswith(".jpg"):
        raise HTTPException(404, "Image absente.")
    path = DATA / "videos" / video_id / name
    if not path.exists():
        raise HTTPException(404, "Image absente.")
    return FileResponse(path, media_type="image/jpeg")


def _client() -> TikTokClient:
    if not (TIKTOK_CLIENT_KEY and TIKTOK_CLIENT_SECRET):
        raise HTTPException(400, "Renseignez TIKTOK_CLIENT_KEY et TIKTOK_CLIENT_SECRET.")
    return TikTokClient(TIKTOK_CLIENT_KEY, TIKTOK_CLIENT_SECRET)


async def _valid_token() -> str:
    row = get_tiktok_token()
    if not row or not row.get("access_token"):
        raise HTTPException(401, "Connectez TikTok d'abord.")
    if row.get("expires_at") and row["expires_at"] < time.time() and row.get("refresh_token"):
        refreshed = await _client().refresh(row["refresh_token"])
        if refreshed.get("access_token"):
            save_tiktok_token(
                refreshed["access_token"], refreshed.get("refresh_token") or row["refresh_token"],
                refreshed.get("open_id") or row.get("open_id") or "",
                int(refreshed.get("expires_in") or 3600), refreshed.get("scope") or row.get("scope") or "",
            )
            return refreshed["access_token"]
        clear_tiktok_token()
        raise HTTPException(401, "La session TikTok a expiré. Reconnectez le compte.")
    return row["access_token"]


@app.get("/api/tiktok/login")
def tiktok_login():
    _client()
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    save_oauth_state(state, verifier)
    redirect = f"{APP_BASE_URL}/api/tiktok/callback"
    return RedirectResponse(authorize_url(TIKTOK_CLIENT_KEY, redirect, state, challenge))


@app.get("/api/tiktok/callback")
async def tiktok_callback(code: str = "", state: str = "", error: str = ""):
    if error or not code:
        return RedirectResponse("/studio?" + urlencode({"vue": "tiktok", "erreur": "autorise", "message": "L'autorisation TikTok a été refusée ou interrompue. Relancez la connexion."}))
    verifier = pop_oauth_state(state)
    if not verifier:
        return RedirectResponse("/studio?" + urlencode({"vue": "tiktok", "erreur": "state", "message": "La demande de connexion TikTok a expiré (état inconnu). Cliquez de nouveau sur Connecter TikTok."}))
    try:
        token = await _client().exchange_code(code, f"{APP_BASE_URL}/api/tiktok/callback", verifier)
    except Exception:
        log.exception("echange jeton tiktok")
        return RedirectResponse("/studio?vue=tiktok&erreur=jeton")
    if not token.get("access_token"):
        log.warning(
            "tiktok token error code=%s description=%s client_key=%s secret_length=%d",
            str(token.get("error") or "")[:60], str(token.get("error_description") or "")[:200],
            TIKTOK_CLIENT_KEY, len(TIKTOK_CLIENT_SECRET or ""),
        )
        message = token_error_message(token, TIKTOK_CLIENT_KEY)
        return RedirectResponse("/studio?" + urlencode({"vue": "tiktok", "erreur": "jeton", "message": message}))
    save_tiktok_token(
        token["access_token"], token.get("refresh_token") or "",
        token.get("open_id") or "", int(token.get("expires_in") or 3600), token.get("scope") or "",
    )
    return RedirectResponse("/studio?vue=tiktok&connecte=1")


@app.post("/api/tiktok/disconnect")
async def tiktok_disconnect():
    row = get_tiktok_token()
    if row and row.get("access_token") and TIKTOK_CLIENT_KEY:
        try:
            await _client().revoke(row["access_token"])
        except Exception:
            log.info("retrait du jeton tiktok ignore")
    clear_tiktok_token()
    return {"ok": True}


@app.get("/api/tiktok/creator")
async def tiktok_creator():
    token = await _valid_token()
    payload = await _client().creator_info(token)
    message = explain_tiktok_error(payload)
    data = payload.get("data") or {}
    options = data.get("privacy_level_options") or []
    return {
        "nickname": data.get("creator_nickname") or data.get("creator_username") or "",
        "avatar": data.get("creator_avatar_url") or "",
        "options": options,
        "labels": {key: PRIVACY_LABELS.get(key, key) for key in options},
        "comment_disabled": bool(data.get("comment_disabled")),
        "duet_disabled": bool(data.get("duet_disabled")),
        "stitch_disabled": bool(data.get("stitch_disabled")),
        "max_duration": data.get("max_video_post_duration_sec"),
        "audited": TIKTOK_APP_AUDITED,
        "warning": None if TIKTOK_APP_AUDITED else UNAUDITED_MESSAGE,
        "error": message,
    }


async def _draft(video_id: str) -> dict:
    row = get_video(video_id)
    if not row:
        raise HTTPException(404, "Vidéo introuvable.")
    brand = load_video_brand(DATA, video_id)
    if row.get("publish_caption") is not None:
        caption, tags, source = row["publish_caption"], normalize_tags(row.get("publish_hashtags") or []), "modifiée"
    else:
        caption, tags, source = (row.get("caption") or "").strip(), normalize_tags(row.get("hashtags") or []), "génération"
        if not caption:
            found = {}
            if LLM_API_KEY:
                found = await grok_caption(row, brand, LLM_BASE_URL, LLM_API_KEY, LLM_MODEL)
            if found:
                caption, tags, source = found["caption"], found["hashtags"], "grok"
            else:
                caption, source = local_caption(row, brand), "local"
            update_video(video_id, caption=caption, hashtags=tags)
    title = build_title(caption, tags)
    return {
        "caption": caption, "hashtags": tags, "source": source, "limit": TITLE_LIMIT, "length": title_length(title),
        "suggestions": suggest_tags(row, brand, exclude=tags),
    }


@app.get("/api/videos/{video_id}/publish-draft")
async def publish_draft(video_id: str):
    return await _draft(video_id)


@app.put("/api/videos/{video_id}/publish-draft")
async def save_draft(video_id: str, request: Request):
    row = get_video(video_id)
    if not row:
        raise HTTPException(404, "Vidéo introuvable.")
    body = await request.json()
    caption = str(body.get("caption") or "").strip()[:4000]
    tags = normalize_tags(body.get("hashtags") or [])
    save_publish_draft(video_id, caption, tags)
    title = build_title(caption, tags)
    brand = load_video_brand(DATA, video_id)
    return {
        "caption": caption, "hashtags": tags, "limit": TITLE_LIMIT, "length": title_length(title),
        "suggestions": suggest_tags(row, brand, exclude=tags),
    }


@app.post("/api/videos/{video_id}/publish")
async def publish(video_id: str, request: Request):
    row = get_video(video_id)
    path = DATA / "videos" / video_id / "video.mp4"
    if not row or not path.exists():
        raise HTTPException(404, "Vidéo introuvable.")
    body = await request.json()
    mode = body.get("mode") or "direct"
    if mode not in {"direct", "inbox"}:
        raise HTTPException(400, "Mode inconnu.")
    token = await _valid_token()
    client = _client()
    size = path.stat().st_size
    privacy = ""
    if mode == "inbox":
        init = await client.init_inbox(token, inbox_init_body(size))
    else:
        creator = await client.creator_info(token)
        options = ((creator.get("data") or {}).get("privacy_level_options")) or []
        privacy, warning = resolve_privacy(body.get("privacy"), options, TIKTOK_APP_AUDITED)
        if "caption" in body or "hashtags" in body:
            caption = str(body.get("caption") or "").strip()
            tags = normalize_tags(body.get("hashtags") or [])
            save_publish_draft(video_id, caption, tags)
        elif row.get("publish_caption") is not None:
            caption, tags = row["publish_caption"], normalize_tags(row.get("publish_hashtags") or [])
        else:
            caption, tags = str(row.get("caption") or ""), normalize_tags(row.get("hashtags") or [])
        title = build_title(caption, tags)
        if title_length(title) > TITLE_LIMIT:
            raise HTTPException(
                400, f"Légende + hashtags trop longs : {title_length(title)} / {TITLE_LIMIT} caractères. Raccourcissez la légende ou retirez des hashtags.",
            )
        init = await client.init_direct(token, direct_init_body(
            size, title, privacy,
            comment=not body.get("disable_comment", False),
            duet=not body.get("disable_duet", False),
            stitch=not body.get("disable_stitch", False),
        ))
        if warning:
            init["_warning"] = warning
    message = explain_tiktok_error(init)
    data = init.get("data") or {}
    if (message and not data.get("upload_url")) or not data.get("upload_url"):
        code, detail, log_id = tiktok_error_parts(init)
        log.warning(
            "tiktok publish init refusé video=%s mode=%s privacy=%s size=%d http=%s code=%s message=%s log_id=%s",
            video_id, mode, privacy, size, init.get("_http_status"), code, detail[:300], log_id,
        )
        raise HTTPException(400, message or "TikTok n'a pas renvoyé d'adresse d'envoi.")
    upload_url = data.get("upload_url")
    publish_id = data.get("publish_id") or ""
    try:
        await client.upload_file(upload_url, str(path), size)
    except RuntimeError as exc:
        log.warning("tiktok upload refusé video=%s publish_id=%s : %s", video_id, publish_id, str(exc)[:300])
        raise HTTPException(400, str(exc)) from exc
    record = save_publish(video_id, mode, publish_id, "PROCESSING_UPLOAD", init.get("_warning") or "")
    return {"id": record, "publish_id": publish_id, "mode": mode, "warning": init.get("_warning")}


@app.get("/api/publishes/{record_id}")
async def publish_status(record_id: str):
    from app.db import connect
    with connect() as conn:
        row = conn.execute("SELECT * FROM publishes WHERE id = ?", (record_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Publication introuvable.")
    token = await _valid_token()
    payload = await _client().status(token, row["publish_id"])
    data = payload.get("data") or {}
    status = data.get("status") or "UNKNOWN"
    detail = explain_tiktok_error(payload) or data.get("fail_reason") or ""
    if status == "FAILED" or (detail and not data.get("status")):
        code, tiktok_message, log_id = tiktok_error_parts(payload)
        log.warning(
            "tiktok statut publication=%s statut=%s fail_reason=%s code=%s message=%s log_id=%s",
            row["publish_id"], status, str(data.get("fail_reason") or "")[:200], code, tiktok_message[:300], log_id,
        )
        if status == "FAILED" and data.get("fail_reason"):
            reason = str(data["fail_reason"])
            detail = (detail + " " if detail else "") + "Raison TikTok : " + FAIL_REASONS.get(reason, reason)
    labels = {
        "PROCESSING_UPLOAD": "Envoi en cours",
        "PROCESSING_DOWNLOAD": "TikTok récupère la vidéo",
        "SEND_TO_USER_INBOX": "Dans votre boîte TikTok (brouillon)",
        "PUBLISH_COMPLETE": "Publiée",
        "FAILED": "Échec",
    }
    update_publish(record_id, status, detail)
    return {"status": status, "label": labels.get(status, status), "detail": detail, "mode": row["mode"]}

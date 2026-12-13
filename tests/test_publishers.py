import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main
from app import config as app_config
from app.auth import COOKIE, make_session
from app.db import create_video, init_db, update_video
from app.publishers import adapt, facebook, instagram, meta, routes, store, youtube


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for name in ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "META_APP_ID", "META_APP_SECRET", "META_CONFIG_ID", "YOUTUBE_APP_AUDITED"):
        monkeypatch.delenv(name, raising=False)
    init_db()
    store.clear_account("youtube")
    store.clear_account("meta")
    yield


def _client(auth=True):
    client = TestClient(main.app)
    if auth:
        client.cookies.set(COOKIE, make_session())
    return client


def _video_with_file(caption="Le ciel, expliqué.", tags=None):
    video_id = create_video("videos", "ego", None, "Pourquoi le ciel est bleu ?", True)
    update_video(video_id, caption=caption, hashtags=tags or ["#ciel", "#science"])
    folder = app_config.DATA / "videos" / video_id
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "video.mp4").write_bytes(b"\x00" * 2048)
    return video_id


# --- Chiffrement, états, URL signées -----------------------------------------------------------

def test_tokens_are_encrypted_at_rest_and_tamper_proof():
    blob = store.encrypt({"access_token": "secret-123"})
    assert "secret-123" not in blob
    assert store.decrypt(blob) == {"access_token": "secret-123"}
    broken = blob[:-4] + ("AAAA" if not blob.endswith("AAAA") else "BBBB")
    assert store.decrypt(broken) is None
    store.save_account("youtube", {"access_token": "abc"})
    from app.db import connect
    with connect() as conn:
        raw = conn.execute("SELECT blob FROM social_accounts WHERE platform='youtube'").fetchone()["blob"]
    assert "abc" not in raw and store.get_account("youtube") == {"access_token": "abc"}


def test_oauth_state_is_single_use_and_platform_bound():
    state = store.new_state("youtube")
    assert not store.pop_state(state, "meta")
    state = store.new_state("youtube")
    assert store.pop_state(state, "youtube")
    assert not store.pop_state(state, "youtube")


def test_signed_media_url_expires_and_checks_signature():
    vid = _video_with_file()
    path = store.signed_media_path(vid, ttl=60)
    client = _client(auth=False)
    assert client.get(path).status_code == 200
    assert client.get(path.replace("sig=", "sig=0")).status_code == 403
    old = int(time.time()) - 5
    assert client.get(f"/api/media/{vid}.mp4?exp={old}&sig={store.sign_media(vid, old)}").status_code == 403


# --- Adaptation des légendes -------------------------------------------------------------------

def test_youtube_payload_rules():
    tags = ["#ciel"] + [f"#motcle{i:03d}" for i in range(80)]
    p = adapt.youtube_payload("Pourquoi le ciel est bleu ? La réponse en 40 secondes. <b>", tags, privacy="public")
    assert p["snippet"]["title"] == "Pourquoi le ciel est bleu ?"
    assert "#Shorts" in p["snippet"]["description"] and "<" not in p["snippet"]["description"]
    assert len(",".join(p["snippet"]["tags"])) <= 500 and all(not t.startswith("#") for t in p["snippet"]["tags"])
    assert p["status"] == {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "embeddable": True, "containsSyntheticMedia": True}
    long = adapt.youtube_payload("x" * 300, [], title="")
    assert len(long["snippet"]["title"]) <= 100
    assert adapt.youtube_payload("a", [], privacy="weird")["status"]["privacyStatus"] == "private"


def test_instagram_caption_limits():
    tags = [f"#t{i}" for i in range(50)]
    cap = adapt.instagram_caption("Bonjour #inline", tags)
    assert cap.count("#") <= 30 and len(cap) <= 2200
    assert len(adapt.instagram_caption("y" * 3000, ["#a"])) <= 2200
    assert adapt.facebook_description("Salut", ["#a", "#b"]) == "Salut\n\n#a #b"


# --- Configuration requise ---------------------------------------------------------------------

def test_config_reports_configuration_required_when_env_missing():
    data = _client().get("/api/social/config").json()
    assert data["youtube"]["configured"] is False and data["youtube"]["missing"] == ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"]
    assert data["meta"]["configured"] is False and "META_APP_ID" in data["meta"]["missing"]
    assert data["youtube"]["redirect_uri"].endswith("/api/youtube/callback")
    assert data["meta"]["redirect_uri"].endswith("/api/meta/callback")
    r = _client().get("/api/youtube/login", follow_redirects=False)
    assert r.status_code == 302 and "Configuration+requise" in r.headers["location"]
    r = _client().get("/api/meta/login", follow_redirects=False)
    assert r.status_code == 302 and "Configuration+requise" in r.headers["location"]


def test_social_routes_require_session_but_callbacks_do_not():
    assert _client(auth=False).get("/api/social/config").status_code == 401
    r = _client(auth=False).get("/api/youtube/callback?error=access_denied", follow_redirects=False)
    assert r.status_code == 302 and "erreur=youtube" in r.headers["location"]


# --- YouTube (API simulée) -----------------------------------------------------------------------

def test_youtube_login_url(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "s3cret")
    r = _client().get("/api/youtube/login", follow_redirects=False)
    loc = r.headers["location"]
    assert loc.startswith(youtube.AUTH_URL) and "access_type=offline" in loc and "prompt=consent" in loc
    assert "youtube.upload" in loc and "youtube.readonly" in loc and "s3cret" not in loc
    assert "redirect_uri=" + "http%3A%2F%2F" in loc or "redirect_uri=https" in loc


def _yt_transport(log):
    def handler(request: httpx.Request):
        log.append((request.method, str(request.url)))
        url = str(request.url)
        if url.startswith(youtube.TOKEN_URL):
            body = dict(x.split("=") for x in request.content.decode().split("&"))
            if body.get("grant_type") == "refresh_token":
                return httpx.Response(200, json={"access_token": "new-at", "expires_in": 3600})
            return httpx.Response(200, json={"access_token": "access-tok-xyz", "refresh_token": "refresh-tok-xyz", "expires_in": 3600,
                                             "scope": youtube.SCOPES})
        if url.startswith(youtube.CHANNELS_URL):
            return httpx.Response(200, json={"items": [{"id": "UC1", "snippet": {"title": "1art1st"}}]})
        if url.startswith(youtube.UPLOAD_URL) and request.method == "POST":
            meta_body = json.loads(request.content)
            assert meta_body["status"]["selfDeclaredMadeForKids"] is False
            assert request.headers["X-Upload-Content-Length"] == "2048"
            return httpx.Response(200, headers={"Location": "https://upload.example/session1"})
        if url == "https://upload.example/session1":
            return httpx.Response(200, json={"id": "vid123", "status": {"privacyStatus": "private", "uploadStatus": "uploaded"}})
        return httpx.Response(404, json={"error": {"message": "inattendu"}})
    return httpx.MockTransport(handler)


def test_youtube_connect_and_publish_end_to_end(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "sec")
    calls = []
    transport = _yt_transport(calls)
    monkeypatch.setattr(routes, "youtube_client", lambda: youtube.YouTubeClient("cid", "sec", transport))
    client = _client()
    state = store.new_state("youtube")
    r = client.get(f"/api/youtube/callback?code=abc&state={state}", follow_redirects=False)
    assert "connecte=1" in r.headers["location"]
    cfg = client.get("/api/social/config").json()
    assert cfg["youtube"]["connected"] and cfg["youtube"]["account"] == "1art1st"
    assert "refresh-tok-xyz" not in json.dumps(cfg) and "access-tok-xyz" not in json.dumps(cfg)
    # Jeton expiré : rafraîchi automatiquement.
    rec = store.get_account("youtube")
    rec["expires_at"] = time.time() - 10
    store.save_account("youtube", rec)
    vid = _video_with_file()
    rid = store.create_publish(vid, "youtube")
    asyncio.run(routes.run_youtube(rid, str(app_config.DATA / "videos" / vid / "video.mp4"), "Le ciel.", ["#ciel"], {"privacy": "public"}))
    row = store.get_publish(rid)
    assert row["status"] == "DONE" and row["url"] == "https://youtube.com/shorts/vid123"
    assert "audit" in row["detail"]  # projet non audité : message clair
    assert store.get_account("youtube")["access_token"] == "new-at"


def test_youtube_error_messages_are_french_and_specific():
    msg = youtube.explain_google_error({"error": {"code": 403, "message": "quota", "errors": [{"reason": "quotaExceeded"}]}}, 403)
    assert "quota" in msg.lower() and "Réessayez demain" in msg
    assert "chaîne" in youtube.explain_google_error({"error": {"errors": [{"reason": "youtubeSignupRequired"}]}})
    assert "7 jours" in youtube.explain_google_error({"error": "invalid_grant"})


def test_youtube_refresh_revoked_disconnects(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "sec")
    transport = httpx.MockTransport(lambda req: httpx.Response(400, json={"error": "invalid_grant"}))
    monkeypatch.setattr(routes, "youtube_client", lambda: youtube.YouTubeClient("cid", "sec", transport))
    store.save_account("youtube", {"access_token": "x", "refresh_token": "r", "expires_at": 0})
    with pytest.raises(RuntimeError) as err:
        asyncio.run(routes.youtube_token())
    assert "invalid_grant" in str(err.value) and store.get_account("youtube") is None


# --- Meta (API simulée) ---------------------------------------------------------------------------

def _meta_transport(log, ig_statuses=("IN_PROGRESS", "FINISHED"), fail_publish=False):
    statuses = list(ig_statuses)

    def handler(request: httpx.Request):
        url = str(request.url)
        path = request.url.path
        log.append((request.method, path))
        if path.endswith("/oauth/access_token"):
            if "fb_exchange_token" in url:
                return httpx.Response(200, json={"access_token": "long-user", "expires_in": 5184000})
            return httpx.Response(200, json={"access_token": "short-user"})
        if path.endswith("/me/accounts"):
            return httpx.Response(200, json={"data": [
                {"id": "P1", "name": "MedIA Page", "access_token": "page-token",
                 "instagram_business_account": {"id": "IG1", "username": "media.studio"}},
            ]})
        if path.endswith("/me"):
            return httpx.Response(200, json={"id": "U1", "name": "Marco"})
        if path.endswith("/IG1/media") and request.method == "POST":
            body = request.content.decode()
            assert "media_type=REELS" in body and "video_url=https" in body
            return httpx.Response(200, json={"id": "C1"})
        if path.endswith("/C1"):
            return httpx.Response(200, json={"status_code": statuses.pop(0) if statuses else "FINISHED"})
        if path.endswith("/IG1/media_publish"):
            if fail_publish:
                return httpx.Response(400, json={"error": {"message": "Application does not have permission", "code": 10, "fbtrace_id": "T1"}})
            return httpx.Response(200, json={"id": "M1"})
        if path.endswith("/M1"):
            return httpx.Response(200, json={"permalink": "https://www.instagram.com/reel/abc/"})
        if path.endswith("/P1/video_reels"):
            body = request.content.decode()
            if "upload_phase=start" in body:
                return httpx.Response(200, json={"video_id": "V1", "upload_url": "https://rupload.facebook.com/video-upload/v27.0/V1"})
            assert "video_state=PUBLISHED" in body and "description=" in body
            return httpx.Response(200, json={"success": True})
        if request.url.host == "rupload.facebook.com":
            assert request.headers["Authorization"] == "OAuth page-token"
            assert request.headers["offset"] == "0" and request.headers["file_size"] == "2048"
            return httpx.Response(200, json={"success": True})
        if path.endswith("/V1"):
            return httpx.Response(200, json={"status": {"video_status": "ready", "publishing_phase": {"status": "complete"}},
                                             "permalink_url": "/reel/V1"})
        return httpx.Response(404, json={"error": {"message": "inattendu " + path, "code": 100}})
    return httpx.MockTransport(handler)


def _connect_meta(monkeypatch, transport):
    monkeypatch.setenv("META_APP_ID", "app1")
    monkeypatch.setenv("META_APP_SECRET", "appsecret")
    monkeypatch.setattr(routes, "meta_client", lambda: meta.MetaClient("app1", "appsecret", transport))
    client = _client()
    state = store.new_state("meta")
    r = client.get(f"/api/meta/callback?code=xyz&state={state}", follow_redirects=False)
    return client, r


def test_meta_login_url_scope_or_config_id(monkeypatch):
    monkeypatch.setenv("META_APP_ID", "app1")
    monkeypatch.setenv("META_APP_SECRET", "appsecret")
    loc = _client().get("/api/meta/login", follow_redirects=False).headers["location"]
    assert loc.startswith("https://www.facebook.com/v27.0/dialog/oauth") and "instagram_content_publish" in loc and "appsecret" not in loc
    monkeypatch.setenv("META_CONFIG_ID", "cfg9")
    loc = _client().get("/api/meta/login", follow_redirects=False).headers["location"]
    assert "config_id=cfg9" in loc and "scope=" not in loc


def test_meta_connect_lists_page_and_instagram(monkeypatch):
    log = []
    client, r = _connect_meta(monkeypatch, _meta_transport(log))
    assert "connecte=1" in r.headers["location"]
    cfg = client.get("/api/social/config").json()
    assert cfg["meta"]["connected"] and cfg["meta"]["page_id"] == "P1"
    assert cfg["instagram"]["ready"] and cfg["instagram"]["account"] == "@media.studio"
    assert cfg["facebook"]["ready"] and "page-token" not in json.dumps(cfg) and "long-user" not in json.dumps(cfg)
    assert store.get_account("meta")["user_token"] == "long-user"


def test_instagram_and_facebook_publish(monkeypatch):
    log = []
    transport = _meta_transport(log)
    _connect_meta(monkeypatch, transport)
    monkeypatch.setattr(app_config, "APP_BASE_URL", "https://media.example")
    monkeypatch.setattr(instagram.asyncio, "sleep", _nosleep)
    monkeypatch.setattr(facebook.asyncio, "sleep", _nosleep)
    vid = _video_with_file()
    rid = store.create_publish(vid, "instagram")
    asyncio.run(routes.run_instagram(rid, vid, "Le ciel.", ["#ciel"]))
    row = store.get_publish(rid)
    assert row["status"] == "DONE" and row["url"] == "https://www.instagram.com/reel/abc/", row["detail"]
    rid = store.create_publish(vid, "facebook")
    asyncio.run(routes.run_facebook(rid, str(app_config.DATA / "videos" / vid / "video.mp4"), "Le ciel.", ["#ciel"]))
    row = store.get_publish(rid)
    assert row["status"] == "DONE" and row["url"] == "https://www.facebook.com/reel/V1", row["detail"]


async def _nosleep(_seconds):
    return None


def test_instagram_permission_error_is_explained(monkeypatch):
    transport = _meta_transport([], fail_publish=True)
    _connect_meta(monkeypatch, transport)
    monkeypatch.setattr(app_config, "APP_BASE_URL", "https://media.example")
    monkeypatch.setattr(instagram.asyncio, "sleep", _nosleep)
    vid = _video_with_file()
    rid = store.create_publish(vid, "instagram")
    asyncio.run(routes.run_instagram(rid, vid, "x", []))
    row = store.get_publish(rid)
    assert row["status"] == "FAILED" and "Permission manquante" in row["detail"] and "code 10" in row["detail"] and "T1" in row["detail"]


def test_instagram_requires_professional_account(monkeypatch):
    store.save_account("meta", {"user_token": "u", "expires_at": time.time() + 999, "page_id": "P1",
                                "pages": [{"id": "P1", "name": "Page", "access_token": "pt", "ig_id": "", "ig_username": ""}]})
    vid = _video_with_file()
    rid = store.create_publish(vid, "instagram")
    asyncio.run(routes.run_instagram(rid, vid, "x", []))
    row = store.get_publish(rid)
    assert row["status"] == "FAILED" and "professionnel" in row["detail"] and "Page Facebook" in row["detail"]
    cfg = _client().get("/api/social/config").json()
    assert cfg["instagram"]["ready"] is False and cfg["facebook"]["ready"] is True


def test_publish_endpoint_validates_and_queues(monkeypatch):
    client = _client()
    vid = _video_with_file()
    assert client.post("/api/social/publish", json={"video_id": vid, "platforms": []}).status_code == 400
    assert client.post("/api/social/publish", json={"video_id": "../etc", "platforms": ["youtube"]}).status_code == 404
    seen = []

    async def fake_run(record_id, path, caption, tags, options):
        seen.append((caption, tags, options))
        store.update_publish(record_id, "FAILED", "Échec", "Connectez YouTube d'abord.")

    monkeypatch.setattr(routes, "run_youtube", fake_run)
    data = client.post("/api/social/publish", json={"video_id": vid, "platforms": ["youtube"], "caption": "C", "hashtags": ["#a"],
                                                     "youtube": {"privacy": "unlisted"}}).json()
    rid = data["publishes"][0]["id"]
    status = {}
    for _ in range(50):
        status = client.get(f"/api/social/publishes/{rid}").json()
        if status["done"]:
            break
        time.sleep(0.02)
    assert status["status"] == "FAILED" and status["detail"] == "Connectez YouTube d'abord."
    assert seen and seen[0][0] == "C" and seen[0][1] == ["#a"] and seen[0][2]["privacy"] == "unlisted"


def test_studio_page_lists_three_platforms():
    html = _client().get("/studio").text
    assert 'id="social-accounts"' in html and 'id="platform-list"' in html and "social.js" in html
    js = _client().get("/static/social.js").text
    for name in ("YouTube Shorts", "Instagram Reels", "Facebook Reels", "Configuration requise"):
        assert name in js

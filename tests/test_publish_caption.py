import asyncio

import pytest
from fastapi.testclient import TestClient

import app.main as main
from app.auth import COOKIE, make_session
from app.captions import TITLE_LIMIT, build_title, clean_tag, grok_caption, normalize_tags, suggest_tags, title_length
from app.db import create_video, get_video, init_db, update_video


def _client():
    init_db()
    client = TestClient(main.app)
    client.cookies.set(COOKIE, make_session())
    return client


def _video(subject="Pourquoi le ciel est bleu ?", agent="videos", style="ego", caption="Le ciel, expliqué.", tags=None, script=""):
    video_id = create_video(agent, style, None, subject, True)
    update_video(video_id, caption=caption, hashtags=tags if tags is not None else ["#ciel", "#science"], script=script)
    return video_id


def test_tag_cleaning_prefix_dedupe_no_spaces():
    assert clean_tag(" #Mon Tag ! ") == "#montag"
    assert clean_tag("###") == "" and clean_tag("") == ""
    assert clean_tag("Électricité") == "#électricité"
    assert normalize_tags("#A #a b, c,, #B") == ["#a", "#b", "#c"]
    assert normalize_tags(["#x", "X", "#y y"]) == ["#x", "#yy"]
    assert len(clean_tag("a" * 80)) == 31


def test_title_is_caption_then_tags_and_counts_utf16():
    assert build_title("Salut", ["#a", "#b"]) == "Salut #a #b"
    assert build_title("", ["#a"]) == "#a" and build_title("Seul", []) == "Seul"
    assert title_length("é😀") == 3
    assert TITLE_LIMIT == 2200


def test_suggestions_topic_niche_and_broad_without_duplicates():
    video = {"subject": "Pourquoi la fusée de la NASA décolle ?", "agent": "videos", "style": "ego", "script": ""}
    tags = suggest_tags(video, exclude=["#pourtoi"])
    assert "#pourtoi" not in tags
    assert any(t in tags for t in ("#fusée", "#nasa", "#décolle"))
    assert "#espace" in tags and "#apprendresurtiktok" in tags and "#fyp" in tags
    assert len(tags) == len(set(tags))
    brand = {"name": "Boulangerie Dupont", "city": "Lausanne", "area": "Suisse romande", "location": "Lausanne"}
    pub = suggest_tags({"subject": "Présenter Boulangerie Dupont", "agent": "entreprise", "style": "entreprise"}, brand)
    assert pub[:2] == ["#boulangeriedupont", "#lausanne"] and "#suisseromande" in pub and "#pme" in pub
    assert "#8bit" in suggest_tags({"subject": "Zelda", "agent": "videos", "style": "8bit"})


def test_draft_prefills_from_generation_then_edits_persist():
    client = _client()
    vid = _video()
    first = client.get(f"/api/videos/{vid}/publish-draft").json()
    assert first["caption"] == "Le ciel, expliqué." and first["hashtags"] == ["#ciel", "#science"] and first["source"] == "génération"
    assert first["limit"] == 2200 and first["length"] == len("Le ciel, expliqué. #ciel #science")
    assert "#ciel" not in first["suggestions"] and "#pourtoi" in first["suggestions"]
    saved = client.put(f"/api/videos/{vid}/publish-draft", json={"caption": "  Nouveau texte  ", "hashtags": ["#Ciel", "ciel", "Bleu ciel", "#x"]}).json()
    assert saved["caption"] == "Nouveau texte" and saved["hashtags"] == ["#ciel", "#bleuciel", "#x"]
    again = client.get(f"/api/videos/{vid}/publish-draft").json()
    assert again["source"] == "modifiée" and again["caption"] == "Nouveau texte" and again["hashtags"] == ["#ciel", "#bleuciel", "#x"]
    assert get_video(vid)["caption"] == "Le ciel, expliqué."
    assert client.get("/api/videos/inconnu/publish-draft").status_code == 404


def test_draft_without_stored_caption_uses_grok_then_local(monkeypatch):
    client = _client()
    vid = _video(caption="", tags=[], script="Le ciel diffuse la lumière bleue. Le reste se perd.")
    monkeypatch.setattr(main, "LLM_API_KEY", "")
    local = client.get(f"/api/videos/{vid}/publish-draft").json()
    assert local["source"] == "local" and local["caption"].startswith("Le ciel diffuse")

    vid2 = _video(caption="", tags=[])
    called = {}

    async def fake(row, brand, base, key, model, post=None):
        called["ok"] = (base, model)
        return {"caption": "Pourquoi le ciel est bleu, en 10 secondes", "hashtags": ["#ciel", "#science"]}

    monkeypatch.setattr(main, "LLM_API_KEY", "k")
    monkeypatch.setattr(main, "grok_caption", fake)
    data = client.get(f"/api/videos/{vid2}/publish-draft").json()
    assert data["source"] == "grok" and data["hashtags"] == ["#ciel", "#science"] and called["ok"]
    assert get_video(vid2)["caption"] == "Pourquoi le ciel est bleu, en 10 secondes"


def test_grok_caption_parsing_strips_hashtags_from_caption():
    async def post(url, body):
        assert url.endswith("/chat/completions")
        return {"choices": [{"message": {"content": 'Voilà {"caption":"Le ciel #bleu expliqué","hashtags":["Ciel","#bleu ciel"]}'}}]}

    out = asyncio.run(grok_caption({"subject": "ciel", "agent": "videos", "script": "x"}, None, "u", "k", "m", post=post))
    assert out["caption"] == "Le ciel  expliqué".replace("  ", " ") or out["caption"].startswith("Le ciel")
    assert "#" not in out["caption"] and out["hashtags"] == ["#ciel", "#bleuciel"]


class _FakeTikTok:
    def __init__(self):
        self.body = None

    async def creator_info(self, token):
        return {"data": {"privacy_level_options": ["SELF_ONLY"]}, "error": {"code": "ok"}}

    async def init_direct(self, token, body):
        self.body = body
        return {"data": {}, "error": {"code": "unaudited_client_can_only_post_to_private_accounts", "message": "m", "log_id": "L"}, "_http_status": 403}


def _publish(monkeypatch, vid, payload, tmp_path):
    folder = tmp_path / "videos" / vid
    folder.mkdir(parents=True)
    (folder / "video.mp4").write_bytes(b"0" * 4096)
    monkeypatch.setattr(main, "DATA", tmp_path)
    fake = _FakeTikTok()

    async def token():
        return "tok"

    monkeypatch.setattr(main, "_valid_token", token)
    monkeypatch.setattr(main, "_client", lambda: fake)
    response = _client().post(f"/api/videos/{vid}/publish", json=payload)
    return response, fake


def test_publish_sends_caption_and_hashtags_as_title_and_persists(monkeypatch, tmp_path):
    vid = _video()
    response, fake = _publish(monkeypatch, vid, {"mode": "direct", "privacy": "SELF_ONLY", "caption": "Mon texte", "hashtags": ["#Ciel", "bleu", "#ciel"]}, tmp_path)
    assert fake.body["post_info"]["title"] == "Mon texte #ciel #bleu"
    assert fake.body["post_info"]["privacy_level"] == "SELF_ONLY"
    assert response.status_code == 400 and "unaudited_client_can_only_post_to_private_accounts" in response.json()["detail"]
    row = get_video(vid)
    assert row["publish_caption"] == "Mon texte" and row["publish_hashtags"] == ["#ciel", "#bleu"]


def test_publish_without_body_uses_saved_draft_and_refuses_over_limit(monkeypatch, tmp_path):
    vid = _video()
    client = _client()
    client.put(f"/api/videos/{vid}/publish-draft", json={"caption": "Texte enregistré", "hashtags": ["#a"]})
    response, fake = _publish(monkeypatch, vid, {"mode": "direct", "privacy": "SELF_ONLY"}, tmp_path)
    assert fake.body["post_info"]["title"] == "Texte enregistré #a"

    vid2 = _video()
    response, fake = _publish(monkeypatch, vid2, {"mode": "direct", "privacy": "SELF_ONLY", "caption": "x" * 2190, "hashtags": ["#abcdefghij"]}, tmp_path)
    assert response.status_code == 400 and "trop longs" in response.json()["detail"] and fake.body is None


def test_studio_has_caption_editor():
    html = TestClient(main.app).get("/studio").text
    for needle in ('id="pub-caption"', 'id="pub-tags"', 'id="pub-suggest"', 'id="pub-count"', 'id="pub-tag-input"'):
        assert needle in html
    js = TestClient(main.app).get("/static/app.js").text
    assert "TITLE_LIMIT = 2200" in js and "publish-draft" in js

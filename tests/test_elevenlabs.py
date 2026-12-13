import asyncio

from app.config import elevenlabs_keys
from app.elevenlabs import (
    ELEVENLABS_VOICE_ID,
    classify_failure,
    ensure_library_voice,
    speak_with_failover,
    voice_note,
)


def test_key_order(monkeypatch):
    monkeypatch.setenv("ELEVENLABS_API_KEY", "one")
    monkeypatch.setenv("ELEVENLABS_API_KEYS", "two, one, three")
    assert elevenlabs_keys() == ["one", "two", "three"]


def test_list_alone(monkeypatch):
    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.setenv("ELEVENLABS_API_KEYS", "alpha, beta")
    assert elevenlabs_keys() == ["alpha", "beta"]


def test_stops_after_first_success():
    calls = []

    async def speak(key):
        calls.append(key)
        if key == "a":
            return False, "quota"
        if key == "b":
            return True, None
        return True, None

    index, skipped = asyncio.run(speak_with_failover(["a", "b", "c"], speak))
    assert index == 2
    assert calls == ["a", "b"]
    assert skipped == [(1, "quota")]
    note = voice_note(index, skipped)
    assert "compte 2" in note
    assert "quota épuisé" in note


def test_invalid_then_success_and_rate_limit_class():
    assert classify_failure(429, "") == "rate"
    assert classify_failure(401, {"detail": {"status": "invalid_api_key"}}) == "invalid"
    assert classify_failure(401, "quota_exceeded") == "quota"
    calls = []

    async def speak(key):
        calls.append(key)
        if key == "bad":
            return False, "invalid"
        return True, None

    index, skipped = asyncio.run(speak_with_failover(["bad", "good"], speak))
    assert (index, skipped, calls) == (2, [(1, "invalid")], ["bad", "good"])


def test_other_error_does_not_try_the_next_account():
    calls = []

    async def speak(key):
        calls.append(key)
        return False, "other"

    try:
        asyncio.run(speak_with_failover(["a", "b"], speak))
    except RuntimeError as exc:
        assert "compte 1" in str(exc)
    else:
        raise AssertionError("le second compte n'aurait pas dû être appelé")
    assert calls == ["a"]


def test_voice_is_added_only_when_missing():
    posts = []

    async def ready(method, path, key, json=None, params=None):
        return 200, {"voice_id": ELEVENLABS_VOICE_ID}, None

    assert asyncio.run(ensure_library_voice("k", ready)) == "ready"

    async def missing(method, path, key, json=None, params=None):
        if method == "GET" and path == f"/v1/voices/{ELEVENLABS_VOICE_ID}":
            return 404, {"detail": "not found"}, None
        if "shared-voices" in path:
            return 200, {"voices": [{
                "voice_id": ELEVENLABS_VOICE_ID,
                "public_owner_id": "owner",
                "name": "Adrian Laurent",
            }]}, None
        posts.append(path)
        return 200, {"voice_id": ELEVENLABS_VOICE_ID}, None

    assert asyncio.run(ensure_library_voice("k", missing)) == "added"
    assert posts == [f"/v1/voices/add/owner/{ELEVENLABS_VOICE_ID}"]


def test_public_pages_need_no_password():
    from fastapi.testclient import TestClient
    from app.main import app

    client = TestClient(app)
    home = client.get("/")
    terms = client.get("/terms")
    privacy = client.get("/privacy")
    studio = client.get("/studio")
    assert home.status_code == terms.status_code == privacy.status_code == studio.status_code == 200
    assert "MedIA" in home.text
    assert "Conditions d'utilisation" in terms.text and "Terms of service" in terms.text
    assert "Politique de confidentialité" in privacy.text and "Privacy policy" in privacy.text
    assert client.get("/api/config").status_code == 401

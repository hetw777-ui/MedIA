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

    assert asyncio.run(ensure_library_voice("k", ready)) == ("ready", "")

    seen = {}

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
        seen["json"] = json
        return 200, {"voice_id": ELEVENLABS_VOICE_ID}, None

    assert asyncio.run(ensure_library_voice("k", missing)) == ("added", "")
    assert posts == [f"/v1/voices/add/owner/{ELEVENLABS_VOICE_ID}"]
    assert seen["json"]["new_name"] == "Adrian Laurent - Documentary Narrator"


def test_tts_is_tried_before_adding_and_refusal_is_explicit(monkeypatch):
    from app.elevenlabs import VoiceRefused, synthesize_elevenlabs

    monkeypatch.setenv("ELEVENLABS_API_KEY", "secret-key")
    monkeypatch.delenv("ELEVENLABS_API_KEYS", raising=False)
    calls = []

    async def fake_http(method, path, key, json_body=None, params=None, json=None):
        calls.append((method, path))
        payload = json if json is not None else json_body
        if method == "GET" and path.endswith(ELEVENLABS_VOICE_ID):
            return 400, {"detail": {"status": "voice_not_found", "message": "voice not found"}}, None
        if path.startswith("/v1/text-to-speech") and payload and payload.get("text") == "direct":
            return 200, {}, b"ID3audio"
        if path.startswith("/v1/text-to-speech"):
            return 400, {"detail": {"message": "voice_not_found"}}, None
        if "shared-voices" in path:
            return 200, {"voices": [{
                "voice_id": ELEVENLABS_VOICE_ID,
                "public_owner_id": "owner",
                "name": "Adrian Laurent - Documentary Narrator",
            }]}, None
        return 403, {"detail": {"message": "library voices are not available on this plan"}}, None

    monkeypatch.setattr("app.elevenlabs._http", fake_http)
    audio, index, _skipped = asyncio.run(synthesize_elevenlabs("direct"))
    assert audio == b"ID3audio" and index == 1
    assert not any(path.startswith("/v1/voices/add") for _, path in calls)

    calls.clear()

    async def refuse(method, path, key, json_body=None, params=None, json=None):
        if method == "GET" and path.endswith(ELEVENLABS_VOICE_ID):
            return 400, {"detail": "voice_not_found"}, None
        if path.startswith("/v1/text-to-speech"):
            return 400, {"detail": {"message": "voice_not_found"}}, None
        if "shared-voices" in path:
            return 200, {"voices": [{
                "voice_id": ELEVENLABS_VOICE_ID,
                "public_owner_id": "owner",
                "name": "Adrian Laurent",
            }]}, None
        return 403, {"detail": {"message": "library voices are not available on this plan"}}, None

    monkeypatch.setattr("app.elevenlabs._http", refuse)
    try:
        asyncio.run(synthesize_elevenlabs("bonjour"))
    except VoiceRefused as exc:
        assert "library voices are not available on this plan" in str(exc)
    else:
        raise AssertionError("le refus ElevenLabs doit remonter tel quel")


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


PLAN_MESSAGE = "Free users cannot use library voices via the API. Please upgrade your subscription to use this voice."


def test_402_is_a_plan_refusal_not_a_quota():
    body = {"detail": {"status": "payment_required", "message": PLAN_MESSAGE}}
    assert classify_failure(402, body) == "plan"
    assert classify_failure(402, "x") == "plan"
    assert classify_failure(401, {"detail": {"status": "quota_exceeded"}}) == "quota"
    assert classify_failure(402, {"detail": {"status": "quota_exceeded"}}) == "quota"


def test_plan_refusal_on_tts_surfaces_exact_message_even_when_voice_is_in_account(monkeypatch):
    from app.elevenlabs import LAST_TTS_FAILURE, VoiceRefused, synthesize_elevenlabs

    monkeypatch.setenv("ELEVENLABS_API_KEY", "secret-key")
    monkeypatch.delenv("ELEVENLABS_API_KEYS", raising=False)
    LAST_TTS_FAILURE.clear()

    async def fake_http(method, path, key, json_body=None, params=None, json=None):
        if method == "GET" and path.endswith(ELEVENLABS_VOICE_ID):
            return 200, {"voice_id": ELEVENLABS_VOICE_ID}, None
        if path.startswith("/v1/text-to-speech"):
            return 402, {"detail": {"status": "payment_required", "message": PLAN_MESSAGE}}, None
        raise AssertionError(path)

    monkeypatch.setattr("app.elevenlabs._http", fake_http)
    try:
        asyncio.run(synthesize_elevenlabs("bonjour"))
    except VoiceRefused as exc:
        assert PLAN_MESSAGE in str(exc)
        assert "secret-key" not in str(exc)
    else:
        raise AssertionError("le refus 402 doit remonter avec le message ElevenLabs")
    assert LAST_TTS_FAILURE[1] == ("plan", PLAN_MESSAGE)


def test_plan_refusal_is_not_swallowed_by_tts_fallback(monkeypatch, tmp_path):
    import app.tts as tts

    monkeypatch.setenv("ELEVENLABS_API_KEY", "secret-key")
    monkeypatch.delenv("ELEVENLABS_API_KEYS", raising=False)

    async def fake_http(method, path, key, json_body=None, params=None, json=None):
        if method == "GET":
            return 200, {"voice_id": ELEVENLABS_VOICE_ID}, None
        return 402, {"detail": {"status": "payment_required", "message": PLAN_MESSAGE}}, None

    monkeypatch.setattr("app.elevenlabs._http", fake_http)
    try:
        asyncio.run(tts.synthesize("bonjour", tmp_path / "v.wav"))
    except Exception as exc:
        assert PLAN_MESSAGE in str(exc)
    else:
        raise AssertionError("aucun repli silencieux sur espeak quand ElevenLabs refuse la voix")


def test_second_account_is_used_after_plan_refusal(monkeypatch):
    from app.elevenlabs import LAST_TTS_FAILURE, synthesize_elevenlabs

    monkeypatch.delenv("ELEVENLABS_API_KEY", raising=False)
    monkeypatch.setenv("ELEVENLABS_API_KEYS", "free,paid")
    LAST_TTS_FAILURE.clear()

    async def fake_http(method, path, key, json_body=None, params=None, json=None):
        if method == "GET":
            return 200, {}, None
        if key == "free":
            return 402, {"detail": {"message": PLAN_MESSAGE}}, None
        return 200, {}, b"ID3ok"

    monkeypatch.setattr("app.elevenlabs._http", fake_http)
    audio, index, skipped = asyncio.run(synthesize_elevenlabs("bonjour"))
    assert (audio, index, skipped) == (b"ID3ok", 2, [(1, "plan")])


def test_card_shows_recorded_refusal(monkeypatch):
    from app.elevenlabs import LAST_TTS_FAILURE, list_account_credits

    monkeypatch.setenv("ELEVENLABS_API_KEY", "secret-key")
    monkeypatch.delenv("ELEVENLABS_API_KEYS", raising=False)
    LAST_TTS_FAILURE.clear()
    LAST_TTS_FAILURE[1] = ("plan", PLAN_MESSAGE)

    async def fake_http(method, path, key, json_body=None, params=None, json=None):
        if path == "/v1/user/subscription":
            return 200, {"character_count": 0, "character_limit": 10000, "tier": "free"}, None
        return 200, {"voice_id": ELEVENLABS_VOICE_ID}, None

    monkeypatch.setattr("app.elevenlabs._http", fake_http)
    rows = asyncio.run(list_account_credits())
    assert rows[0]["voice"] == "plan" and rows[0]["detail"] == PLAN_MESSAGE
    LAST_TTS_FAILURE.clear()
    rows = asyncio.run(list_account_credits())
    assert rows[0]["voice"] == "ready" and "402" in rows[0]["detail"]

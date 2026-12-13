from app.tiktok import chunk_plan, direct_init_body, inbox_init_body, resolve_privacy


def test_unaudited_forces_private():
    privacy, warning = resolve_privacy("PUBLIC_TO_EVERYONE", ["PUBLIC_TO_EVERYONE", "SELF_ONLY"], audited=False)
    assert privacy == "SELF_ONLY"
    assert "privé" in warning.lower() or "SELF_ONLY" in warning


def test_audited_keeps_public_when_allowed():
    privacy, warning = resolve_privacy("PUBLIC_TO_EVERYONE", ["PUBLIC_TO_EVERYONE", "SELF_ONLY"], audited=True)
    assert privacy == "PUBLIC_TO_EVERYONE"
    assert warning is None


def test_payloads():
    body = direct_init_body(1000, "légende", "SELF_ONLY", True, False, False)
    assert body["post_info"]["privacy_level"] == "SELF_ONLY"
    assert body["source_info"]["source"] == "FILE_UPLOAD"
    assert body["source_info"]["total_chunk_count"] == 1
    inbox = inbox_init_body(1000)
    assert "post_info" not in inbox
    chunk, count = chunk_plan(70 * 1024 * 1024)
    assert count > 1
    assert chunk == 10 * 1024 * 1024


def test_invalid_client_message_is_explicit_and_has_no_secret():
    from app.tiktok import token_error_message

    text = token_error_message({"error": "invalid_client", "error_description": "Client key or secret is incorrect."}, "sbawjvzbujm0zojyoy")
    assert "invalid_client" in text and "Sandbox" in text and "sbawjvzbujm0zojyoy" in text
    assert "expiré" in token_error_message({"error": "invalid_grant"})
    assert "boom" in token_error_message({"error": "other", "error_description": "boom"})


def test_callback_reports_token_error_to_the_studio(monkeypatch):
    from fastapi.testclient import TestClient
    import app.main as main

    class Fake:
        async def exchange_code(self, code, redirect_uri, verifier):
            return {"error": "invalid_client", "error_description": "Client key or secret is incorrect."}

    monkeypatch.setattr(main, "_client", lambda: Fake())
    monkeypatch.setattr(main, "pop_oauth_state", lambda state: "verifier")
    response = TestClient(main.app).get("/api/tiktok/callback?code=abc&state=s", follow_redirects=False)
    assert response.status_code in (302, 307)
    location = response.headers["location"]
    assert "erreur=jeton" in location and "invalid_client" in location and "abc" not in location


def test_chunk_count_is_floor_per_tiktok_docs():
    from app.tiktok import chunk_plan

    mb = 1024 * 1024
    assert chunk_plan(3 * mb) == (3 * mb, 1)
    assert chunk_plan(71 * mb) == (10 * mb, 7)


def test_init_uses_file_upload():
    body = direct_init_body(1000, "c", "SELF_ONLY", True, True, True)
    assert body["source_info"]["source"] == "FILE_UPLOAD"
    assert body["post_info"]["privacy_level"] == "SELF_ONLY"


def test_403_codes_are_explained_with_tiktok_details():
    from app.tiktok import explain_tiktok_error, tiktok_error_parts

    payload = {"error": {"code": "unaudited_client_can_only_post_to_private_accounts", "message": "Please review our integration guidelines", "log_id": "LOG123"}}
    text = explain_tiktok_error(payload)
    assert "Compte privé" in text and "log_id LOG123" in text and "integration guidelines" in text
    assert tiktok_error_parts(payload) == ("unaudited_client_can_only_post_to_private_accounts", "Please review our integration guidelines", "LOG123")
    for code, word in [("url_ownership_unverified", "FILE_UPLOAD"), ("scope_not_authorized", "video.publish"), ("spam_risk_too_many_posts", "Réessayez")]:
        assert word in explain_tiktok_error({"error": {"code": code}})
    assert explain_tiktok_error({"error": {"code": "ok", "message": ""}}) == ""


def test_publish_init_403_returns_tiktok_code(monkeypatch, tmp_path):
    import asyncio
    from fastapi import HTTPException
    import app.main as main

    video = tmp_path / "videos" / "abc"
    video.mkdir(parents=True)
    (video / "video.mp4").write_bytes(b"0" * 2048)
    monkeypatch.setattr(main, "DATA", tmp_path)
    monkeypatch.setattr(main, "get_video", lambda vid: {"caption": "c", "hashtags": []})

    class Fake:
        async def creator_info(self, token):
            return {"data": {"privacy_level_options": ["SELF_ONLY"]}, "error": {"code": "ok"}}

        async def init_direct(self, token, body):
            assert body["source_info"]["source"] == "FILE_UPLOAD"
            return {"data": {}, "error": {"code": "unaudited_client_can_only_post_to_private_accounts", "message": "m", "log_id": "L9"}, "_http_status": 403}

    async def token():
        return "tok"

    monkeypatch.setattr(main, "_valid_token", token)
    monkeypatch.setattr(main, "_client", lambda: Fake())

    class Req:
        async def json(self):
            return {"mode": "direct", "privacy": "SELF_ONLY"}

    try:
        asyncio.run(main.publish("abc", Req()))
    except HTTPException as exc:
        assert exc.status_code == 400
        assert "unaudited_client_can_only_post_to_private_accounts" in exc.detail and "L9" in exc.detail
    else:
        raise AssertionError("le refus TikTok doit remonter")

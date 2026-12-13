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

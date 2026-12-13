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

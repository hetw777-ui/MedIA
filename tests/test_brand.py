from fastapi.testclient import TestClient

from app.main import app


def test_pages_share_media_title_and_icon():
    client = TestClient(app)
    for path in ("/", "/studio", "/terms", "/privacy"):
        html = client.get(path).text
        assert "<title>MedIA</title>" in html
        assert 'rel="icon"' in html
        assert "apple-touch-icon" in html
        assert "site.webmanifest" in html
        assert "favicon-32.png" in html
        assert "favicon-16.png" in html
    icon = client.get("/favicon.ico")
    assert icon.status_code == 200
    assert icon.headers["content-type"].startswith("image/")
    assert icon.content[:4] == b"\x00\x00\x01\x00"
    png = client.get("/static/apple-touch-icon.png")
    assert png.status_code == 200
    assert png.headers["content-type"].startswith("image/png")


def test_skill_display_names_are_renamed_but_ids_stay(tmp_path, monkeypatch):
    import app.db as db

    monkeypatch.setattr(db, "DATA", tmp_path, raising=False)
    db.init_db()
    from app.main import SEED
    db.seed_skills(SEED)
    with db.connect() as conn:
        conn.execute("UPDATE skills SET name = 'TikTok Ego OpenAI' WHERE id = 'tiktok-ego-openai'")
        conn.execute("UPDATE skills SET name = 'TikTok Ego Dimensions' WHERE id = 'tiktok-ego-dimensions'")
    db.rename_builtin_skills()
    names = {row["id"]: row["name"] for row in db.list_skills()}
    assert names["tiktok-ego-openai"] == "Documentaire HD"
    assert names["tiktok-ego-dimensions"] == "Croquis Stickman"
    assert "8-bit" in names["tiktok-8-bit-video"]


def test_steve_removed_from_stickman_skill(tmp_path, monkeypatch):
    import app.db as db
    from pathlib import Path

    text = Path("skills/tiktok-ego-dimensions.md").read_text(encoding="utf-8")
    assert "steve" not in text.lower()
    db.init_db()
    with db.connect() as conn:
        conn.execute("DELETE FROM skills WHERE id = 'x'")
        conn.execute(
            "INSERT INTO skills (id, agent, style, name, description, body, builtin, updated_at) VALUES ('x','videos','dimensions','n','',?,1,0)",
            ("stickman expressif façon « Steve », Le Stickman (façon « Steve »), un stickman (type « Steve ») et",),
        )
    db.clean_skill_texts()
    assert "steve" not in db.get_skill("x")["body"].lower()

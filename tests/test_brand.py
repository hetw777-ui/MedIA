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

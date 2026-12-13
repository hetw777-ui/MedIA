from fastapi.testclient import TestClient

from app.config import STATIC_DIR
from app.main import app

TOKEN = "RcpnPxEwDyASGi8EHCaui1YJTnRqCzNm"
BODY = f"tiktok-developers-site-verification={TOKEN}".encode()
PATH = f"/tiktok{TOKEN}.txt"


def test_tiktok_verification_is_public_plain_text():
    response = TestClient(app).get(PATH)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain")
    assert response.content == BODY
    assert not response.content.endswith(b"\n")


def test_verification_folder_serves_other_tiktok_txt_only():
    folder = STATIC_DIR / "verification"
    extra = folder / "tiktokExtraToken.txt"
    extra.write_bytes(b"tiktok-developers-site-verification=ExtraToken")
    try:
        client = TestClient(app)
        served = client.get("/tiktokExtraToken.txt")
        assert served.status_code == 200
        assert served.content == b"tiktok-developers-site-verification=ExtraToken"
        assert client.get("/tiktoknope.html").status_code == 404
        assert client.get("/secret.txt").status_code == 404
        assert client.get("/tiktok..txt").status_code == 404
        assert client.get("/health").status_code == 200
    finally:
        extra.unlink()

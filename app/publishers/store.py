"""Stockage serveur des connexions YouTube / Meta, états OAuth, suivi des publications, URL signées.

Les jetons sont chiffrés au repos (flux SHA-256 + HMAC, bibliothèque standard uniquement).
La clé vient de SOCIAL_TOKEN_SECRET, sinon du secret de session : si elle change, les comptes
apparaissent simplement déconnectés.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
import uuid

from app.config import env, session_secret
from app.db import connect

_lock = threading.Lock()
_ready = False


def _key() -> bytes:
    raw = env("SOCIAL_TOKEN_SECRET") or session_secret()
    return hashlib.sha256(("media-social|" + raw).encode()).digest()


def _stream(key: bytes, nonce: bytes, size: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < size:
        out += hashlib.sha256(key + nonce + counter.to_bytes(8, "big")).digest()
        counter += 1
    return bytes(out[:size])


def encrypt(data: dict) -> str:
    key = _key()
    plain = json.dumps(data, ensure_ascii=False).encode()
    nonce = os.urandom(16)
    cipher = bytes(a ^ b for a, b in zip(plain, _stream(key, nonce, len(plain))))
    mac = hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:16]
    return "v1." + base64.urlsafe_b64encode(nonce + mac + cipher).decode()


def decrypt(blob: str | None) -> dict | None:
    if not blob or not blob.startswith("v1."):
        return None
    try:
        raw = base64.urlsafe_b64decode(blob[3:].encode())
    except Exception:
        return None
    nonce, mac, cipher = raw[:16], raw[16:32], raw[32:]
    key = _key()
    if not hmac.compare_digest(mac, hmac.new(key, nonce + cipher, hashlib.sha256).digest()[:16]):
        return None
    plain = bytes(a ^ b for a, b in zip(cipher, _stream(key, nonce, len(cipher))))
    try:
        return json.loads(plain.decode())
    except Exception:
        return None


def _ensure() -> None:
    global _ready
    if _ready:
        return
    with _lock, connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS social_accounts (
                platform TEXT PRIMARY KEY,
                blob TEXT NOT NULL,
                updated_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS social_states (
                state TEXT PRIMARY KEY,
                platform TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS social_publishes (
                id TEXT PRIMARY KEY,
                video_id TEXT NOT NULL,
                platform TEXT NOT NULL,
                status TEXT NOT NULL,
                label TEXT DEFAULT '',
                detail TEXT DEFAULT '',
                url TEXT DEFAULT '',
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            );
            """
        )
    _ready = True


def reset_for_tests() -> None:
    global _ready
    _ready = False


def save_account(platform: str, data: dict) -> None:
    _ensure()
    with _lock, connect() as conn:
        conn.execute(
            "INSERT INTO social_accounts (platform, blob, updated_at) VALUES (?,?,?) "
            "ON CONFLICT(platform) DO UPDATE SET blob = excluded.blob, updated_at = excluded.updated_at",
            (platform, encrypt(data), time.time()),
        )


def get_account(platform: str) -> dict | None:
    _ensure()
    with connect() as conn:
        row = conn.execute("SELECT blob FROM social_accounts WHERE platform = ?", (platform,)).fetchone()
    return decrypt(row["blob"]) if row else None


def clear_account(platform: str) -> None:
    _ensure()
    with _lock, connect() as conn:
        conn.execute("DELETE FROM social_accounts WHERE platform = ?", (platform,))


def new_state(platform: str) -> str:
    _ensure()
    state = secrets.token_urlsafe(24)
    with _lock, connect() as conn:
        conn.execute("DELETE FROM social_states WHERE created_at < ?", (time.time() - 900,))
        conn.execute("INSERT INTO social_states (state, platform, created_at) VALUES (?,?,?)", (state, platform, time.time()))
    return state


def pop_state(state: str, platform: str) -> bool:
    _ensure()
    if not state:
        return False
    with _lock, connect() as conn:
        row = conn.execute(
            "SELECT platform, created_at FROM social_states WHERE state = ?", (state,)
        ).fetchone()
        conn.execute("DELETE FROM social_states WHERE state = ?", (state,))
    return bool(row and row["platform"] == platform and row["created_at"] > time.time() - 900)


def create_publish(video_id: str, platform: str, label: str = "En file d'attente") -> str:
    _ensure()
    row_id = uuid.uuid4().hex[:12]
    now = time.time()
    with _lock, connect() as conn:
        conn.execute(
            "INSERT INTO social_publishes (id, video_id, platform, status, label, detail, url, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (row_id, video_id, platform, "PENDING", label, "", "", now, now),
        )
    return row_id


def update_publish(row_id: str, status: str, label: str, detail: str = "", url: str = "") -> None:
    _ensure()
    with _lock, connect() as conn:
        conn.execute(
            "UPDATE social_publishes SET status = ?, label = ?, detail = ?, url = ?, updated_at = ? WHERE id = ?",
            (status, label, detail[:1500], url, time.time(), row_id),
        )


def get_publish(row_id: str) -> dict | None:
    _ensure()
    with connect() as conn:
        row = conn.execute("SELECT * FROM social_publishes WHERE id = ?", (row_id,)).fetchone()
    return dict(row) if row else None


# --- URL signées et temporaires pour qu'Instagram récupère la vidéo -------------------------------

def sign_media(video_id: str, expires_at: int) -> str:
    payload = f"{video_id}.{expires_at}".encode()
    return hmac.new(_key(), b"media|" + payload, hashlib.sha256).hexdigest()[:40]


def signed_media_path(video_id: str, ttl: int = 7200) -> str:
    exp = int(time.time()) + ttl
    return f"/api/media/{video_id}.mp4?exp={exp}&sig={sign_media(video_id, exp)}"


def media_signature_ok(video_id: str, exp: str, sig: str) -> bool:
    try:
        expires_at = int(exp)
    except (TypeError, ValueError):
        return False
    if expires_at < time.time():
        return False
    return hmac.compare_digest(sign_media(video_id, expires_at), str(sig or ""))

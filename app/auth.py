import hashlib
import hmac
import time

from fastapi import Request

from app.config import app_password, session_secret

COOKIE = "studio_session"
MAX_AGE = 60 * 60 * 24 * 30


def _sign(payload: str) -> str:
    return hmac.new(session_secret().encode(), payload.encode(), hashlib.sha256).hexdigest()


def make_session() -> str:
    payload = f"v1.{int(time.time()) + MAX_AGE}"
    return f"{payload}.{_sign(payload)}"


def session_ok(value: str | None) -> bool:
    if not value or app_password() is None:
        return False
    parts = value.split(".")
    if len(parts) != 3:
        return False
    payload = ".".join(parts[:2])
    if not hmac.compare_digest(_sign(payload), parts[2]):
        return False
    try:
        exp = int(parts[1])
    except ValueError:
        return False
    return exp > time.time()


def password_ok(guess: str) -> bool:
    expected = app_password()
    if expected is None or not guess:
        return False
    return hmac.compare_digest(expected.encode(), guess.encode())


def request_ok(request: Request) -> bool:
    return session_ok(request.cookies.get(COOKIE))

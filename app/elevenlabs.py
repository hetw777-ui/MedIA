"""Comptes ElevenLabs : première clé, puis la suivante si elle est inutilisable.

Une génération qui a renvoyé de l'audio n'est jamais relancée.
Les clés ne sortent pas de ce module : l'interface ne voit que l'index du compte.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable

import httpx

from app.config import ELEVENLABS_MODEL, ELEVENLABS_VOICE_ID, elevenlabs_keys

log = logging.getLogger("studio.elevenlabs")

API = "https://api.elevenlabs.io"
ADRIAN_NAME = "Adrian Laurent"
FAILOVER = {"invalid", "quota", "rate"}

Request = Callable[..., Awaitable[tuple[int, Any, bytes | None]]]


def classify_failure(status: int, body: Any) -> str:
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    low = text.lower()
    if status == 429 or "rate limit" in low or "too_many_concurrent" in low or "system_busy" in low:
        return "rate"
    if status == 402 or "quota_exceeded" in low or "exceeds your quota" in low or "quota exceeded" in low:
        return "quota"
    if status == 401 or "invalid_api_key" in low or "invalid api key" in low:
        return "invalid"
    return "other"


def should_failover(kind: str) -> bool:
    return kind in FAILOVER


def voice_note(index: int, skipped: list[tuple[int, str]]) -> str:
    labels = {
        "invalid": "clé refusée",
        "quota": "quota épuisé",
        "rate": "trop de requêtes",
        "missing": "voix indisponible sur ce compte",
    }
    note = f"ElevenLabs, compte {index}, une seule génération, voix Adrian Laurent."
    if skipped:
        detail = ", ".join(f"compte {i} ({labels.get(kind, kind)})" for i, kind in skipped)
        note += f" Comptes passés avant : {detail}."
    return note


async def speak_with_failover(keys: list[str], speak: Callable[[str], Awaitable[tuple[bool, str | None]]]) -> tuple[int, list[tuple[int, str]]]:
    """Appelle `speak` compte par compte. S'arrête au premier succès.

    `speak` renvoie (succès, motif). Un succès ne rappelle aucun compte suivant.
    """
    skipped: list[tuple[int, str]] = []
    last = "other"
    for index, key in enumerate(keys, start=1):
        ok, kind = await speak(key)
        if ok:
            return index, skipped
        last = kind or "other"
        if should_failover(last) or last == "missing":
            skipped.append((index, last))
            continue
        raise RuntimeError(f"ElevenLabs, compte {index} : {last}")
    raise RuntimeError("Aucun compte ElevenLabs disponible (" + ", ".join(k for _, k in skipped) + ").")


def _owner_id(voice: dict) -> str:
    return str(voice.get("public_owner_id") or voice.get("public_user_id") or "")


async def ensure_library_voice(key: str, request: Request, voice_id: str = ELEVENLABS_VOICE_ID) -> str:
    """ready, added, missing, ou un motif de bascule (invalid, quota, rate)."""
    status, body, _audio = await request("GET", f"/v1/voices/{voice_id}", key)
    if status == 200:
        return "ready"
    kind = classify_failure(status, body)
    if should_failover(kind):
        return kind
    status, body, _audio = await request(
        "GET", "/v1/shared-voices", key, params={"search": ADRIAN_NAME, "page_size": 30},
    )
    kind = classify_failure(status, body)
    if status >= 300 and should_failover(kind):
        return kind
    voices = body.get("voices") if isinstance(body, dict) else None
    exact = next((voice for voice in voices or [] if voice.get("voice_id") == voice_id), None)
    named = next((voice for voice in voices or [] if str(voice.get("name") or "").lower() == ADRIAN_NAME.lower()), None)
    match = exact or named
    if not match or not _owner_id(match):
        return "missing"
    status, body, _audio = await request(
        "POST",
        f"/v1/voices/add/{_owner_id(match)}/{match.get('voice_id')}",
        key,
        json={"new_name": ADRIAN_NAME},
    )
    if status < 300:
        return "added"
    low = json.dumps(body, ensure_ascii=False).lower()
    if "already" in low or "exists" in low:
        return "ready"
    kind = classify_failure(status, body)
    if should_failover(kind):
        return kind
    return "missing"


async def _http(method: str, path: str, key: str, json_body: dict | None = None, params: dict | None = None) -> tuple[int, Any, bytes | None]:
    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.request(
            method, API + path, headers={"xi-api-key": key}, json=json_body, params=params,
        )
    if "audio" in response.headers.get("content-type", "") or path.startswith("/v1/text-to-speech"):
        try:
            body: Any = response.json() if response.status_code >= 300 else {}
        except Exception:
            body = response.text[:300]
        return response.status_code, body, response.content if response.status_code < 300 else None
    try:
        return response.status_code, response.json(), None
    except Exception:
        return response.status_code, response.text[:300], None


async def synthesize_elevenlabs(text: str) -> tuple[bytes, int, list[tuple[int, str]]]:
    keys = elevenlabs_keys()
    if not keys:
        raise RuntimeError("aucune clé")

    async def speak(key: str) -> tuple[bool, str | None]:
        state = await ensure_library_voice(key, _http)
        if state in FAILOVER or state == "missing":
            return False, state
        status, body, audio = await _http(
            "POST",
            f"/v1/text-to-speech/{ELEVENLABS_VOICE_ID}",
            key,
            json_body={
                "text": text,
                "model_id": ELEVENLABS_MODEL,
                "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "style": 0.05, "use_speaker_boost": True},
            },
        )
        if status < 300 and audio:
            speak.audio = audio  # type: ignore[attr-defined]
            return True, None
        return False, classify_failure(status, body)

    speak.audio = b""  # type: ignore[attr-defined]
    index, skipped = await speak_with_failover(keys, speak)
    audio = getattr(speak, "audio", b"")
    if not audio:
        raise RuntimeError("génération vide")
    return audio, index, skipped


async def list_account_credits() -> list[dict]:
    rows = []
    for index, key in enumerate(elevenlabs_keys(), start=1):
        status, body, _audio = await _http("GET", "/v1/user/subscription", key)
        row: dict[str, Any] = {"index": index, "voice": None, "remaining_characters": None, "character_limit": None, "tier": None, "detail": ""}
        if status >= 300:
            row["detail"] = {
                "invalid": "Clé refusée.",
                "quota": "Quota épuisé.",
                "rate": "Trop de requêtes.",
            }.get(classify_failure(status, body), "Crédits illisibles pour le moment.")
            rows.append(row)
            continue
        used = body.get("character_count") if isinstance(body, dict) else None
        limit = body.get("character_limit") if isinstance(body, dict) else None
        row["tier"] = body.get("tier") if isinstance(body, dict) else None
        row["character_limit"] = limit if isinstance(limit, int) else None
        if isinstance(used, int) and isinstance(limit, int):
            row["remaining_characters"] = max(0, limit - used)
        try:
            row["voice"] = await ensure_library_voice(key, _http)
        except Exception:
            log.info("voix compte %s non vérifiée", index)
            row["voice"] = "unknown"
        rows.append(row)
    return rows

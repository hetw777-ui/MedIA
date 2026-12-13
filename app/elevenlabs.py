"""Comptes ElevenLabs : première clé, puis la suivante si elle est inutilisable.

Une génération qui a renvoyé de l'audio n'est jamais relancée.
Les clés ne sortent pas de ce module : l'interface ne voit que l'index du compte.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Awaitable, Callable

import httpx

from app.config import ELEVENLABS_MODEL, ELEVENLABS_VOICE_ID, elevenlabs_keys, env

log = logging.getLogger("studio.elevenlabs")

API = "https://api.elevenlabs.io"
ADRIAN_NAME = "Adrian Laurent"
ADRIAN_LIBRARY_NAME = "Adrian Laurent - Documentary Narrator"
FAILOVER = {"invalid", "quota", "rate", "plan", "refused", "missing"}

# Dernier refus de synthèse par compte (index -> (motif, message ElevenLabs exact)).
# Sert à la carte Réglages : « voix présente » ne veut pas dire « voix utilisable ».
LAST_TTS_FAILURE: dict[int, tuple[str, str]] = {}


class VoiceRefused(RuntimeError):
    """ElevenLabs a répondu, mais refuse d'ajouter ou d'utiliser la voix bibliothèque."""

Request = Callable[..., Awaitable[tuple[int, Any, bytes | None]]]


def classify_failure(status: int, body: Any) -> str:
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    low = text.lower()
    if status == 429 or "rate limit" in low or "too_many_concurrent" in low or "system_busy" in low:
        return "rate"
    if "quota_exceeded" in low or "exceeds your quota" in low or "quota exceeded" in low:
        return "quota"
    if status == 402 or "payment_required" in low or "paid_plan_required" in low or "upgrade your subscription" in low:
        # 402 = offre insuffisante (ex. voix bibliothèque sur plan gratuit), pas un quota épuisé.
        return "plan"
    if status == 401 or "invalid_api_key" in low or "invalid api key" in low:
        return "invalid"
    return "other"


def should_failover(kind: str) -> bool:
    return kind in FAILOVER


def voice_note(index: int, skipped: list[tuple[int, str]]) -> str:
    labels = {
        "invalid": "clé refusée",
        "quota": "quota épuisé",
        "plan": "offre ElevenLabs insuffisante pour cette voix",
        "rate": "trop de requêtes",
        "missing": "voix introuvable dans la bibliothèque",
        "refused": "ajout de la voix refusé",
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


def api_error_message(body: Any) -> str:
    if isinstance(body, dict):
        detail = body.get("detail")
        if isinstance(detail, dict):
            message = detail.get("message") or detail.get("status")
            if message:
                return str(message)
        if isinstance(detail, str) and detail.strip():
            return detail.strip()
        if body.get("message"):
            return str(body["message"])
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    return text.replace("\n", " ")[:400]


def _voice_missing(status: int, body: Any) -> bool:
    if status in {400, 404}:
        low = api_error_message(body).lower()
        if any(token in low for token in ("voice", "not found", "not_found", "unknown", "invalid")):
            return True
        if status == 404:
            return True
    return False


async def ensure_library_voice(key: str, request: Request, voice_id: str = ELEVENLABS_VOICE_ID) -> tuple[str, str]:
    """(état, message). état : ready, added, missing, refused, invalid, quota, rate."""
    status, body, _audio = await request("GET", f"/v1/voices/{voice_id}", key)
    if status == 200:
        return "ready", ""
    kind = classify_failure(status, body)
    if kind in {"invalid", "quota", "rate", "plan"}:
        return kind, api_error_message(body)
    return await _add_shared_voice(key, request, voice_id)


async def _add_shared_voice(key: str, request: Request, voice_id: str = ELEVENLABS_VOICE_ID) -> tuple[str, str]:
    status, body, _audio = await request(
        "GET", "/v1/shared-voices", key, params={"search": ADRIAN_NAME, "page_size": 30},
    )
    kind = classify_failure(status, body)
    if status >= 300 and kind in {"invalid", "quota", "rate", "plan"}:
        return kind, api_error_message(body)
    voices = body.get("voices") if isinstance(body, dict) else None
    exact = next((voice for voice in voices or [] if voice.get("voice_id") == voice_id), None)
    named = next(
        (voice for voice in voices or [] if ADRIAN_NAME.lower() in str(voice.get("name") or "").lower()),
        None,
    )
    match = exact or named
    owner = _owner_id(match) if match else ""
    found_id = str(match.get("voice_id")) if match and match.get("voice_id") else ""
    if not owner or not found_id:
        message = "Voix Adrian Laurent introuvable dans la bibliothèque partagée."
        log.warning("voix bibliothèque: %s", message)
        return "missing", message
    status, body, _audio = await request(
        "POST",
        f"/v1/voices/add/{owner}/{found_id}",
        key,
        json={"new_name": ADRIAN_LIBRARY_NAME},
    )
    if status < 300:
        return "added", ""
    message = api_error_message(body)
    low = message.lower()
    if "already" in low or "exists" in low:
        return "ready", ""
    kind = classify_failure(status, body)
    if kind in {"invalid", "quota", "rate", "plan"}:
        return kind, message
    log.warning("ElevenLabs refuse d'ajouter la voix bibliothèque (%s): %s", status, message)
    return "refused", message


async def _http(
    method: str,
    path: str,
    key: str,
    json_body: dict | None = None,
    params: dict | None = None,
    json: dict | None = None,
) -> tuple[int, Any, bytes | None]:
    payload = json_body if json_body is not None else json
    async with httpx.AsyncClient(timeout=45) as client:
        response = await client.request(
            method, API + path, headers={"xi-api-key": key}, json=payload, params=params,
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


async def _tts(key: str, text: str) -> tuple[int, Any, bytes | None]:
    return await _http(
        "POST",
        f"/v1/text-to-speech/{ELEVENLABS_VOICE_ID}",
        key,
        json_body={
            "text": text,
            "model_id": ELEVENLABS_MODEL,
            "voice_settings": {"stability": 0.45, "similarity_boost": 0.8, "style": 0.05, "use_speaker_boost": True},
        },
    )


async def synthesize_elevenlabs(text: str) -> tuple[bytes, int, list[tuple[int, str]]]:
    keys = elevenlabs_keys()
    if not keys:
        raise RuntimeError("aucune clé")

    async def speak(key: str) -> tuple[bool, str | None]:
        number = keys.index(key) + 1

        def fail(kind: str, message: str) -> tuple[bool, str]:
            if message:
                speak.details.append(f"compte {number} : {message}")
                LAST_TTS_FAILURE[number] = (kind, message)
                log.warning("ElevenLabs compte %s refuse la synthèse (%s) : %s", number, kind, message)
            if kind in {"plan", "refused"}:
                speak.refused = True
            return False, kind

        def done(audio: bytes) -> tuple[bool, None]:
            speak.audio = audio  # type: ignore[attr-defined]
            LAST_TTS_FAILURE.pop(number, None)
            return True, None

        get_status, get_body, _audio = await _http("GET", f"/v1/voices/{ELEVENLABS_VOICE_ID}", key)
        get_kind = classify_failure(get_status, get_body)
        if get_status != 200 and get_kind in {"invalid", "quota", "rate", "plan"}:
            return fail(get_kind, api_error_message(get_body))
        if get_status != 200:
            # La voix bibliothèque répond souvent 400 tant qu'elle n'est pas dans « Mes voix »,
            # mais l'identifiant peut quand même servir à la synthèse.
            status, body, audio = await _tts(key, text)
            if status < 300 and audio:
                return done(audio)
            tts_kind = classify_failure(status, body)
            if tts_kind in {"invalid", "quota", "rate", "plan"}:
                return fail(tts_kind, api_error_message(body))
            state, detail = await _add_shared_voice(key, _http)
            if state in {"invalid", "quota", "rate", "plan", "missing", "refused"}:
                return fail(state, detail)
        status, body, audio = await _tts(key, text)
        if status < 300 and audio:
            return done(audio)
        kind = classify_failure(status, body)
        message = api_error_message(body)
        if kind in {"invalid", "quota", "rate", "plan"}:
            return fail(kind, message)
        return fail("missing" if _voice_missing(status, body) else "refused", message)

    speak.audio = b""  # type: ignore[attr-defined]
    speak.details = []  # type: ignore[attr-defined]
    speak.refused = False  # type: ignore[attr-defined]
    try:
        index, skipped = await speak_with_failover(keys, speak)
    except RuntimeError as exc:
        details = [item for item in speak.details if item]
        if speak.refused:
            raise VoiceRefused("ElevenLabs a refusé la voix bibliothèque : " + " | ".join(details)) from exc
        if details:
            raise RuntimeError(f"{exc} Message ElevenLabs : " + " | ".join(details)) from exc
        raise
    audio = getattr(speak, "audio", b"")
    if not audio:
        details = [item for item in getattr(speak, "details", []) if item]
        if details:
            raise VoiceRefused("ElevenLabs a refusé la voix bibliothèque : " + " | ".join(details))
        raise RuntimeError("génération vide")
    return audio, index, skipped


# Voix « premade » d'ElevenLabs, utilisables via l'API même en offre gratuite.
# Narrateurs masculins graves et posés, corrects en français avec eleven_multilingual_v2.
FALLBACK_VOICE_DEFAULT = "JBFqnCBsd6RMkjVDRZzb"  # George : conteur chaleureux et posé
FALLBACK_PREFERRED = ("George", "Daniel", "Brian")


def fallback_voice_id() -> str:
    return env("ELEVENLABS_FALLBACK_VOICE_ID") or FALLBACK_VOICE_DEFAULT


async def _pick_premade(key: str) -> tuple[str, str]:
    """(voice_id, nom). Variable ELEVENLABS_FALLBACK_VOICE_ID d'abord, sinon George/Daniel/Brian."""
    wanted = fallback_voice_id()
    status, body, _audio = await _http("GET", "/v1/voices", key)
    voices = body.get("voices") if isinstance(body, dict) else None
    voices = voices or []
    by_id = {str(v.get("voice_id")): v for v in voices}
    if wanted in by_id:
        return wanted, str(by_id[wanted].get("name") or wanted)
    premade = [v for v in voices if str(v.get("category") or "") == "premade"]
    for name in FALLBACK_PREFERRED:
        hit = next((v for v in premade if str(v.get("name") or "").split(" ")[0].lower() == name.lower()), None)
        if hit:
            return str(hit["voice_id"]), str(hit.get("name") or name)
    return wanted, "George" if wanted == FALLBACK_VOICE_DEFAULT else wanted


async def synthesize_premade(text: str) -> tuple[bytes, int, str]:
    """Repli après un refus d'offre (402) sur Adrian : voix ElevenLabs par défaut, même modèle.
    Adrian reste toujours essayé en premier, donc il revient seul quand l'offre est payante."""
    last = ""
    for index, key in enumerate(elevenlabs_keys(), start=1):
        voice_id, name = await _pick_premade(key)
        status, body, audio = await _http(
            "POST",
            f"/v1/text-to-speech/{voice_id}",
            key,
            json_body={
                "text": text,
                "model_id": ELEVENLABS_MODEL,
                "voice_settings": {"stability": 0.5, "similarity_boost": 0.75, "style": 0.0, "use_speaker_boost": True},
            },
        )
        if status < 300 and audio:
            log.warning("Adrian Laurent refusé (offre gratuite) → voix ElevenLabs par défaut %s (%s), compte %s", name, voice_id, index)
            return audio, index, name
        last = f"compte {index} : {api_error_message(body)}"
        log.warning("voix ElevenLabs par défaut refusée aussi (%s)", last)
    raise RuntimeError("Voix ElevenLabs par défaut indisponible : " + last)


async def list_account_credits() -> list[dict]:
    rows = []
    for index, key in enumerate(elevenlabs_keys(), start=1):
        status, body, _audio = await _http("GET", "/v1/user/subscription", key)
        row: dict[str, Any] = {"index": index, "voice": None, "remaining_characters": None, "character_limit": None, "tier": None, "detail": ""}
        if status >= 300:
            row["detail"] = {
                "invalid": "Clé refusée.",
                "plan": "Offre ElevenLabs insuffisante.",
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
            state, detail = await ensure_library_voice(key, _http)
            row["voice"] = state
            if detail:
                row["detail"] = detail
                log.warning("voix compte %s : %s — %s", index, state, detail)
            failure = LAST_TTS_FAILURE.get(index)
            if failure and state in {"ready", "added"}:
                # La voix est dans le compte, mais la dernière synthèse a été refusée.
                row["voice"], row["detail"] = failure
            elif str(row["tier"] or "").lower() == "free" and state in {"ready", "added"}:
                row["detail"] = "Offre gratuite : ElevenLabs refuse en général les voix de bibliothèque via l'API (erreur 402)."
        except Exception as exc:
            log.warning("voix compte %s non vérifiée : %s", index, exc)
            row["voice"] = "unknown"
            row["detail"] = str(exc)[:400]
        rows.append(row)
    return rows

"""Repères de mots. Whisper si le modèle est là, sinon répartition proportionnelle."""

from __future__ import annotations

import logging
from pathlib import Path

from app.config import WHISPER_ENABLED, WHISPER_MODEL

log = logging.getLogger("studio.align")


def proportional(duration: float, text: str) -> list[dict]:
    words = [w for w in (text or "").replace("…", " ").split() if w]
    if not words or duration <= 0:
        return []
    slot = duration / len(words)
    out = []
    for index, word in enumerate(words):
        start = index * slot
        out.append({"w": word, "s": round(start, 3), "e": round(start + slot * 0.92, 3)})
    return out


def _whisper_cached() -> bool:
    root = Path.home() / ".cache" / "huggingface"
    if not root.exists():
        return False
    for path in root.rglob("*"):
        if path.is_dir() and "faster-whisper" in path.name:
            return True
    return False


def align_words(wav_path: str, fallback_text: str, duration: float) -> tuple[list[dict], str]:
    if WHISPER_ENABLED in {"0", "off", "false", "non"}:
        return proportional(duration, fallback_text), "proportionnel"
    if WHISPER_ENABLED in {"auto", ""} and not _whisper_cached():
        return proportional(duration, fallback_text), "proportionnel"
    try:
        from faster_whisper import WhisperModel

        model = WhisperModel(WHISPER_MODEL or "tiny", device="cpu", compute_type="int8")
        segments, _info = model.transcribe(
            wav_path, language="fr", word_timestamps=True, beam_size=1, condition_on_previous_text=False,
        )
        words = []
        for segment in segments:
            for word in segment.words or []:
                token = (word.word or "").strip()
                if token:
                    words.append({"w": token, "s": round(float(word.start), 3), "e": round(float(word.end), 3)})
        if len(words) >= 3:
            return words, "whisper"
    except Exception as exc:
        log.info("alignement whisper ignoré: %s", exc)
    return proportional(duration, fallback_text), "proportionnel"

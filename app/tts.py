"""Voix : ElevenLabs en un seul appel, sinon edge-tts, sinon espeak-ng."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from app.config import elevenlabs_keys
from app.elevenlabs import VoiceRefused, synthesize_elevenlabs, voice_note
from app.render.mix import SR, load_audio_wav

log = logging.getLogger("studio.tts")


async def synthesize(text: str, dest_wav: Path) -> tuple[str, str]:
    """Écrit un wav 44,1 kHz mono. Retourne le moteur et la phrase affichée."""
    text = (text or "").strip()
    if not text:
        raise RuntimeError("texte de voix vide")
    edge_note = "Repli edge-tts (fr-FR-HenriNeural), ElevenLabs indisponible."
    elevenlabs_reason = ""
    if elevenlabs_keys():
        try:
            audio, index, skipped = await synthesize_elevenlabs(text)
            mp3 = dest_wav.with_suffix(".mp3")
            mp3.write_bytes(audio)
            _to_wav(mp3, dest_wav)
            mp3.unlink(missing_ok=True)
            return "elevenlabs", voice_note(index, skipped)
        except VoiceRefused as exc:
            log.warning("%s", exc)
            raise
        except Exception as exc:
            safe = str(exc) if isinstance(exc, RuntimeError) else "ElevenLabs n'a pas répondu."
            log.warning("ElevenLabs indisponible, repli local : %s", exc)
            elevenlabs_reason = safe
            edge_note = f"Repli edge-tts (fr-FR-HenriNeural). {safe}"
    try:
        await _edge(text, dest_wav)
        return "edge-tts", edge_note
    except Exception as exc:
        log.warning("edge-tts indisponible (%s): %s. Repli espeak-ng.", type(exc).__name__, exc)
    _espeak(text, dest_wav)
    if elevenlabs_reason:
        return "espeak-ng", f"Repli hors ligne espeak-ng. {elevenlabs_reason}"
    return "espeak-ng", "Repli hors ligne espeak-ng, aucune clé ElevenLabs configurée."


async def _edge(text: str, dest_wav: Path) -> None:
    import edge_tts

    mp3 = dest_wav.with_suffix(".edge.mp3")
    communicate = edge_tts.Communicate(text, voice="fr-FR-HenriNeural", rate="+0%")
    await communicate.save(str(mp3))
    if not mp3.exists() or mp3.stat().st_size < 800:
        raise RuntimeError("edge-tts n'a rien produit")
    _to_wav(mp3, dest_wav)
    mp3.unlink(missing_ok=True)


def _espeak(text: str, dest_wav: Path) -> None:
    raw = dest_wav.with_suffix(".espeak.wav")
    subprocess.run(
        ["espeak-ng", "-v", "fr", "-s", "150", "-w", str(raw), text],
        check=True, capture_output=True,
    )
    _to_wav(raw, dest_wav)
    raw.unlink(missing_ok=True)


def _to_wav(src: Path, dest: Path) -> None:
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-ac", "1", "-ar", str(SR), str(dest)],
        check=True,
    )


def voice_samples(path: Path):
    return load_audio_wav(path)

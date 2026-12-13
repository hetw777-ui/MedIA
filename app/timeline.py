"""Découpage en plans de 3 à 5 secondes, accroche dès la première seconde."""

from __future__ import annotations

import re

CAMERAS = ["wide", "close", "top", "medium", "low", "split"]
_STOP = {
    "le", "la", "les", "un", "une", "des", "de", "du", "et", "ou", "que", "qui",
    "dans", "sur", "pour", "avec", "sans", "est", "tu", "ce", "ça", "ca", "en",
    "au", "aux", "son", "sa", "ses", "ne", "pas", "plus", "par", "se", "si",
    "on", "il", "elle", "nous", "vous", "ils", "mais", "donc", "car", "où", "ou",
    "pourquoi", "comment", "quoi", "quand", "est-ce",
}


def ensure_question(sentences: list[dict]) -> list[dict]:
    if not sentences:
        raise ValueError("script vide")
    first = sentences[0]
    display = (first.get("display_text") or "").strip()
    if "?" not in display:
        display = display.rstrip(".! ") + " ?"
        first["display_text"] = display
        if not first.get("tts_text"):
            first["tts_text"] = display
    return sentences


def sentence_spans(sentences: list[dict], duration: float) -> list[dict]:
    weights = [max(1, len(s.get("tts_text") or s.get("display_text") or "")) for s in sentences]
    total = float(sum(weights))
    t = 0.0
    spans = []
    for sentence, weight in zip(sentences, weights):
        span = duration * weight / total
        spans.append({**sentence, "t0": t, "t1": t + span})
        t += span
    if spans:
        spans[-1]["t1"] = duration
    return spans


def _headline(text: str) -> str:
    words = re.findall(r"[A-Za-zÀ-ÿ0-9']+", text or "")
    strong = [w for w in words if w.lower() not in _STOP]
    pick = (strong or words or ["VOILÀ"])[:2]
    return " ".join(pick).upper()[:22]


def _sentence_at(spans: list[dict], t: float) -> dict:
    for span in spans:
        if span["t0"] <= t < span["t1"]:
            return span
    return spans[-1]


def build_shots(duration: float, spans: list[dict], style: str) -> list[dict]:
    """Plans cinéma. La musique reste un seul plan continu, sans coupe."""
    duration = max(3.0, float(duration))
    if style == "music" or duration < 6.0:
        line = spans[0]["display_text"] if spans else ""
        return [{
            "t0": 0.0,
            "t1": round(duration, 3),
            "camera": "drift" if style == "music" else "wide",
            "headline": _headline(line),
            "subhead": (line or "")[:48],
            "sentence": line,
        }]

    count = max(2, round(duration / 4.0))
    while count > 2 and duration / count < 3.0:
        count -= 1
    while duration / count > 5.0:
        count += 1
    step = duration / count
    shots = []
    for index in range(count):
        t0 = index * step
        t1 = duration if index == count - 1 else (index + 1) * step
        span = _sentence_at(spans, (t0 + t1) / 2.0) if spans else {"display_text": ""}
        text = span.get("display_text") or ""
        shots.append({
            "t0": round(t0, 3),
            "t1": round(t1, 3),
            "camera": CAMERAS[index % len(CAMERAS)],
            "headline": _headline(text),
            "subhead": text[:64],
            "sentence": text,
        })
    return shots


def shot_lengths_ok(shots: list[dict], style: str) -> bool:
    if style == "music" or (len(shots) == 1 and shots[0]["t1"] < 6.05):
        return len(shots) == 1 and abs(shots[0]["t0"]) < 0.001
    for shot in shots:
        length = shot["t1"] - shot["t0"]
        if length < 2.95 or length > 5.05:
            return False
    return bool(shots) and abs(shots[0]["t0"]) < 0.001

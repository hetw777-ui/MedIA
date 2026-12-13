import asyncio
from pathlib import Path

from app.render.engine import LAST, SUB_BOTTOM_LIMIT, render_frame
from app.scenes import clean_art, clean_shots, demo_shots, display_word_times, doc_shot_lengths_ok, readable_words, time_shots

SCRIPT = [
    "Pourquoi le ciel est bleu, si la lumière du Soleil est blanche ?",
    "Ce blanc cache en fait toutes les couleurs de l'arc-en-ciel.",
    "Un prisme le prouve : il étale la lumière du rouge au violet.",
    "Chaque couleur est une onde : longue pour le rouge, courte pour le bleu.",
    "Dans l'atmosphère, la lumière heurte des milliards de molécules d'air.",
]


def _words(rate=2.8):
    words = readable_words(" ".join(SCRIPT))
    return [{"w": w, "s": round(i / rate, 3), "e": round(i / rate + 0.3, 3)} for i, w in enumerate(words)], len(words) / rate + 0.5


def test_readable_words_keep_french_punctuation():
    assert readable_words("bleu ? oui : non")[0] == "bleu\u202f?"
    assert len(readable_words("bleu ? oui : non")) == 3


def test_llm_shots_are_timed_on_words_and_vary():
    art = clean_art({"palette": {"accent": "#ffd166"}}, {"bg": "#000000"})
    raw = [{"narration": s, "shot": "wide", "move": "zoom_in", "visual": "x", "effects": "particles, nope"} for s in SCRIPT]
    shots = clean_shots(raw, art)
    assert all(a["shot"] != b["shot"] for a, b in zip(shots, shots[1:]))
    assert shots[0]["move"] == "push_in" and shots[0]["effects"] == ["particles"]
    words, duration = _words()
    timed = time_shots(shots, words, duration)
    assert doc_shot_lengths_ok(timed)
    assert timed[0]["t0"] == 0 and abs(timed[-1]["t1"] - duration) < 0.01
    # Chaque coupe tombe juste avant un mot.
    starts = {w["s"] for w in words}
    for shot in timed[1:]:
        assert any(abs(shot["t0"] + 0.06 - s) < 0.01 for s in starts) or shot.get("derived")


def test_long_shot_is_split_with_new_framing():
    art = clean_art({}, {})
    shots = clean_shots([{"narration": " ".join(SCRIPT), "shot": "wide"}], art)
    words, duration = _words()
    timed = time_shots(shots, words, duration)
    assert len(timed) >= 4
    assert doc_shot_lengths_ok(timed)
    assert len({s["shot"] for s in timed}) >= 2


def test_display_words_follow_tts_normalisation():
    aligned = [{"w": w, "s": i * 0.4, "e": i * 0.4 + 0.3} for i, w in enumerate("GTA six sort bientôt".split())]
    out = display_word_times(["GTA", "6", "sort", "bientôt"], aligned, 2.0)
    assert out[2]["s"] == 0.8 and out[3]["s"] == 1.2
    assert out[1]["s"] >= out[0]["s"]


def test_doc_frame_vector_fallback_and_captions_above_ui():
    art = clean_art({"palette": {"bg": "#06122b", "mid": "#173b7a", "accent": "#ffd166"}}, {})
    raw = demo_shots("Pourquoi le ciel est bleu ?", [{"display_text": s} for s in SCRIPT])
    shots = clean_shots(raw, art)
    words, duration = _words()
    timed = time_shots(shots, words, duration)
    spec = {"style": "doc", "duration": duration, "shots": timed, "art": art, "words": words, "plates": {}, "hook_words": 12, "spans": []}
    for t in (0.3, 2.0, timed[1]["t0"] + 0.1, duration * 0.6, duration - 0.2):
        frame = render_frame(spec, t)
        assert frame.size == (1080, 1920)
        assert LAST["sub_bottom"] <= SUB_BOTTOM_LIMIT


def test_premade_voice_fallback_on_plan_refusal(tmp_path: Path, monkeypatch):
    import app.tts as tts
    from app.elevenlabs import VoiceRefused

    async def refuse(text):
        raise VoiceRefused("402 paid_plan_required")

    async def premade(text):
        return b"mp3", 1, "George"

    monkeypatch.setattr(tts, "elevenlabs_keys", lambda: ["k"])
    monkeypatch.setattr(tts, "synthesize_elevenlabs", refuse)
    monkeypatch.setattr(tts, "synthesize_premade", premade)
    monkeypatch.setattr(tts, "_to_wav", lambda src, dest: dest.write_bytes(b"wav"))
    engine, note = asyncio.run(tts.synthesize("Bonjour", tmp_path / "v.wav"))
    assert engine == "elevenlabs"
    assert "Adrian Laurent refusé (offre gratuite)" in note and "George" in note

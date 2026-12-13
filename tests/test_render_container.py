"""Rendu réel de 5 secondes, le même chemin que Railway (espeak, loudnorm, ffmpeg)."""

from pathlib import Path

import numpy as np

from app.render.engine import probe, render_video
from app.render.mix import SR, load_audio_wav, loudnorm_file, mix_stems, sfx_track, synth_bed, write_wav
from app.timeline import build_shots, sentence_spans
from app.tts import _espeak


def test_five_second_espeak_render(tmp_path):
    voice_path = tmp_path / "voice.wav"
    _espeak("Tu savais que ce détail change tout ?", voice_path)
    voice = load_audio_wav(voice_path)
    duration = 5.0
    target = int(duration * SR)
    if len(voice) < target:
        voice = np.pad(voice, (0, target - len(voice)))
    else:
        voice = voice[:target]
    mixed = mix_stems(voice, synth_bed("ego", duration), sfx_track(duration, [1.2, 3.4]), duration)
    rough, final = tmp_path / "rough.wav", tmp_path / "final.wav"
    write_wav(rough, mixed)
    loudnorm_file(rough, final)
    import wave
    with wave.open(str(final)) as handle:
        assert handle.getframerate() == SR
        audio_s = handle.getnframes() / handle.getframerate()
    assert 4.5 <= audio_s <= 6.5
    sentences = [{"display_text": "Tu savais ça ?", "tts_text": "Tu savais ça ?"}]
    spans = sentence_spans(sentences, duration)
    shots = build_shots(duration, spans, "ego")
    spec = {
        "style": "ego",
        "duration": duration,
        "universe": {
            "motif": "lab",
            "palette": {
                "bg": "#101018", "mid": "#24243f", "accent": "#7c6bff",
                "accent2": "#2de2e6", "ink": "#f6f6ff", "gold": "#ffc857",
            },
        },
        "shots": shots,
        "spans": spans,
    }
    out = tmp_path / "clip.mp4"
    render_video(spec, final, out, tmp_path / "stills")
    info = probe(out)
    assert (info["width"], info["height"]) == (1080, 1920)
    assert info["vcodec"] == "h264" and info["pix_fmt"] == "yuv420p"
    assert info["acodec"] == "aac"
    assert abs(info["fps"] - 30) < 0.2
    assert info["faststart"]
    assert out.stat().st_size > 10_000


if __name__ == "__main__":
    root = Path("/tmp/media-render-5s")
    root.mkdir(parents=True, exist_ok=True)
    test_five_second_espeak_render(root)
    print("CONTAINER_RENDER_OK")

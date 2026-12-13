from pathlib import Path

import numpy as np
from PIL import Image

from app.render.engine import LAST, SUB_BOTTOM_LIMIT, probe, render_frame, render_video
from app.render.mix import SR, loudnorm_file, measure_loudness, mix_stems, synth_bed, write_wav


def _spec(style: str, duration: float = 3.2):
    return {
        "style": style,
        "duration": duration,
        "universe": {
            "motif": "lab" if style == "ego" else "product",
            "palette": {
                "bg": "#101018", "mid": "#24243f", "accent": "#7c6bff",
                "accent2": "#2de2e6", "ink": "#f6f6ff", "gold": "#ffc857",
            },
        },
        "shots": [{"t0": 0, "t1": duration, "camera": "wide", "headline": "POURQUOI", "subhead": "Tu savais ça ?", "sentence": "Tu savais ça ?"}],
        "spans": [{"display_text": "Tu savais ça sur ce sujet ?", "tts_text": "Tu savais ça ?", "t0": 0, "t1": duration}],
    }


def test_subtitles_stay_above_tiktok_ui():
    for style in ("ego", "dimensions", "8bit", "entreprise", "music"):
        frame = render_frame(_spec(style), 1.2)
        assert frame.size == (1080, 1920)
        assert LAST["sub_bottom"] <= SUB_BOTTOM_LIMIT


def test_8bit_uses_five_colors():
    frame = render_frame(_spec("8bit"), 0.4)
    small = frame.resize((135, 240), Image.NEAREST)
    colors = {tuple(pixel) for pixel in np.array(small).reshape(-1, 3)}
    allowed = {(0, 0, 0), (11, 59, 73), (0, 240, 255), (255, 255, 255), (255, 0, 170)}
    assert colors <= allowed


def test_short_mp4_and_loudness(tmp_path: Path):
    duration = 3.2
    voice = (0.2 * np.sin(2 * np.pi * 180 * np.arange(int(duration * SR)) / SR)).astype(np.float32)
    mixed = mix_stems(voice, synth_bed("ego", duration), None, duration)
    rough = tmp_path / "rough.wav"
    final = tmp_path / "final.wav"
    write_wav(rough, mixed)
    loudnorm_file(rough, final)
    levels = measure_loudness(final)
    assert levels["sample_peak_db"] <= -1.95
    assert -18 <= levels["integrated_lufs"] <= -12
    out = tmp_path / "clip.mp4"
    render_video(_spec("ego", duration), final, out, tmp_path / "stills")
    info = probe(out)
    assert (info["width"], info["height"]) == (1080, 1920)
    assert info["pix_fmt"] == "yuv420p"
    assert info["vcodec"] == "h264"
    assert abs(info["fps"] - 30) < 0.2
    assert info["acodec"] == "aac"
    assert info["faststart"]

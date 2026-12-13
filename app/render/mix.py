"""Musique, bruitages et mixage à −15 LUFS, crête ≤ −2 dB."""

from __future__ import annotations

import json
import math
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

SR = 44100


def write_wav(path: Path, samples: np.ndarray, sr: int = SR) -> None:
    data = np.clip(samples, -1.0, 1.0)
    if data.ndim == 1:
        data = np.column_stack([data, data])
    pcm = (data * 32767.0).astype(np.int16)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(2)
        handle.setsampwidth(2)
        handle.setframerate(sr)
        handle.writeframes(pcm.tobytes())


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as handle:
        sr = handle.getframerate()
        channels = handle.getnchannels()
        frames = handle.readframes(handle.getnframes())
    pcm = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    return pcm, sr


def _resample(samples: np.ndarray, src_sr: int, dst_sr: int = SR) -> np.ndarray:
    if src_sr == dst_sr or len(samples) == 0:
        return samples.astype(np.float32)
    length = int(round(len(samples) * dst_sr / src_sr))
    x_old = np.linspace(0.0, 1.0, len(samples), endpoint=False)
    x_new = np.linspace(0.0, 1.0, length, endpoint=False)
    return np.interp(x_new, x_old, samples).astype(np.float32)


def load_audio_wav(path: Path) -> np.ndarray:
    """Charge n'importe quel fichier audio via ffmpeg, en mono 44,1 kHz."""
    raw = path.with_suffix(".raw.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), str(raw)],
        check=True,
    )
    samples, sr = read_wav(raw)
    raw.unlink(missing_ok=True)
    return _resample(samples, sr)


def loop_audio(samples: np.ndarray, duration: float, fade_s: float = 0.35) -> np.ndarray:
    """Construit un extrait dont la fin se fond dans le début (boucle)."""
    target = max(1, int(duration * SR))
    fade = min(int(fade_s * SR), target // 4)
    if len(samples) == 0:
        samples = np.zeros(target, np.float32)
    tiled = np.resize(samples, target + fade).astype(np.float32)
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
        head = tiled[:fade] * ramp + tiled[-fade:] * (1.0 - ramp)
        tiled = tiled[:target]
        tiled[:fade] = head
    else:
        tiled = tiled[:target]
    return tiled


def _note(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def synth_bed(style: str, duration: float, seed: int = 7) -> np.ndarray:
    n = int(duration * SR)
    rng = np.random.default_rng(seed)
    t = np.arange(n) / SR
    if style == "8bit":
        bpm = 132
        step = 60 / bpm / 2
        melody = [60, 64, 67, 72, 67, 64, 65, 62]
        out = np.zeros(n, np.float32)
        i = 0
        while i * step < duration:
            f = _note(melody[i % len(melody)])
            a = int(i * step * SR)
            length = int(step * 0.45 * SR)
            tt = np.arange(length) / SR
            wave_s = np.sign(np.sin(2 * math.pi * f * tt)) * np.exp(-tt * 8)
            b = min(n, a + length)
            out[a:b] += 0.18 * wave_s[: b - a]
            i += 1
        return out
    if style == "dimensions":
        f = _note(55)
        pluck = 0.08 * np.sin(2 * math.pi * f * t) * (0.5 + 0.5 * np.sin(2 * math.pi * 0.25 * t))
        fifth = 0.04 * np.sin(2 * math.pi * f * 1.5 * t)
        return (pluck + fifth).astype(np.float32)
    if style == "entreprise":
        chords = [60, 64, 67, 62]
        out = np.zeros(n, np.float32)
        bar = int(SR * 2.0)
        for b in range(int(duration / 2) + 1):
            a = b * bar
            if a >= n:
                break
            length = min(bar, n - a)
            tt = np.arange(length) / SR
            root = _note(chords[b % len(chords)])
            env = np.minimum(1, tt / 0.2) * np.minimum(1, (2 - tt) / 0.3)
            tone = 0.06 * np.sin(2 * np.pi * root * tt) + 0.04 * np.sin(2 * np.pi * root * 1.25 * tt)
            out[a : a + length] += tone * env
        return out
    # Ego : nappe synthwave courte, propre, sans copier un morceau.
    prog = [(57, (57, 60, 64)), (53, (53, 57, 60)), (48, (48, 52, 55)), (55, (55, 59, 62))]
    bar_s = 2.4
    out = np.zeros(n, np.float32)
    for b in range(int(duration / bar_s) + 1):
        root, chord = prog[b % 4]
        a = int(b * bar_s * SR)
        if a >= n:
            break
        length = min(int(bar_s * SR), n - a)
        tt = np.arange(length) / SR
        env = np.minimum(1, tt / 0.25) * np.minimum(1, (bar_s - tt) / 0.25)
        for midi in chord:
            out[a : a + length] += 0.045 * np.sin(2 * np.pi * _note(midi) * tt) * env
        bass_f = _note(root - 12)
        out[a : a + length] += 0.06 * np.sin(2 * np.pi * bass_f * tt) * env
    # Un peu de souffle très bas pour éviter un silence clinique.
    out += 0.004 * rng.standard_normal(n).astype(np.float32)
    return out


def _whoosh(seconds: float = 0.28) -> np.ndarray:
    n = int(seconds * SR)
    rng = np.random.default_rng(3)
    noise = rng.standard_normal(n).astype(np.float32)
    x = np.linspace(0, 1, n, dtype=np.float32)
    return noise * np.sin(np.pi * x) ** 2 * 0.35


def sfx_track(duration: float, cuts: list[float]) -> np.ndarray:
    n = int(duration * SR)
    out = np.zeros(n, np.float32)
    whoosh = _whoosh()
    for cut in cuts:
        if cut < 0.2:
            continue
        start = int((cut - 0.08) * SR)
        if start < 0 or start >= n:
            continue
        end = min(n, start + len(whoosh))
        out[start:end] += whoosh[: end - start]
    return out


def _rms(x: np.ndarray) -> float:
    if len(x) == 0:
        return 0.0
    return float(np.sqrt(np.mean(np.square(x)) + 1e-12))


def mix_stems(voice: np.ndarray | None, music: np.ndarray, sfx: np.ndarray | None, duration: float) -> np.ndarray:
    n = int(duration * SR)
    bed = np.zeros(n, np.float32)
    bed[: min(n, len(music))] = music[:n]
    if voice is None:
        peak = np.max(np.abs(bed)) if len(bed) else 0
        if peak > 1e-6:
            bed *= min(1.0, 0.5 / peak)
        return bed
    voc = np.zeros(n, np.float32)
    voc[: min(n, len(voice))] = voice[:n]
    fx = np.zeros(n, np.float32)
    if sfx is not None:
        fx[: min(n, len(sfx))] = sfx[:n]
    voice_rms = _rms(voc)
    if voice_rms < 1e-5:
        voice_rms = 0.05
    music_rms = _rms(bed)
    if music_rms > 1e-6:
        bed *= (voice_rms * 10 ** (-18 / 20)) / music_rms
    fx_rms = _rms(fx)
    if fx_rms > 1e-6:
        fx *= (voice_rms * 10 ** (-20 / 20)) / fx_rms
    mixed = voc + bed + fx
    peak = float(np.max(np.abs(mixed))) if len(mixed) else 0.0
    if peak > 0.9:
        mixed *= 0.9 / peak
    return mixed.astype(np.float32)


def _loudnorm_json(src: Path) -> dict | None:
    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-i", str(src),
            "-af", "loudnorm=I=-15:TP=-2:LRA=11:print_format=json",
            "-f", "null", "-",
        ],
        capture_output=True, text=True,
    )
    match = re.search(r"\{\s*\"input_i\"[\s\S]*?\}", proc.stderr)
    if not match:
        return None
    try:
        return json.loads(match.group(0))
    except json.JSONDecodeError:
        return None


def loudnorm_file(src: Path, dst: Path) -> None:
    measured = _loudnorm_json(src)
    if measured and measured.get("input_i") not in (None, "-inf"):
        af = (
            "loudnorm=I=-15:TP=-2:LRA=11:"
            f"measured_I={measured['input_i']}:"
            f"measured_TP={measured['input_tp']}:"
            f"measured_LRA={measured['input_lra']}:"
            f"measured_thresh={measured['input_thresh']}:"
            f"offset={measured['target_offset']}:"
            "linear=true"
        )
        proc = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(src), "-af", af, "-ar", str(SR), "-ac", "2", str(dst)],
            capture_output=True, text=True,
        )
        if proc.returncode != 0 or not dst.exists():
            subprocess.run(
                ["ffmpeg", "-y", "-v", "error", "-i", str(src),
                 "-af", "loudnorm=I=-15:TP=-2:LRA=11", "-ar", str(SR), "-ac", "2", str(dst)],
                check=True,
            )
    else:
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(src),
             "-af", "loudnorm=I=-15:TP=-2:LRA=11", "-ar", str(SR), "-ac", "2", str(dst)],
            check=True,
        )
    samples, _ = read_wav(dst)
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    if peak <= 0:
        return
    peak_db = 20 * math.log10(peak)
    if peak_db > -2.05:
        gain = 10 ** ((-2.3 - peak_db) / 20)
        write_wav(dst, samples * gain)


def measure_loudness(path: Path) -> dict:
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True,
    )
    text = proc.stderr
    integrated = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", text)
    peaks = re.findall(r"Peak:\s*(-?\d+(?:\.\d+)?)\s*dBFS", text)
    sample_peak = None
    try:
        samples, _ = read_wav(path)
        if len(samples):
            sample_peak = 20 * math.log10(float(np.max(np.abs(samples))) + 1e-12)
    except Exception:
        sample_peak = None
    return {
        "integrated_lufs": float(integrated[-1]) if integrated else None,
        "true_peak_db": float(peaks[-1]) if peaks else None,
        "sample_peak_db": sample_peak,
    }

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



# ------------------------------------------------------------------ Documentaire HD : bruitages et ducking

def _env(n: int, attack: float, decay: float) -> np.ndarray:
    t = np.arange(n) / SR
    return np.minimum(1.0, t / max(1e-4, attack)) * np.exp(-t / max(1e-4, decay))


def sfx_sound(kind: str, seed: int = 0) -> np.ndarray:
    """Bruitages synthétiques courts et doux (pas d'échantillon externe)."""
    rng = np.random.default_rng(seed + 17)
    if kind == "whoosh":
        n = int(0.42 * SR)
        noise = rng.standard_normal(n).astype(np.float32)
        t = np.arange(n) / SR
        # bruit filtré qui monte puis redescend (balayage)
        k = np.exp(-((t - 0.22) / 0.11) ** 2)
        smooth = np.convolve(noise, np.ones(9) / 9, mode="same")
        return (0.5 * smooth * k).astype(np.float32)
    if kind == "pop":
        n = int(0.12 * SR)
        t = np.arange(n) / SR
        f = 900 * np.exp(-t * 30) + 380
        return (0.55 * np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.002, 0.035)).astype(np.float32)
    if kind == "click":
        n = int(0.05 * SR)
        t = np.arange(n) / SR
        return (0.45 * np.sin(2 * np.pi * 2400 * t) * _env(n, 0.0005, 0.008)).astype(np.float32)
    if kind == "impact":
        n = int(0.9 * SR)
        t = np.arange(n) / SR
        f = 120 * np.exp(-t * 6) + 42
        body = np.sin(2 * np.pi * np.cumsum(f) / SR) * _env(n, 0.003, 0.28)
        hit = rng.standard_normal(n) * _env(n, 0.001, 0.03) * 0.4
        return (0.8 * (body + hit)).astype(np.float32)
    if kind == "riser":
        n = int(0.8 * SR)
        t = np.arange(n) / SR
        f = 300 + 900 * (t / t[-1]) ** 2
        tone = np.sin(2 * np.pi * np.cumsum(f) / SR) * (t / t[-1]) ** 2 * 0.25
        air = np.convolve(rng.standard_normal(n), np.ones(7) / 7, mode="same") * (t / t[-1]) ** 2 * 0.25
        return (tone + air).astype(np.float32)
    if kind == "shimmer":
        n = int(0.9 * SR)
        t = np.arange(n) / SR
        out = np.zeros(n)
        for k, f in enumerate((1568, 2093, 2637, 3136)):
            d = int(k * 0.06 * SR)
            tt = t[: n - d]
            out[d:] += np.sin(2 * np.pi * f * tt) * np.exp(-tt * 5) * 0.16
        return out.astype(np.float32)
    return np.zeros(1, np.float32)


def sfx_events(duration: float, events: list[tuple[float, str, float]]) -> np.ndarray:
    """events : (instant, type, gain). Le whoosh et le riser sont avancés pour culminer sur la coupe."""
    n = int(duration * SR)
    out = np.zeros(n, np.float32)
    lead = {"whoosh": 0.22, "riser": 0.78}
    for i, (at, kind, gain) in enumerate(events):
        if kind == "none":
            continue
        snd = sfx_sound(kind, i) * float(gain)
        start = int((at - lead.get(kind, 0.0)) * SR)
        if start < 0:
            snd = snd[-start:]
            start = 0
        if start >= n or not len(snd):
            continue
        end = min(n, start + len(snd))
        out[start:end] += snd[: end - start]
    return out


def mix_ducked(voice: np.ndarray, music: np.ndarray, sfx: np.ndarray | None, duration: float) -> np.ndarray:
    """Musique ~−20 dB sous la voix pendant la parole, remontée dans les silences ; bruitages −16 dB."""
    n = int(duration * SR)
    voc = np.zeros(n, np.float32)
    voc[: min(n, len(voice))] = voice[:n]
    bed = np.zeros(n, np.float32)
    bed[: min(n, len(music))] = music[:n]
    fx = np.zeros(n, np.float32)
    if sfx is not None:
        fx[: min(n, len(sfx))] = sfx[:n]
    voice_rms = _rms(voc) or 0.05
    hop = int(SR * 0.02)
    frames = max(1, n // hop)
    env = np.sqrt(np.mean(np.pad(voc, (0, frames * hop + hop - n))[: frames * hop].reshape(frames, hop) ** 2, axis=1))
    speaking = (env > voice_rms * 0.12).astype(np.float32)
    # lissage attaque 60 ms / relâche 300 ms
    smooth = np.zeros_like(speaking)
    level = 0.0
    for i, s in enumerate(speaking):
        coef = 0.28 if s > level else 0.065
        level += (s - level) * coef
        smooth[i] = level
    gain_db = -13.0 + (-21.0 + 13.0) * smooth
    gain = np.repeat(10 ** (gain_db / 20), hop)[:n]
    if len(gain) < n:
        gain = np.pad(gain, (0, n - len(gain)), mode="edge")
    music_rms = _rms(bed)
    if music_rms > 1e-6:
        bed = bed / music_rms * voice_rms * gain
    fx_rms = np.max(np.abs(fx)) if len(fx) else 0.0
    if fx_rms > 1e-6:
        fx = fx / fx_rms * voice_rms * 10 ** (-9 / 20) * 2.2
    mixed = voc + bed + fx
    peak = float(np.max(np.abs(mixed))) if len(mixed) else 0.0
    if peak > 0.9:
        mixed *= 0.9 / peak
    return mixed.astype(np.float32)

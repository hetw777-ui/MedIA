"""Plan de plans (style Documentaire HD) : un plan par idée, calé sur les mots de la voix.

Le LLM (Grok) renvoie, en suivant le skill, une direction artistique ("art") et une
liste de plans ("shots") : extrait de narration, valeur de plan, mouvement de caméra,
description visuelle propre au sujet, accent de couleur, texte à l'écran, effets, bruitage.
Ce module nettoie ce plan, le cale sur les repères de mots de la voix et garantit
une relance visuelle toutes les 3 à 5 secondes.
"""

from __future__ import annotations

import difflib
import hashlib
import re
import unicodedata

import numpy as np

SHOT_TYPES = ["wide", "medium", "close", "insert", "top", "low", "split", "travelling"]
MOVES = ["push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "tilt_down", "drift", "orbit"]
EFFECTS = ["particles", "dust", "sparkle", "rays", "ripple", "glow", "flash", "shake", "highlight", "counter"]
SFX = ["whoosh", "pop", "click", "impact", "riser", "shimmer", "none"]
TRANSITIONS = ["cut", "flash", "whip", "dissolve", "zoom"]
PROPS = [
    "sky", "sun", "beam", "prism", "spectrum", "wave", "molecules", "planet", "horizon",
    "orb", "ring", "rays", "stars", "cloud", "mountains", "city", "bars", "arrow", "eye", "grid",
]

MIN_SHOT = 1.4
MAX_SHOT = 5.0

# Valeur de plan qui suit naturellement une autre (pour couper un plan trop long).
_FOLLOW = {
    "wide": ("insert", "push_in"), "medium": ("close", "push_in"), "close": ("wide", "pull_out"),
    "insert": ("medium", "pan_left"), "top": ("low", "tilt_up"), "low": ("top", "tilt_down"),
    "split": ("close", "push_in"), "travelling": ("insert", "push_in"),
}


def _hex(value, fallback: str) -> str:
    if isinstance(value, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", value.strip()):
        return value.strip().lower()
    return fallback


def _pick(value, allowed: list[str], fallback: str) -> str:
    value = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {"gros_plan": "close", "closeup": "close", "close_up": "close", "plan_large": "wide",
               "plan_moyen": "medium", "plongee": "top", "plongée": "top", "top_down": "top",
               "contre_plongee": "low", "contre_plongée": "low", "low_angle": "low", "zoom_in": "push_in",
               "zoom_out": "pull_out", "zoom": "push_in", "pan": "pan_right", "tracking": "travelling",
               "split_screen": "split", "static": "drift", "fade": "dissolve", "crossfade": "dissolve"}
    value = aliases.get(value, value)
    return value if value in allowed else fallback


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"\s+", (text or "").strip()) if w]


def readable_words(text: str) -> list[str]:
    """Mots affichés ; la ponctuation isolée (espace français avant « ? : ! ; ») reste collée au mot précédent."""
    out: list[str] = []
    for token in _words(text):
        if out and not any(c.isalnum() for c in token):
            out[-1] = out[-1] + " " + token if token in {"?", "!", ":", ";", "»"} else out[-1] + token
        else:
            out.append(token)
    return out


def _key(word: str) -> str:
    base = unicodedata.normalize("NFKD", word.lower())
    return "".join(c for c in base if c.isalnum())


def clean_art(raw, palette: dict) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    pal = dict(palette or {})
    given = raw.get("palette") if isinstance(raw.get("palette"), dict) else {}
    for k, v in given.items():
        if isinstance(v, str):
            pal[k] = _hex(v, pal.get(k, "#ffffff"))
    return {
        "look": str(raw.get("look") or "").strip()[:240],
        "style_prompt": str(raw.get("style_prompt") or "").strip()[:500]
        or "clean cinematic documentary illustration, soft volumetric light, crisp details, high contrast, minimal composition",
        "palette": pal,
    }


def _clean_props(raw) -> list[dict]:
    out = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "").strip().lower()
        if kind not in PROPS:
            continue
        prop = {"kind": kind}
        for key in ("x", "y", "size"):
            try:
                prop[key] = float(item.get(key))
            except (TypeError, ValueError):
                pass
        if isinstance(item.get("color"), str):
            prop["color"] = _hex(item["color"], "")
        if isinstance(item.get("color2"), str):
            prop["color2"] = _hex(item["color2"], "")
        out.append(prop)
    return out[:8]


def clean_shots(raw, art: dict) -> list[dict]:
    """Normalise la liste brute du LLM. Plans vides ou sans narration ignorés."""
    accent_default = (art.get("palette") or {}).get("accent", "#ffcb48")
    shots = []
    for index, item in enumerate(raw if isinstance(raw, list) else []):
        if not isinstance(item, dict):
            continue
        narration = str(item.get("narration") or item.get("text") or "").strip()
        if not narration:
            continue
        effects = item.get("effects") or []
        if isinstance(effects, str):
            effects = re.split(r"[,\s]+", effects)
        effects = [e for e in (str(x).strip().lower() for x in effects) if e in EFFECTS][:4]
        focus = item.get("focus")
        if not (isinstance(focus, (list, tuple)) and len(focus) == 2):
            focus = [0.5, 0.42]
        try:
            focus = [min(0.85, max(0.15, float(focus[0]))), min(0.8, max(0.2, float(focus[1])))]
        except (TypeError, ValueError):
            focus = [0.5, 0.42]
        reuse = item.get("image_from")
        try:
            reuse = int(reuse) if reuse is not None and str(reuse).strip() != "" else None
        except (TypeError, ValueError):
            reuse = None
        counter = item.get("counter") if isinstance(item.get("counter"), dict) else None
        shots.append({
            "narration": narration,
            "shot": _pick(item.get("shot") or item.get("camera"), SHOT_TYPES, SHOT_TYPES[index % len(SHOT_TYPES)]),
            "move": _pick(item.get("move"), MOVES, MOVES[index % len(MOVES)]),
            "visual": str(item.get("visual") or item.get("image_prompt") or "").strip()[:600],
            "scene": _clean_props(item.get("scene")),
            "bg": [_hex(c, "") for c in item.get("bg", [])][:3] if isinstance(item.get("bg"), list) else [],
            "accent": _hex(item.get("accent"), accent_default),
            "onscreen": str(item.get("onscreen") or "").strip()[:40],
            "effects": effects,
            "sfx": _pick(item.get("sfx"), SFX, "whoosh"),
            "transition": _pick(item.get("transition"), TRANSITIONS, "cut"),
            "focus": focus,
            "image_from": reuse,
            "counter": counter,
        })
    # Deux plans de suite ne gardent jamais la même valeur.
    for prev, cur in zip(shots, shots[1:]):
        if cur["shot"] == prev["shot"]:
            cur["shot"] = _FOLLOW[prev["shot"]][0]
    if shots:
        shots[0]["sfx"] = shots[0]["sfx"] if shots[0]["sfx"] != "none" else "impact"
    return shots


# ---------------------------------------------------------------- calage temporel

def display_word_times(display_words: list[str], aligned: list[dict], duration: float) -> list[dict]:
    """Associe chaque mot affiché à un temps de la voix (alignement souple, texte TTS normalisé)."""
    if not display_words:
        return []
    if not aligned:
        slot = duration / len(display_words)
        return [{"w": w, "s": i * slot, "e": (i + 0.92) * slot} for i, w in enumerate(display_words)]
    a_keys = [_key(w["w"]) for w in aligned]
    d_keys = [_key(w) for w in display_words]
    mapping: dict[int, int] = {}
    matcher = difflib.SequenceMatcher(a=d_keys, b=a_keys, autojunk=False)
    for block in matcher.get_matching_blocks():
        for k in range(block.size):
            mapping[block.a + k] = block.b + k
    known = sorted(mapping.items())
    out = []
    n_a = len(aligned)
    for i, word in enumerate(display_words):
        if i in mapping:
            src = aligned[mapping[i]]
            s, e = float(src["s"]), float(src["e"])
        else:
            # Interpolation entre voisins appariés (ou proportionnelle).
            before = [(d, a) for d, a in known if d < i]
            after = [(d, a) for d, a in known if d > i]
            if before and after:
                (d0, a0), (d1, a1) = before[-1], after[0]
                f = (i - d0) / max(1, d1 - d0)
                t0 = float(aligned[a0]["e"])
                t1 = float(aligned[a1]["s"])
                s = t0 + (t1 - t0) * f
            elif before:
                d0, a0 = before[-1]
                s = float(aligned[a0]["e"]) + 0.25 * (i - d0)
            elif after:
                d1, a1 = after[0]
                s = max(0.0, float(aligned[a1]["s"]) - 0.25 * (d1 - i))
            else:
                s = duration * i / len(display_words)
            e = s + 0.22
        out.append({"w": word, "s": round(min(s, duration), 3), "e": round(min(max(e, s + 0.05), duration), 3)})
    # Monotone.
    for prev, cur in zip(out, out[1:]):
        if cur["s"] < prev["s"]:
            cur["s"] = prev["s"]
            cur["e"] = max(cur["e"], cur["s"] + 0.05)
    _ = n_a
    return out


def pause_aligned(voice: np.ndarray | None, sr: int, sentences: list[dict], duration: float) -> list[dict]:
    """Repères de mots sans Whisper : les fins de phrase tombent sur les silences réels de la voix,
    puis répartition à la longueur des mots dans chaque phrase."""
    texts = [s.get("tts_text") or s.get("display_text") or "" for s in sentences]
    groups = [_words(t) for t in texts]
    if not any(groups):
        return []
    gaps: list[float] = []
    speech_start, speech_end = 0.0, duration
    if voice is not None and len(voice) > sr:
        hop = int(sr * 0.02)
        frames = len(voice) // hop
        env = np.sqrt(np.mean(voice[: frames * hop].reshape(frames, hop) ** 2, axis=1))
        thr = max(1e-4, float(np.percentile(env, 95)) * 0.06)
        voiced = env > thr
        idx = np.flatnonzero(voiced)
        if len(idx):
            speech_start, speech_end = idx[0] * 0.02, (idx[-1] + 1) * 0.02
        run = 0
        for i, v in enumerate(voiced):
            if not v:
                run += 1
            else:
                if run * 0.02 >= 0.18 and i * 0.02 > speech_start + 0.3:
                    gaps.append((i - run / 2) * 0.02)
                run = 0
    weights = [sum(len(w) + 1 for w in g) for g in groups]
    total = float(sum(weights)) or 1.0
    bounds = [speech_start]
    acc = 0.0
    for w in weights[:-1]:
        acc += w
        guess = speech_start + (speech_end - speech_start) * acc / total
        near = min(gaps, key=lambda g: abs(g - guess)) if gaps else None
        if near is not None and abs(near - guess) < 1.2 and near > bounds[-1] + 0.4:
            bounds.append(near)
            gaps.remove(near)
        else:
            bounds.append(max(guess, bounds[-1] + 0.4))
    bounds.append(speech_end)
    out = []
    for g, t0, t1 in zip(groups, bounds, bounds[1:]):
        if not g:
            continue
        lens = [len(w) + 1 for w in g]
        span = max(0.2, t1 - t0 - 0.12)
        t = t0
        for w, ln in zip(g, lens):
            d = span * ln / sum(lens)
            out.append({"w": w, "s": round(t, 3), "e": round(t + d * 0.9, 3)})
            t += d
    return out


def time_shots(shots: list[dict], words: list[dict], duration: float) -> list[dict]:
    """Cale chaque plan sur le premier mot de son extrait, puis garde chaque plan entre MIN et MAX secondes."""
    if not shots or not words:
        return []
    counts = [max(1, len(_words(s["narration"]))) for s in shots]
    total_d = len(words)
    scale = total_d / float(sum(counts))
    starts, acc = [], 0.0
    for c in counts:
        starts.append(min(total_d - 1, int(round(acc))))
        acc += c * scale
    timed = []
    for i, (shot, w0) in enumerate(zip(shots, starts)):
        w1 = starts[i + 1] if i + 1 < len(starts) else total_d
        if w1 <= w0:
            continue
        t0 = 0.0 if not timed else max(0.0, words[w0]["s"] - 0.06)
        timed.append({**shot, "w0": w0, "w1": w1, "t0": t0})
    for cur, nxt in zip(timed, timed[1:]):
        cur["t1"] = nxt["t0"]
    timed[-1]["t1"] = duration

    # Fusion des plans trop courts (sauf l'accroche).
    merged: list[dict] = []
    for shot in timed:
        if merged and shot["t1"] - shot["t0"] < MIN_SHOT and len(merged) > 0 and merged[-1]["t1"] - merged[-1]["t0"] < MAX_SHOT - 0.6:
            merged[-1]["t1"] = shot["t1"]
            merged[-1]["w1"] = shot["w1"]
            merged[-1]["narration"] += " " + shot["narration"]
            continue
        merged.append(shot)
    if len(merged) > 1 and merged[-1]["t1"] - merged[-1]["t0"] < MIN_SHOT:
        tail = merged.pop()
        merged[-1]["t1"] = tail["t1"]
        merged[-1]["w1"] = tail["w1"]

    # Découpe des plans trop longs : nouveau cadrage sur la même image, coupe sur un mot.
    out: list[dict] = []
    for shot in merged:
        pieces = [shot]
        while pieces[-1]["t1"] - pieces[-1]["t0"] > MAX_SHOT:
            cur = pieces[-1]
            length = cur["t1"] - cur["t0"]
            parts = int(np.ceil(length / MAX_SHOT))
            target = cur["t0"] + length / parts
            candidates = [k for k in range(cur["w0"] + 1, cur["w1"]) if words[k]["s"] - 0.06 > cur["t0"] + MIN_SHOT and cur["t1"] - (words[k]["s"] - 0.06) > MIN_SHOT]
            if candidates:
                k = min(candidates, key=lambda k: abs(words[k]["s"] - target))
                cut = max(cur["t0"] + MIN_SHOT, words[k]["s"] - 0.06)
            else:
                k = cur["w0"] + max(1, (cur["w1"] - cur["w0"]) // 2)
                cut = target
            shot_type, move = _FOLLOW.get(cur["shot"], ("insert", "push_in"))
            nxt = {**cur, "t0": cut, "w0": k, "shot": shot_type, "move": move, "transition": "zoom" if shot_type in ("insert", "close") else "cut",
                   "sfx": "click", "derived": True, "onscreen": "", "effects": [e for e in cur["effects"] if e not in ("counter", "flash")][:2]}
            cur["t1"] = cut
            cur["w1"] = k
            pieces.append(nxt)
        out.extend(pieces)
    for i, shot in enumerate(out):
        shot["index"] = i
        shot["t0"] = round(shot["t0"], 3)
        shot["t1"] = round(shot["t1"], 3)
    out[0]["t0"] = 0.0
    out[-1]["t1"] = round(duration, 3)
    return out


def doc_shot_lengths_ok(shots: list[dict]) -> bool:
    if not shots or abs(shots[0]["t0"]) > 1e-6:
        return False
    for prev, cur in zip(shots, shots[1:]):
        if abs(prev["t1"] - cur["t0"]) > 1e-3:
            return False
    return all(s["t1"] - s["t0"] <= MAX_SHOT + 0.35 for s in shots)


# ---------------------------------------------------------------- plan local (sans LLM)

_TOPIC_PROPS = [
    (("ciel", "lumière", "lumiere", "soleil", "couleur", "arc-en-ciel"),
     [[{"kind": "sky"}, {"kind": "sun", "x": 0.5, "y": 0.3, "size": 0.16}, {"kind": "cloud", "x": 0.3, "y": 0.52}],
      [{"kind": "beam", "x": 0.15, "y": 0.2}, {"kind": "prism", "x": 0.5, "y": 0.45, "size": 0.22}, {"kind": "spectrum", "x": 0.5, "y": 0.45}],
      [{"kind": "wave", "y": 0.38}, {"kind": "wave", "y": 0.55, "size": 0.5}],
      [{"kind": "molecules", "x": 0.5, "y": 0.42, "size": 0.3}, {"kind": "rays", "x": 0.5, "y": 0.42}],
      [{"kind": "planet", "x": 0.5, "y": 0.5, "size": 0.36}, {"kind": "stars"}],
      [{"kind": "horizon"}, {"kind": "sun", "x": 0.5, "y": 0.58, "size": 0.14}]]),
    (("espace", "planète", "planete", "lune", "mars", "étoile", "etoile", "galaxie"),
     [[{"kind": "stars"}, {"kind": "planet", "x": 0.5, "y": 0.42, "size": 0.4}], [{"kind": "stars"}, {"kind": "orb", "x": 0.5, "y": 0.4, "size": 0.2}, {"kind": "ring", "x": 0.5, "y": 0.4}]]),
    (("argent", "économie", "economie", "bourse", "prix", "salaire"),
     [[{"kind": "bars"}, {"kind": "arrow"}], [{"kind": "grid"}, {"kind": "orb", "x": 0.5, "y": 0.4}]]),
    (("ville", "maison", "architecture", "immobilier"),
     [[{"kind": "city"}, {"kind": "sun", "x": 0.7, "y": 0.3, "size": 0.1}], [{"kind": "grid"}, {"kind": "city"}]]),
    (("montagne", "nature", "forêt", "foret", "climat", "mer", "océan", "ocean"),
     [[{"kind": "sky"}, {"kind": "mountains"}, {"kind": "sun", "x": 0.7, "y": 0.28, "size": 0.1}], [{"kind": "wave", "y": 0.5}, {"kind": "horizon"}]]),
]
_GENERIC_PROPS = [
    [{"kind": "orb", "x": 0.5, "y": 0.42, "size": 0.24}, {"kind": "ring", "x": 0.5, "y": 0.42}],
    [{"kind": "grid"}, {"kind": "eye", "x": 0.5, "y": 0.42, "size": 0.26}],
    [{"kind": "rays", "x": 0.5, "y": 0.4}, {"kind": "orb", "x": 0.5, "y": 0.4, "size": 0.14}],
    [{"kind": "wave", "y": 0.42}, {"kind": "arrow"}],
    [{"kind": "stars"}, {"kind": "planet", "x": 0.5, "y": 0.45, "size": 0.3}],
]


def demo_shots(subject: str, sentences: list[dict]) -> list[dict]:
    """Plans locaux : extraits de ~10 mots, valeurs de plan mélangées selon le sujet."""
    low = (subject or "").lower()
    sets = next((props for keys, props in _TOPIC_PROPS if any(k in low for k in keys)), _GENERIC_PROPS)
    seed = int(hashlib.sha1((subject or "x").encode()).hexdigest()[:8], 16)
    rng = np.random.default_rng(seed)
    types = list(SHOT_TYPES)
    rng.shuffle(types)
    effects_cycle = [["particles", "flash"], ["dust", "rays"], ["ripple", "glow"], ["sparkle"], ["rays", "highlight"], ["particles", "glow"]]
    sfx_cycle = ["impact", "whoosh", "pop", "shimmer", "whoosh", "click"]
    chunks: list[str] = []
    for s in sentences:
        words = _words(s["display_text"])
        n = max(1, int(np.ceil(len(words) / 11)))
        size = int(np.ceil(len(words) / n))
        for k in range(0, len(words), size):
            chunks.append(" ".join(words[k:k + size]))
    raw = []
    for i, chunk in enumerate(chunks):
        strong = [w.strip(",.?!:;«»") for w in _words(chunk) if len(w) > 5]
        raw.append({
            "narration": chunk,
            "shot": "wide" if i == 0 else types[i % len(types)],
            "move": "push_in" if i == 0 else MOVES[(i * 3 + seed) % len(MOVES)],
            "scene": sets[i % len(sets)],
            "onscreen": " ".join(strong[:2]).upper() if i else "",
            "effects": effects_cycle[i % len(effects_cycle)],
            "sfx": sfx_cycle[i % len(sfx_cycle)],
            "transition": ["cut", "flash", "whip", "dissolve", "zoom"][i % 5] if i else "zoom",
        })
    return raw

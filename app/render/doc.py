"""Rendu « Documentaire HD » : un univers par sujet, plans cinéma, caméra en mouvement,
effets synchronisés sur les mots, sous-titres cinétiques. 1080×1920, 30 i/s.

Chaque plan a une plaque (image générée pour ce plan, ou décor vectoriel dessiné à partir
des accessoires choisis par le LLM). La caméra recadre cette plaque selon la valeur de plan
(large, moyen, gros plan, insert, plongée, contre-plongée, écran partagé, travelling) et le
mouvement demandé (avant, arrière, panoramique, bascule, orbite), avec inertie.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

from app.imagery import PLATE_H, PLATE_W, source_index

W, H, FPS = 1080, 1920, 30
SUB_BOTTOM_LIMIT = 1560
FONT_DIR = Path(__file__).resolve().parent / "fonts"
_FALLBACK_FONTS = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
]
_fonts: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(size: int, weight: str = "Bold") -> ImageFont.FreeTypeFont:
    key = (weight, int(size))
    if key not in _fonts:
        path = FONT_DIR / f"Poppins-{weight}.ttf"
        if not path.exists():
            path = next((Path(p) for p in _FALLBACK_FONTS if Path(p).exists()), None)
        _fonts[key] = ImageFont.truetype(str(path), int(size))
    return _fonts[key]


def rgb(value, fallback=(255, 255, 255)) -> tuple[int, int, int]:
    if isinstance(value, str) and len(value) == 7 and value.startswith("#"):
        try:
            return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
        except ValueError:
            return fallback
    return fallback


def _mix(a, b, f):
    return tuple(int(a[i] + (b[i] - a[i]) * f) for i in range(3))


def ease(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return 0.5 - 0.5 * math.cos(math.pi * p)


def ease_out(p: float) -> float:
    p = min(1.0, max(0.0, p))
    return 1 - (1 - p) ** 3


def spring(tau: float) -> float:
    """1 → 0 avec un léger rebond (inertie)."""
    if tau <= 0:
        return 1.0
    return math.exp(-7.0 * tau) * math.cos(11.0 * tau)


# ------------------------------------------------------------------ décors vectoriels

def _vgrad(w: int, h: int, colors: list) -> Image.Image:
    ys = np.linspace(0, 1, h, dtype=np.float32)
    stops = np.linspace(0, 1, len(colors))
    cols = np.stack([np.interp(ys, stops, [c[k] for c in colors]) for k in range(3)], axis=1)
    return Image.fromarray(np.repeat(cols[:, None, :], w, axis=1).astype(np.uint8), "RGB")


def _glow(base: Image.Image, cx: float, cy: float, radius: float, color, strength: float = 0.9, power: float = 2.2) -> None:
    """Halo radial additif, calculé seulement dans sa boîte."""
    r = int(radius)
    x0, y0 = max(0, int(cx - r)), max(0, int(cy - r))
    x1, y1 = min(base.width, int(cx + r)), min(base.height, int(cy + r))
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    d = np.sqrt((xx - cx) ** 2 + (yy - cy) ** 2) / max(1.0, radius)
    a = np.clip(1 - d, 0, 1) ** power * strength
    region = np.asarray(base.crop((x0, y0, x1, y1)), dtype=np.float32)
    col = np.array(color, np.float32)
    region = region + a[..., None] * (col - region * 0.35)
    base.paste(Image.fromarray(np.clip(region, 0, 255).astype(np.uint8), "RGB"), (x0, y0))


def _sphere(base: Image.Image, cx: float, cy: float, r: float, color, light=(-0.4, -0.5)) -> None:
    x0, y0 = max(0, int(cx - r)), max(0, int(cy - r))
    x1, y1 = min(base.width, int(cx + r) + 1), min(base.height, int(cy + r) + 1)
    if x1 <= x0 or y1 <= y0:
        return
    yy, xx = np.mgrid[y0:y1, x0:x1].astype(np.float32)
    nx, ny = (xx - cx) / r, (yy - cy) / r
    d2 = nx ** 2 + ny ** 2
    inside = d2 <= 1
    nz = np.sqrt(np.clip(1 - d2, 0, 1))
    lx, ly = light
    lz = math.sqrt(max(0.0, 1 - lx * lx - ly * ly))
    lam = np.clip(nx * lx + ny * ly + nz * lz, 0, 1)
    spec = lam ** 24
    col = np.array(color, np.float32)
    shade = col[None, None, :] * (0.28 + 0.78 * lam[..., None]) + 255 * 0.55 * spec[..., None]
    edge = np.clip((1 - np.sqrt(d2)) * r / 1.5, 0, 1)[..., None]  # bord lissé
    region = np.asarray(base.crop((x0, y0, x1, y1)), dtype=np.float32)
    out = region * (1 - edge * inside[..., None]) + np.clip(shade, 0, 255) * edge * inside[..., None]
    base.paste(Image.fromarray(np.clip(out, 0, 255).astype(np.uint8), "RGB"), (x0, y0))


def draw_scene(shot: dict, art: dict, w: int = PLATE_W, h: int = PLATE_H) -> Image.Image:
    """Décor vectoriel HD propre au plan (repli quand aucune image n'est générée)."""
    pal = {k: rgb(v) for k, v in ((art or {}).get("palette") or {}).items()}
    bg = pal.get("bg", (10, 12, 24))
    mid = pal.get("mid", (30, 40, 70))
    accent = rgb(shot.get("accent"), pal.get("accent", (255, 200, 80)))
    accent2 = pal.get("accent2", (120, 200, 255))
    ink = pal.get("ink", (245, 245, 250))
    cols = [rgb(c) for c in (shot.get("bg") or []) if c] or [bg, mid, bg]
    if len(cols) == 1:
        cols = [cols[0], _mix(cols[0], (0, 0, 0), 0.5)]
    img = _vgrad(w, h, cols)
    props = shot.get("scene") or []
    for prop in props:
        if prop["kind"] == "sky":
            c1 = rgb(prop.get("color"), (26, 92, 200))
            c2 = rgb(prop.get("color2"), (170, 214, 255))
            img = _vgrad(w, h, [_mix(c1, (0, 0, 0), 0.35), c1, c2])
    rng = np.random.default_rng(int(shot.get("index", 0)) * 7 + 3)
    for prop in props:
        kind = prop["kind"]
        x = prop.get("x", 0.5) * w
        y = prop.get("y", 0.45) * h
        size = prop.get("size", 0.25) * w
        col = rgb(prop.get("color"), accent)
        col2 = rgb(prop.get("color2"), accent2)
        layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        if kind == "sky":
            continue
        if kind == "sun":
            c = rgb(prop.get("color"), (255, 226, 150))
            _glow(img, x, y, size * 3.2, c, 0.55, 1.6)
            _glow(img, x, y, size * 1.4, c, 0.9, 1.2)
            d.ellipse([x - size * 0.55, y - size * 0.55, x + size * 0.55, y + size * 0.55], fill=(*_mix(c, (255, 255, 255), 0.6), 255))
        elif kind == "beam":
            tx, ty = w * 0.5, h * 0.45
            ang = math.atan2(ty - y, tx - x)
            nx, ny = -math.sin(ang), math.cos(ang)
            far = (x + math.cos(ang) * w * 2, y + math.sin(ang) * w * 2)
            for width, alpha in ((size * 0.5, 40), (size * 0.25, 80), (size * 0.08, 200)):
                d.polygon([(x + nx * width * 0.2, y + ny * width * 0.2), (x - nx * width * 0.2, y - ny * width * 0.2),
                           (far[0] - nx * width, far[1] - ny * width), (far[0] + nx * width, far[1] + ny * width)],
                          fill=(255, 250, 235, alpha))
        elif kind == "prism":
            s = size
            pts = [(x, y - s * 0.62), (x - s * 0.62, y + s * 0.42), (x + s * 0.62, y + s * 0.42)]
            d.polygon(pts, fill=(220, 240, 255, 70), outline=(255, 255, 255, 230))
            d.line(pts + [pts[0]], fill=(255, 255, 255, 235), width=max(3, int(s * 0.02)))
            d.polygon([(x, y - s * 0.62), (x - s * 0.2, y + s * 0.42), (x + s * 0.1, y + s * 0.42)], fill=(255, 255, 255, 40))
        elif kind == "spectrum":
            bands = [(255, 60, 60), (255, 150, 40), (255, 230, 60), (80, 220, 100), (60, 170, 255), (70, 90, 255), (160, 80, 255)]
            ox, oy = x + size * 0.15, y
            spread = 0.5
            for k, c in enumerate(bands):
                a0 = -spread / 2 + spread * k / len(bands)
                a1 = a0 + spread / len(bands)
                L = w * 1.2
                d.polygon([(ox, oy), (ox + L * math.cos(a0), oy + L * math.sin(a0)), (ox + L * math.cos(a1), oy + L * math.sin(a1))], fill=(*c, 150))
        elif kind == "wave":
            amp = prop.get("size", 0.06) * h * 0.5 if prop.get("size", 0.06) < 0.3 else h * 0.03
            lam = w / (2.0 + 6.0 * prop.get("x", 0.5))
            pts = [(px, y + amp * math.sin(2 * math.pi * px / lam)) for px in range(-20, w + 20, 6)]
            d.line(pts, fill=(*col, 60), width=34, joint="curve")
            d.line(pts, fill=(*col, 255), width=10, joint="curve")
        elif kind == "molecules":
            n = 7
            centers = []
            for k in range(n):
                ang = 2 * math.pi * k / n + rng.uniform(-0.3, 0.3)
                rad = size * rng.uniform(0.4, 1.0)
                centers.append((x + math.cos(ang) * rad, y + math.sin(ang) * rad * 1.1, size * rng.uniform(0.12, 0.2)))
            img.paste(Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB"))
            layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            dd = ImageDraw.Draw(img, "RGBA")
            for k in range(0, n, 2):
                (ax, ay, _), (bx, by, _) = centers[k], centers[(k + 1) % n]
                dd.line([(ax, ay), (bx, by)], fill=(*ink, 120), width=10)
            for k, (cx, cy, r) in enumerate(centers):
                _sphere(img, cx, cy, r, col if k % 2 else col2)
            continue
        elif kind == "planet":
            c = rgb(prop.get("color"), (40, 110, 220))
            _glow(img, x, y, size * 0.72, rgb(prop.get("color2"), (120, 190, 255)), 0.9, 1.4)
            _sphere(img, x, y, size * 0.5, c, light=(-0.6, -0.4))
            continue
        elif kind == "horizon":
            c = rgb(prop.get("color"), _mix(bg, (0, 0, 0), 0.5))
            base_y = prop.get("y", 0.72) * h
            pts = [(0, h)] + [(px, base_y + 40 * math.sin(px / 170.0) + 24 * math.sin(px / 61.0)) for px in range(0, w + 30, 30)] + [(w, h)]
            d.polygon(pts, fill=(*c, 255))
        elif kind == "orb":
            _glow(img, x, y, size * 1.6, col, 0.6, 1.8)
            _sphere(img, x, y, size * 0.5, col)
            continue
        elif kind == "ring":
            for k in range(3):
                rr = size * (0.8 + 0.35 * k)
                d.ellipse([x - rr, y - rr * 0.36, x + rr, y + rr * 0.36], outline=(*col2, 200 - 50 * k), width=6)
        elif kind == "rays":
            for k in range(16):
                a0 = 2 * math.pi * k / 16
                a1 = a0 + math.pi / 32
                L = w * 1.5
                d.polygon([(x, y), (x + L * math.cos(a0), y + L * math.sin(a0)), (x + L * math.cos(a1), y + L * math.sin(a1))], fill=(*col, 26))
        elif kind == "stars":
            for _ in range(140):
                sx, sy = rng.uniform(0, w), rng.uniform(0, h * 0.75)
                rr = rng.uniform(1.2, 3.6)
                d.ellipse([sx - rr, sy - rr, sx + rr, sy + rr], fill=(255, 255, 255, int(rng.uniform(90, 255))))
        elif kind == "cloud":
            c = rgb(prop.get("color"), (255, 255, 255))
            for k in range(6):
                cx = x + rng.uniform(-1, 1) * size * 0.9
                cy = y + rng.uniform(-0.25, 0.25) * size
                rr = size * rng.uniform(0.35, 0.6)
                d.ellipse([cx - rr, cy - rr * 0.7, cx + rr, cy + rr * 0.7], fill=(*c, 120))
        elif kind == "mountains":
            for k, shade in enumerate((0.25, 0.45, 0.7)):
                c = _mix(col2, bg, shade)
                base_y = h * (0.62 + 0.08 * k)
                pts = [(0, h)]
                px = -100
                while px < w + 200:
                    peak = base_y - rng.uniform(120, 380) / (k + 1)
                    pts += [(px, base_y), (px + 160, peak)]
                    px += 320
                pts += [(w, h)]
                d.polygon(pts, fill=(*c, 255))
        elif kind == "city":
            px = -10
            while px < w:
                bw = rng.uniform(70, 150)
                bh = rng.uniform(260, 760)
                c = _mix(bg, (0, 0, 0), 0.4)
                d.rectangle([px, h * 0.78 - bh, px + bw, h], fill=(*c, 255))
                for wy in range(int(h * 0.78 - bh + 30), int(h * 0.78), 46):
                    for wx in range(int(px + 14), int(px + bw - 18), 30):
                        if rng.random() < 0.35:
                            d.rectangle([wx, wy, wx + 12, wy + 20], fill=(*col, 210))
                px += bw + 8
        elif kind == "bars":
            vals = rng.uniform(0.3, 1.0, 5)
            vals.sort()
            for k, v in enumerate(vals):
                bx = w * 0.16 + k * w * 0.15
                d.rounded_rectangle([bx, h * 0.68 - v * h * 0.3, bx + w * 0.1, h * 0.68], radius=14, fill=(*(col if k == 4 else col2), 230))
        elif kind == "arrow":
            pts = [(w * 0.18, h * 0.66), (w * 0.45, h * 0.52), (w * 0.58, h * 0.58), (w * 0.8, h * 0.36)]
            d.line(pts, fill=(*col, 255), width=22, joint="curve")
            d.polygon([(w * 0.84, h * 0.32), (w * 0.72, h * 0.35), (w * 0.81, h * 0.43)], fill=(*col, 255))
        elif kind == "eye":
            d.ellipse([x - size, y - size * 0.5, x + size, y + size * 0.5], fill=(*ink, 235))
            _glow(img, x, y, size * 1.5, col, 0.4, 2)
            d.ellipse([x - size * 0.42, y - size * 0.42, x + size * 0.42, y + size * 0.42], fill=(*col, 255))
            d.ellipse([x - size * 0.18, y - size * 0.18, x + size * 0.18, y + size * 0.18], fill=(10, 10, 14, 255))
        elif kind == "grid":
            hor = h * 0.58
            for k in range(-12, 13):
                d.line([(w / 2 + k * 30, hor), (w / 2 + k * 260, h)], fill=(*col2, 90), width=3)
            for k in range(1, 14):
                yy = hor + (h - hor) * (k / 14) ** 1.8
                d.line([(0, yy), (w, yy)], fill=(*col2, 90), width=3)
        img = Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB")
    # Lumière douce sur le point focal : profondeur.
    fx, fy = shot.get("focus") or [0.5, 0.42]
    _glow(img, fx * w, fy * h, w * 0.7, _mix(accent, (255, 255, 255), 0.5), 0.12, 2.0)
    return img


# ------------------------------------------------------------------ caméra

_SHOT = {  # zoom de base, poids du point focal
    "wide": (1.0, 0.0), "medium": (1.22, 0.5), "close": (1.5, 0.9), "insert": (1.8, 1.0),
    "top": (1.12, 0.3), "low": (1.28, 0.3), "split": (1.3, 0.8), "travelling": (1.32, 0.4),
}


def camera(shot: dict, local: float, tau: float) -> tuple[float, float, float]:
    """(zoom, centre x, centre y) en coordonnées de plaque pour l'instant local ∈ [0,1]."""
    kind = shot.get("shot", "wide")
    move = shot.get("move", "drift")
    z, wf = _SHOT.get(kind, (1.1, 0.3))
    fx, fy = shot.get("focus") or [0.5, 0.42]
    cx = PLATE_W * (0.5 + (fx - 0.5) * wf)
    cy = PLATE_H * (0.5 + (fy - 0.5) * wf)
    p = ease(local)
    if kind == "top":
        cy -= PLATE_H * 0.06 * (1 - p)
    if kind == "low":
        cy += PLATE_H * 0.07 * (1 - p)
    if move == "push_in":
        z *= 1.0 + 0.16 * p
    elif move == "pull_out":
        z *= 1.16 - 0.16 * p
    elif move in ("pan_left", "pan_right"):
        z = max(z, 1.18)
        span = PLATE_W * (1 - 1 / z) * 0.42
        cx += span * (1 - 2 * p) * (1 if move == "pan_left" else -1)
    elif move in ("tilt_up", "tilt_down"):
        z = max(z, 1.12)
        span = PLATE_H * (1 - 1 / z) * 0.4
        cy += span * (1 - 2 * p) * (1 if move == "tilt_up" else -1)
    elif move == "orbit":
        z *= 1.04 + 0.06 * p
        cx += PLATE_W * 0.035 * math.cos(math.pi * p)
        cy += PLATE_H * 0.02 * math.sin(math.pi * p)
    else:  # drift
        z *= 1.03 + 0.04 * p
        cx += PLATE_W * 0.015 * math.sin(math.pi * p)
    if kind == "travelling":
        z = max(z, 1.3)
        cx += PLATE_W * (1 - 1 / z) * 0.4 * (1 - 2 * p)
    # Inertie : petit dépassement à l'entrée du plan.
    if shot.get("transition") == "zoom":
        z *= 1 + 0.22 * max(0.0, 1 - ease_out(tau / 0.4))
    else:
        z *= 1 + 0.025 * spring(tau)
    if "shake" in (shot.get("effects") or []) and tau < 0.35:
        k = (0.35 - tau) / 0.35
        cx += 14 * k * math.sin(tau * 90)
        cy += 10 * k * math.cos(tau * 77)
    return z, cx, cy


def crop_box(z: float, cx: float, cy: float, out_w: int = W, out_h: int = H) -> tuple[float, float, float, float]:
    cw = PLATE_W / max(1.0, z)
    ch = cw * out_h / out_w
    if ch > PLATE_H:
        ch = PLATE_H
        cw = ch * out_w / out_h
    x0 = min(max(0.0, cx - cw / 2), PLATE_W - cw)
    y0 = min(max(0.0, cy - ch / 2), PLATE_H - ch)
    return (x0, y0, x0 + cw, y0 + ch)


# ------------------------------------------------------------------ texte

def _wrap(text: str, face, max_w: int) -> list[str]:
    probe = ImageDraw.Draw(Image.new("L", (8, 8)))
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if probe.textlength(trial, font=face) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def _caption_chunks(words: list[dict]) -> list[dict]:
    chunks, cur = [], []
    probe = ImageDraw.Draw(Image.new("L", (8, 8)))
    face = font(60, "Bold")
    for i, w in enumerate(words):
        cur.append(w)
        text = " ".join(x["w"] for x in cur)
        end = w["w"].rstrip("»\"' ")[-1:] in ".?!:;"
        nxt = words[i + 1] if i + 1 < len(words) else None
        gap = (nxt["s"] - w["e"]) if nxt else 9
        too_long = probe.textlength(text, font=face) > 1500 or len(cur) >= 7
        if end or gap > 0.45 or too_long or nxt is None:
            chunks.append({"words": cur, "t0": cur[0]["s"] - 0.08})
            cur = []
    for a, b in zip(chunks, chunks[1:]):
        a["t1"] = b["t0"]
    if chunks:
        chunks[-1]["t1"] = chunks[-1]["words"][-1]["e"] + 1.2
    return chunks


class DocRenderer:
    def __init__(self, spec: dict):
        self.spec = spec
        self.shots: list[dict] = spec["shots"]
        self.art: dict = spec.get("art") or {}
        self.words: list[dict] = spec.get("words") or []
        self.plates: dict = {int(k): Path(v) for k, v in (spec.get("plates") or {}).items()}
        self.duration = float(spec["duration"])
        pal = self.art.get("palette") or {}
        self.ink = rgb(pal.get("ink"), (250, 250, 252))
        self.chunks = _caption_chunks(self.words)
        hook_n = max(1, int(spec.get("hook_words") or 0))
        self.hook_words = self.words[:hook_n] if self.words else []
        self.hook_end = (self.hook_words[-1]["e"] + 0.35) if self.hook_words else 0.0
        if self.shots:
            # L'accroche reste dans son plan : jamais par-dessus le titre ou les sous-titres du plan suivant.
            self.hook_end = min(self.hook_end, self.shots[0]["t1"] - 0.3)
        self._plate_cache: dict[int, Image.Image] = {}
        self._title_cache: dict[int, Image.Image | None] = {}
        self._prev_last: Image.Image | None = None
        self._cur_index = -1
        self._last: Image.Image | None = None
        self.vignette = self._make_vignette()
        self.word_starts = np.array([w["s"] for w in self.words], np.float32) if self.words else np.zeros(0, np.float32)
        self.sub_bottom = 0

    # -- plaques
    def _make_vignette(self) -> Image.Image:
        yy, xx = np.mgrid[0:H:4, 0:W:4].astype(np.float32)
        d = np.sqrt(((xx - W / 2) / (W * 0.62)) ** 2 + ((yy - H * 0.46) / (H * 0.62)) ** 2)
        v = np.clip(1.08 - 0.55 * d ** 2.2, 0.42, 1.0)
        # Voile sombre doux derrière les sous-titres (lisibilité sur image claire), sans boîte.
        band = np.exp(-((yy - 1400) / 190.0) ** 2)
        v = v * (1 - 0.42 * band)
        small = Image.fromarray((v * 255).astype(np.uint8), "L").resize((W, H), Image.BILINEAR)
        return Image.merge("RGB", (small, small, small))

    def plate(self, index: int) -> Image.Image:
        if index in self._plate_cache:
            return self._plate_cache[index]
        src = source_index(self.shots, index)
        img = None
        path = self.plates.get(src)
        if path and Path(path).exists():
            try:
                img = Image.open(path).convert("RGB")
                if img.size != (PLATE_W, PLATE_H):
                    img = img.resize((PLATE_W, PLATE_H), Image.LANCZOS)
            except Exception:
                img = None
        if img is None:
            shot = dict(self.shots[src])
            if not shot.get("scene"):
                shot["scene"] = [{"kind": "orb", "x": 0.5, "y": 0.42, "size": 0.22}, {"kind": "ring", "x": 0.5, "y": 0.42}]
            img = draw_scene(shot, self.art)
        # Garde au plus trois plaques en mémoire (plan courant, précédent, écran partagé).
        keep = {index, index - 1, index + 1}
        for k in list(self._plate_cache):
            if k not in keep:
                del self._plate_cache[k]
        self._plate_cache[index] = img
        return img

    def _title(self, shot: dict) -> Image.Image | None:
        idx = shot["index"]
        if idx in self._title_cache:
            return self._title_cache[idx]
        text = (shot.get("onscreen") or "").strip().upper()
        counter = shot.get("counter")
        if not text or (idx == 0 and self.hook_words):
            self._title_cache[idx] = None
            return None
        face = font(96, "ExtraBold")
        lines = _wrap(text, face, 900)[:2]
        while face.size > 56 and any(ImageDraw.Draw(Image.new("L", (8, 8))).textlength(l, font=face) > 900 for l in lines):
            face = font(face.size - 8, "ExtraBold")
        lh = int(face.size * 1.12)
        img = Image.new("RGBA", (W, lh * len(lines) + 60), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        accent = rgb(shot.get("accent"), (255, 200, 80))
        for k, line in enumerate(lines):
            y = 20 + k * lh
            d.text((W / 2 + 4, y + 6), line, font=face, fill=(0, 0, 0, 110), anchor="ma")
            d.text((W / 2, y), line, font=face, fill=(*self.ink, 255), anchor="ma")
        bar_w = min(900, max(ImageDraw.Draw(Image.new("L", (8, 8))).textlength(l, font=face) for l in lines))
        d.rounded_rectangle([W / 2 - bar_w / 2, img.height - 26, W / 2 + bar_w / 2, img.height - 14], radius=6, fill=(*accent, 255))
        _ = counter
        self._title_cache[idx] = img
        return img

    # -- images
    def _shot_at(self, t: float) -> dict:
        for shot in self.shots:
            if shot["t0"] <= t < shot["t1"]:
                return shot
        return self.shots[-1]

    def _framed(self, shot: dict, local: float, tau: float) -> Image.Image:
        plate = self.plate(shot["index"])
        if shot.get("shot") == "split":
            other_idx = shot["index"] - 1 if shot["index"] > 0 else min(len(self.shots) - 1, 1)
            other = self.plate(other_idx)
            frame = Image.new("RGB", (W, H), (8, 8, 12))
            z, cx, cy = camera(shot, local, tau)
            half_w = W // 2 - 6
            box_a = crop_box(z * 1.6, cx, cy, half_w, H)
            box_b = crop_box(z * 1.6, PLATE_W / 2, PLATE_H * 0.45, half_w, H)
            frame.paste(other.resize((half_w, H), Image.BILINEAR, box=box_b), (0, 0))
            frame.paste(plate.resize((half_w, H), Image.BILINEAR, box=box_a), (W - half_w, 0))
            grow = ease_out(tau / 0.4)
            d = ImageDraw.Draw(frame)
            d.rectangle([half_w, H / 2 * (1 - grow), W - half_w, H / 2 * (1 + grow)], fill=rgb(shot.get("accent"), (255, 255, 255)))
            return frame
        z, cx, cy = camera(shot, local, tau)
        return plate.resize((W, H), Image.BILINEAR, box=crop_box(z, cx, cy))

    def _focus_screen(self, shot: dict, local: float, tau: float) -> tuple[float, float]:
        fx, fy = shot.get("focus") or [0.5, 0.42]
        if shot.get("shot") == "split":
            return W * 0.75, H * 0.45
        z, cx, cy = camera(shot, local, tau)
        x0, y0, x1, y1 = crop_box(z, cx, cy)
        sx = (fx * PLATE_W - x0) / (x1 - x0) * W
        sy = (fy * PLATE_H - y0) / (y1 - y0) * H
        return min(W - 80, max(80, sx)), min(1300, max(200, sy))

    def _effects(self, frame: Image.Image, shot: dict, t: float, tau: float, local: float) -> None:
        effects = shot.get("effects") or []
        accent = rgb(shot.get("accent"), (255, 200, 80))
        d = ImageDraw.Draw(frame, "RGBA")
        fx, fy = self._focus_screen(shot, local, tau)
        seed = shot["index"] * 131 + 7
        rng = np.random.default_rng(seed)
        in_shot = (self.word_starts >= shot["t0"]) & (self.word_starts < shot["t1"]) if len(self.word_starts) else np.zeros(0, bool)
        onsets = self.word_starts[in_shot] if len(self.word_starts) else np.zeros(0, np.float32)
        past = onsets[onsets <= t]
        since = float(t - past[-1]) if len(past) else 9.0
        if "rays" in effects:
            rot = t * 0.25
            for k in range(14):
                a0 = rot + 2 * math.pi * k / 14
                a1 = a0 + math.pi / 30
                L = 1800
                d.polygon([(fx, fy), (fx + L * math.cos(a0), fy + L * math.sin(a0)), (fx + L * math.cos(a1), fy + L * math.sin(a1))], fill=(*accent, 16))
        if "glow" in effects:
            pulse = math.exp(-since * 5.0)
            r = 170 + 70 * pulse
            for k, a in ((1.0, 9), (0.82, 11), (0.64, 13), (0.46, 16), (0.3, 20)):
                rr = r * k
                d.ellipse([fx - rr, fy - rr, fx + rr, fy + rr], fill=(*accent, int(a * (0.6 + 0.8 * pulse))))
        if "particles" in effects:
            n = 42
            xs = rng.uniform(0, W, n)
            ys0 = rng.uniform(0, H, n)
            sp = rng.uniform(40, 140, n)
            sz = rng.uniform(2.5, 7.5, n)
            ph = rng.uniform(0, 6.28, n)
            for k in range(n):
                y = (ys0[k] - sp[k] * t) % H
                x = xs[k] + 18 * math.sin(t * 0.8 + ph[k])
                a = int(110 + 120 * (0.5 + 0.5 * math.sin(t * 3 + ph[k])))
                s = sz[k]
                d.ellipse([x - s, y - s, x + s, y + s], fill=(*(accent if k % 3 else (255, 255, 255)), a))
        if "dust" in effects:
            n = 90
            xs0 = rng.uniform(0, W, n)
            ys = rng.uniform(0, H * 0.8, n)
            sp = rng.uniform(10, 45, n)
            for k in range(n):
                x = (xs0[k] + sp[k] * t) % W
                y = ys[k] + 6 * math.sin(t + k)
                s = 1.6 + (k % 3)
                d.ellipse([x - s, y - s, x + s, y + s], fill=(255, 255, 255, 70 + (k * 37) % 110))
        if "sparkle" in effects:
            for k, onset in enumerate(onsets):
                age = t - float(onset)
                if 0 <= age < 0.5:
                    g = np.random.default_rng(seed + k)
                    sx = fx + g.uniform(-320, 320)
                    sy = fy + g.uniform(-360, 260)
                    s = 34 * math.sin(math.pi * age / 0.5)
                    d.polygon([(sx, sy - s), (sx + s * 0.22, sy - s * 0.22), (sx + s, sy), (sx + s * 0.22, sy + s * 0.22),
                               (sx, sy + s), (sx - s * 0.22, sy + s * 0.22), (sx - s, sy), (sx - s * 0.22, sy - s * 0.22)],
                              fill=(255, 255, 255, 230))
        if "ripple" in effects:
            triggers = [shot["t0"] + 0.05] + [float(o) for o in onsets[::3]]
            for start in triggers:
                age = t - start
                if 0 <= age < 0.9:
                    r = 60 + 520 * ease_out(age / 0.9)
                    a = int(200 * (1 - age / 0.9))
                    d.ellipse([fx - r, fy - r, fx + r, fy + r], outline=(*accent, a), width=6)
        if "counter" in effects and isinstance(shot.get("counter"), dict):
            c = shot["counter"]
            try:
                a, b = float(c.get("from", 0)), float(c.get("to", 100))
            except (TypeError, ValueError):
                a, b = 0.0, 100.0
            val = a + (b - a) * ease_out(local / 0.8)
            txt = f"{val:,.0f}".replace(",", " ") + str(c.get("suffix") or "")
            face = font(150, "ExtraBold")
            d.text((W / 2 + 5, 760 + 7), txt, font=face, fill=(0, 0, 0, 120), anchor="mm")
            d.text((W / 2, 760), txt, font=face, fill=(*self.ink, 255), anchor="mm")

    def _titles(self, frame: Image.Image, shot: dict, tau: float) -> None:
        title = self._title(shot)
        if title is None or tau < 0.12:
            return
        p = ease_out((tau - 0.12) / 0.32)
        scale = 0.82 + 0.18 * p + 0.04 * spring(max(0.0, tau - 0.44))
        tw, th = int(title.width * scale), int(title.height * scale)
        img = title.resize((tw, th), Image.BILINEAR)
        if p < 1:
            alpha = img.getchannel("A").point(lambda v: int(v * p))
            img.putalpha(alpha)
        y = 250 - int(20 * (1 - p))
        if "highlight" in (shot.get("effects") or []):
            accent = rgb(shot.get("accent"), (255, 200, 80))
            sweep = ease_out((tau - 0.3) / 0.5)
            if sweep > 0:
                d = ImageDraw.Draw(frame, "RGBA")
                x0 = (W - tw) // 2 + int(tw * 0.08)
                d.rounded_rectangle([x0, y + th * 0.18, x0 + int(tw * 0.84 * sweep), y + th * 0.78], radius=22, fill=(*accent, 80))
        frame.paste(img, ((W - tw) // 2, y), img)

    def _hook(self, frame: Image.Image, t: float) -> None:
        if not self.hook_words or t > self.hook_end + 0.3:
            return
        fade = 1.0 if t <= self.hook_end else max(0.0, 1 - (t - self.hook_end) / 0.3)
        face = font(104, "ExtraBold")
        words = self.hook_words
        lines = _wrap(" ".join(w["w"] for w in words), face, 920)
        d = ImageDraw.Draw(frame, "RGBA")
        lh = int(face.size * 1.18)
        top = 760 - lh * len(lines) / 2
        accent = rgb(self.shots[0].get("accent"), (255, 200, 80))
        key = max(range(len(words)), key=lambda k: len(words[k]["w"].strip("?!.,")))
        k = 0
        for li, line in enumerate(lines):
            toks = line.split()
            widths = [d.textlength(tok, font=face) for tok in toks]
            gap = d.textlength(" ", font=face)
            x = (W - (sum(widths) + gap * (len(toks) - 1))) / 2
            y = top + li * lh
            for tok, wdt in zip(toks, widths):
                w = words[min(k, len(words) - 1)]
                age = t - (w["s"] - 0.12)
                if age > 0:
                    p = ease_out(age / 0.22)
                    lift = 26 * (1 - p)
                    a = int(255 * p * fade)
                    col = accent if k == key else self.ink
                    d.text((x + 5, y + lift + 7), tok, font=face, fill=(0, 0, 0, int(a * 0.45)))
                    d.text((x, y + lift), tok, font=face, fill=(*col, a))
                x += wdt + gap
                k += 1

    def _captions(self, frame: Image.Image, t: float, shot: dict) -> None:
        if t < self.hook_end:
            return
        chunk = next((c for c in self.chunks if c["t0"] <= t < c["t1"]), None)
        if not chunk or chunk["words"][0]["s"] < self.hook_end - 0.3:
            return
        face = font(60, "Bold")
        d = ImageDraw.Draw(frame, "RGBA")
        words = chunk["words"]
        text = " ".join(w["w"] for w in words)
        lines = _wrap(text, face, 820)[:2]
        lh = 88
        bottom_center = 1400
        top = bottom_center - lh * len(lines) / 2
        accent = rgb(shot.get("accent"), (255, 200, 80))
        active = max([k for k, w in enumerate(words) if w["s"] <= t] or [-1])
        appear = ease_out((t - chunk["t0"]) / 0.18)
        k = 0
        for li, line in enumerate(lines):
            toks = line.split()
            widths = [d.textlength(tok, font=face) for tok in toks]
            gap = d.textlength(" ", font=face) + 12
            x = (W - (sum(widths) + gap * (len(toks) - 1))) / 2
            y = top + li * lh + 14 * (1 - appear)
            for tok, wdt in zip(toks, widths):
                if k == active:
                    age = t - words[k]["s"]
                    grow = 4 * spring(age)
                    d.rounded_rectangle([x - 9 - grow, y - 2 - grow, x + wdt + 9 + grow, y + 76 + grow], radius=16, fill=(*accent, 235))
                    d.text((x, y), tok, font=face, fill=(12, 12, 16, 255))
                else:
                    a = 255 if k < active else 175
                    d.text((x, y), tok, font=face, fill=(*self.ink, int(a * appear)), stroke_width=3, stroke_fill=(0, 0, 0, int(150 * appear)))
                x += wdt + gap
                k += 1
        self.sub_bottom = int(top + lh * len(lines) + 10)

    def frame(self, t: float) -> Image.Image:
        shot = self._shot_at(t)
        length = max(0.001, shot["t1"] - shot["t0"])
        tau = t - shot["t0"]
        local = tau / length
        if shot["index"] != self._cur_index:
            self._prev_last = self._last
            self._cur_index = shot["index"]
        frame = self._framed(shot, local, tau)
        transition = shot.get("transition")
        if transition == "whip" and tau < 0.2 and shot["index"] > 0:
            k = 1 - tau / 0.2
            small = frame.resize((max(8, int(W / (1 + 30 * k))), H), Image.BILINEAR)
            frame = small.resize((W, H), Image.BILINEAR)
        if transition == "dissolve" and tau < 0.35 and self._prev_last is not None:
            frame = Image.blend(self._prev_last, frame, ease(tau / 0.35))
        frame = ImageChops.multiply(frame, self.vignette)
        self._effects(frame, shot, t, tau, local)
        if (transition == "flash" or "flash" in (shot.get("effects") or [])) and tau < 0.22 and t > 0.05:
            frame = Image.blend(frame, Image.new("RGB", (W, H), (255, 255, 255)), 0.75 * (1 - tau / 0.22))
        if shot["index"] == 0 and tau < 0.25:  # accroche : ouverture au blanc chaud, mouvement immédiat
            frame = Image.blend(frame, Image.new("RGB", (W, H), (255, 255, 255)), 0.5 * (1 - tau / 0.25))
        self._hook(frame, t)
        self._titles(frame, shot, tau)
        self._captions(frame, t, shot)
        # Barre de progression fine (rétention), au-dessus de la zone basse TikTok.
        d = ImageDraw.Draw(frame, "RGBA")
        d.rounded_rectangle([90, 1528, W - 90, 1534], radius=3, fill=(255, 255, 255, 50))
        d.rounded_rectangle([90, 1528, 90 + (W - 180) * min(1.0, t / self.duration), 1534], radius=3, fill=(*rgb(shot.get("accent"), (255, 200, 80)), 220))
        self._last = frame
        return frame

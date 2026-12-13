"""Moteur 1080×1920. Un univers par sujet, plans différents, sous-titres hauts."""

from __future__ import annotations

import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from app.config import RENDER_PRESET
from app.render.bit8 import render_bit8

W, H, FPS = 1080, 1920, 30
SUB_BOTTOM_LIMIT = 1560
LAST = {"sub_bottom": 0}

_BOLD = [
    "/usr/share/fonts/truetype/macos/Inter-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
]
_REG = [
    "/usr/share/fonts/truetype/macos/Inter-Regular.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
]
_font_cache: dict[tuple[int, bool], ImageFont.FreeTypeFont] = {}


def _font_path(bold: bool) -> str:
    for path in (_BOLD if bold else _REG):
        if Path(path).exists():
            return path
    raise RuntimeError("aucune police sans trouvée")


def font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    size = max(12, int(size))
    key = (size, bold)
    if key not in _font_cache:
        _font_cache[key] = ImageFont.truetype(_font_path(bold), size)
    return _font_cache[key]


def rgb(value, fallback=(255, 255, 255)) -> tuple[int, int, int]:
    if isinstance(value, str) and len(value) == 7 and value.startswith("#"):
        return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
    return fallback


def palette_of(universe: dict) -> dict:
    raw = (universe or {}).get("palette") or {}
    base = {
        "bg": "#0c0c18", "mid": "#24243f", "accent": "#7c6bff",
        "accent2": "#ff5a8a", "ink": "#f6f6ff", "gold": "#ffe08a",
    }
    base.update({k: v for k, v in raw.items() if isinstance(v, str)})
    return {k: rgb(v) for k, v in base.items()}


def _gradient(colors: list[tuple[int, int, int]]) -> Image.Image:
    h, w = H, W
    ys = np.linspace(0, 1, h)
    cols = np.zeros((h, 3), np.float32)
    stops = np.linspace(0, 1, len(colors))
    for channel in range(3):
        cols[:, channel] = np.interp(ys, stops, [c[channel] for c in colors])
    arr = np.repeat(cols[:, None, :], w, axis=1).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def _paper() -> Image.Image:
    rng = np.random.default_rng(4)
    base = np.array([247, 247, 245], np.int16)
    noise = rng.integers(-8, 9, size=(H, W, 1), dtype=np.int16)
    arr = np.clip(base + noise, 0, 255).astype(np.uint8)
    return Image.fromarray(arr, "RGB")


def _shot_at(shots: list[dict], t: float) -> dict:
    for shot in shots:
        if shot["t0"] <= t < shot["t1"] + 1e-6:
            return shot
    return shots[-1]


def _span_at(spans: list[dict], t: float) -> dict | None:
    for span in spans:
        if span["t0"] <= t <= span["t1"] + 0.02:
            return span
    return spans[-1] if spans else None


def _wrap(draw: ImageDraw.ImageDraw, text: str, face, max_w: int) -> list[str]:
    words = (text or "").split()
    lines, cur = [], ""
    for word in words:
        trial = (cur + " " + word).strip()
        if draw.textlength(trial, font=face) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines[:3]


def draw_subtitles(img: Image.Image, spans: list[dict], t: float, style: str) -> None:
    span = _span_at(spans, t)
    if not span:
        return
    words = (span.get("display_text") or "").split()
    if not words:
        return
    duration = max(0.05, span["t1"] - span["t0"])
    index = min(len(words) - 1, int(((t - span["t0"]) / duration) * len(words)))
    if len(words) > 8:
        start = max(0, index - 3)
        words = words[start:start + 7]
        index = index - start
    draw = ImageDraw.Draw(img, "RGBA")
    face = font(54 if style != "dimensions" else 48, True)
    lines = _wrap(draw, " ".join(words), face, 900)
    # Recalcule le mot actif après la césure visuelle : on redessine mot à mot.
    line_h = 72
    block_h = line_h * len(lines)
    center = 1410 if style == "dimensions" else 1450
    top = center - block_h / 2
    ink = (17, 17, 17) if style == "dimensions" else (255, 255, 255)
    dim = (120, 120, 120) if style == "dimensions" else (196, 196, 210)
    hot = (217, 38, 38) if style == "dimensions" else (255, 203, 72)
    if style != "dimensions":
        draw.rounded_rectangle([90, top - 28, W - 90, top + block_h + 18], radius=28, fill=(8, 8, 16, 170))
    # Remet les mots dans l'ordre pour le surlignage.
    shown = " ".join(lines).split()
    cursor_word = 0
    for li, line in enumerate(lines):
        tokens = line.split()
        widths = [draw.textlength(tok, font=face) for tok in tokens]
        gap = draw.textlength(" ", font=face)
        total = sum(widths) + gap * (len(tokens) - 1)
        x = (W - total) / 2
        y = top + li * line_h
        for tok, width in zip(tokens, widths):
            color = hot if cursor_word == min(index, len(shown) - 1) else (ink if cursor_word < index else dim)
            draw.text((x, y), tok, font=face, fill=color)
            x += width + gap
            cursor_word += 1
    LAST["sub_bottom"] = int(top + block_h + 18)


def _motif(draw: ImageDraw.ImageDraw, motif: str, pal: dict, camera: str, t: float) -> None:
    accent, accent2, ink, gold = pal["accent"], pal["accent2"], pal["ink"], pal["gold"]
    pulse = 0.5 + 0.5 * math.sin(t * 2.2)
    scale = {"wide": 1.0, "medium": 1.05, "close": 1.45, "top": 0.85, "low": 1.2, "split": 0.78, "drift": 1.0}.get(camera, 1.0)
    cy = {"wide": 980, "medium": 1040, "close": 860, "top": 1000, "low": 760, "split": 1180, "drift": 1080}.get(camera, 980)
    if camera == "split":
        draw.rectangle([40, 760, 520, 1500], fill=tuple(int(c * 0.7) for c in accent))
        draw.rectangle([560, 760, 1040, 1500], fill=tuple(int(c * 0.55) for c in accent2))
    if motif == "skyline":
        rng = np.random.default_rng(9)
        x = -20
        while x < 1120:
            bw = int(rng.integers(70, 150))
            bh = int(rng.integers(180, 520) * scale)
            draw.rectangle([x, cy + 200 - bh, x + bw, cy + 200], fill=(12, 8, 28))
            if rng.random() < 0.5:
                draw.rectangle([x + 8, cy + 180 - bh, x + bw - 8, cy + 188 - bh], fill=accent if rng.random() < 0.5 else accent2)
            x += bw - 6
        draw.ellipse([80, 220, 360, 500], fill=gold)
    elif motif == "lab":
        draw.polygon([(180, cy + 280), (540, cy - 40), (900, cy + 280)], outline=accent2)
        for i, ox in enumerate((-180, 0, 180)):
            s = 70 * scale
            y = cy - 20 + (i % 2) * 30
            draw.rounded_rectangle([540 + ox - s, y - s, 540 + ox + s, y + s], radius=18, outline=accent, width=6)
        draw.ellipse([470, 300, 610, 440], outline=accent2, width=8)
    elif motif == "space":
        draw.ellipse([250, cy - 220, 830, cy + 280], fill=accent)
        draw.ellipse([300, cy - 160, 760, cy + 180], fill=pal["mid"])
        draw.arc([120, cy - 40, 960, cy + 160], 200, 340, fill=gold, width=10)
        rng = np.random.default_rng(2)
        for _ in range(40):
            sx, sy = int(rng.integers(40, 1040)), int(rng.integers(160, 700))
            draw.ellipse([sx, sy, sx + 4, sy + 4], fill=ink)
    elif motif == "sport":
        draw.ellipse([390, cy - 80, 690, cy + 220], outline=ink, width=8)
        draw.arc([390, cy - 80, 690, cy + 220], 300, 60, fill=accent, width=8)
        draw.rounded_rectangle([160, 280, 920, 460], radius=24, outline=gold, width=6)
        draw.line([(160, 1280), (920, 980)], fill=accent, width=10)
    elif motif == "food":
        draw.ellipse([220, cy - 40, 860, cy + 280], fill=accent2)
        draw.ellipse([300, cy + 10, 780, cy + 220], fill=accent)
        draw.rounded_rectangle([470, cy - 260, 610, cy - 20], radius=40, fill=gold)
        draw.arc([500, cy - 340, 580, cy - 240], 200, 340, fill=ink, width=4)
    elif motif == "dossier":
        for i, shift in enumerate((40, 0, -30)):
            draw.rounded_rectangle([240 + shift, cy - 220 + i * 28, 840 + shift, cy + 80 + i * 28], radius=16, fill=(255, 248, 236) if i == 2 else accent2)
        draw.ellipse([700, cy - 80, 820, cy + 40], outline=accent, width=8)
        draw.polygon([(180, cy + 40), (180, cy + 220), (280, cy + 130)], fill=accent)
    elif motif == "chart":
        heights = [180, 280, 240, 360, 420]
        for i, bh in enumerate(heights):
            bh = int(bh * (0.75 + 0.25 * pulse) * scale)
            x = 180 + i * 150
            draw.rounded_rectangle([x, cy + 200 - bh, x + 90, cy + 200], radius=12, fill=accent if i < 4 else gold)
        draw.line([(140, cy + 210), (980, cy + 210)], fill=ink, width=4)
    elif motif == "nature":
        draw.ellipse([680, 180, 980, 480], fill=gold)
        draw.polygon([(0, cy + 280), (280, cy - 80), (520, cy + 280)], fill=accent)
        draw.polygon([(360, cy + 300), (700, cy - 160), (1040, cy + 300)], fill=accent2)
        draw.rectangle([80, cy + 40, 200, cy + 300], fill=(40, 50, 40))
    elif motif == "waves":
        rng = np.random.default_rng(11)
        for i in range(7):
            cx = int(160 + (i * 130 + 40 * math.sin(t + i)) % 900)
            cyi = int(420 + i * 90)
            rad = int(70 + 40 * math.sin(t * 0.8 + i))
            color = accent if i % 2 == 0 else accent2
            draw.ellipse([cx - rad, cyi - rad, cx + rad, cyi + rad], outline=color, width=8)
        draw.arc([120, 980, 960, 1500], 200, 340, fill=gold, width=12)
    elif motif == "product":
        draw.rounded_rectangle([300, cy - 260, 780, cy + 220], radius=36, fill=accent2)
        draw.rounded_rectangle([340, cy - 200, 740, cy + 40], radius=24, fill=pal["bg"])
        draw.rounded_rectangle([390, cy + 80, 690, cy + 170], radius=28, fill=accent)
    else:
        draw.ellipse([180, cy - 260, 620, cy + 180], outline=accent, width=16)
        draw.ellipse([460, cy - 80, 940, cy + 340], outline=accent2, width=16)
        draw.rectangle([140, 300, 940, 318], fill=gold)


def _headline_block(draw, shot, pal, camera: str) -> None:
    headline = (shot.get("headline") or "").upper()
    if not headline:
        return
    size = {"close": 132, "wide": 96, "low": 110, "top": 78, "split": 84, "medium": 92, "drift": 86}.get(camera, 92)
    y = {"close": 620, "wide": 430, "low": 1040, "top": 250, "split": 340, "medium": 500, "drift": 280}.get(camera, 460)
    face = font(size, True)
    while face.size > 40 and draw.textlength(headline, font=face) > 920:
        size -= 6
        face = font(size, True)
    draw.text((W / 2, y), headline, font=face, fill=pal["ink"], anchor="mm")


def _stickman(draw, x, y, t, scale=1.0):
    ink = (17, 17, 17)
    s = scale
    bob = math.sin(t * 3) * 6
    y = y + bob
    r = 34 * s
    draw.ellipse([x - r, y - 150 * s, x + r, y - 150 * s + 2 * r], fill=ink)
    draw.ellipse([x - 14 * s, y - 132 * s, x - 4 * s, y - 120 * s], fill=(255, 255, 255))
    draw.ellipse([x + 4 * s, y - 132 * s, x + 14 * s, y - 120 * s], fill=(255, 255, 255))
    draw.line([(x, y - 84 * s), (x, y + 10 * s)], fill=ink, width=int(16 * s))
    arm = math.sin(t * 2.4) * 0.6
    draw.line([(x, y - 60 * s), (x - 70 * s, y - 10 * s + arm * 40), (x - 90 * s, y + 30 * s)], fill=ink, width=int(12 * s), joint="curve")
    draw.line([(x, y - 60 * s), (x + 74 * s, y - 30 * s - arm * 20)], fill=ink, width=int(12 * s))
    draw.line([(x, y + 10 * s), (x - 36 * s, y + 110 * s)], fill=ink, width=int(14 * s))
    draw.line([(x, y + 10 * s), (x + 40 * s, y + 110 * s)], fill=ink, width=int(14 * s))


def _plate(style: str, universe: dict, shot: dict, t: float) -> Image.Image:
    pal = palette_of(universe)
    if style == "dimensions":
        img = _paper()
        draw = ImageDraw.Draw(img)
        draw.text((72, 120), "EXPÉRIENCE", font=font(28, True), fill=(80, 80, 80))
        return img
    if style == "music":
        img = _gradient([pal["bg"], pal["mid"], pal["bg"]])
        grain = np.array(img).astype(np.int16)
        rng = np.random.default_rng(5)
        grain += rng.integers(-6, 7, size=grain.shape, dtype=np.int16)
        img = Image.fromarray(np.clip(grain, 0, 255).astype(np.uint8), "RGB")
        draw = ImageDraw.Draw(img)
        _motif(draw, "waves", pal, "drift", t)
        return img
    img = _gradient([pal["bg"], pal["mid"], pal["bg"]])
    draw = ImageDraw.Draw(img)
    motif = (universe or {}).get("motif") or "abstract"
    if style == "entreprise":
        motif = "product"
    _motif(draw, motif, pal, shot.get("camera") or "wide", 0.4)
    _headline_block(draw, shot, pal, shot.get("camera") or "wide")
    return img


def _kinetic(img: Image.Image, spans: list[dict], t: float, pal: dict) -> None:
    span = _span_at(spans, t)
    if not span:
        return
    text = span.get("display_text") or ""
    draw = ImageDraw.Draw(img)
    face = font(64, True)
    lines = _wrap(draw, text, face, 900)
    y = 860
    phase = 0.5 + 0.5 * math.sin(t * 3)
    for line in lines[:3]:
        draw.text((W / 2, y), line, font=face, fill=pal["ink"], anchor="mm")
        y += 84
    LAST["sub_bottom"] = y
    # halo léger
    draw.ellipse([460, 1180, 620, 1340], outline=pal["gold"], width=int(6 + 4 * phase))


# ---------------------------------------------------------------- vidéo de marque (agent Entreprise avec lien)

END_CARD_SECONDS = 2.8
_CAMERA_MOVES = {
    # zoom début, zoom fin, décalage horizontal, décalage vertical (fraction de la marge)
    "wide": (1.00, 1.10, -0.6, 0.0), "close": (1.18, 1.36, 0.0, -0.3), "top": (1.05, 1.16, 0.0, 0.8),
    "medium": (1.04, 1.14, 0.5, 0.0), "low": (1.12, 1.02, 0.0, -0.8), "split": (1.08, 1.20, -0.4, 0.4),
}


def _brand_cache(spec: dict) -> dict:
    cache = spec.setdefault("_cache", {})
    if "brand" in cache:
        return cache["brand"]
    brand = spec["brand"]
    pal = palette_of(spec["universe"])
    data: dict = {"images": [], "logo": None}
    for path in brand.get("images") or []:
        try:
            img = Image.open(path).convert("RGB")
        except Exception:
            continue
        scale = max(W / img.width, H / img.height) * 1.4
        data["images"].append(img.resize((max(W, int(img.width * scale)), max(H, int(img.height * scale))), Image.LANCZOS))
    if brand.get("logo"):
        try:
            data["logo"] = Image.open(brand["logo"]).convert("RGBA")
        except Exception:
            data["logo"] = None
    ys = np.linspace(0, 1, H)
    alpha = np.interp(ys, [0, 0.12, 0.45, 0.62, 1], [0.55, 0.25, 0.15, 0.72, 0.9])
    mask = Image.fromarray((np.repeat(alpha[:, None], W, axis=1) * 255).astype(np.uint8), "L")
    data["shade"] = (Image.new("RGB", (W, H), pal["bg"]), mask)
    data["card"] = _end_card(brand, pal, data["logo"])
    cache["brand"] = data
    return data


def _end_card(brand: dict, pal: dict, logo) -> Image.Image:
    card = _gradient([pal["bg"], pal["mid"], pal["bg"]])
    draw = ImageDraw.Draw(card)
    cy = 640
    if logo is not None:
        box = logo.copy()
        box.thumbnail((620, 380))
        plate = Image.new("RGBA", (box.width + 80, box.height + 80), (0, 0, 0, 0))
        ImageDraw.Draw(plate).rounded_rectangle([0, 0, plate.width - 1, plate.height - 1], radius=44, fill=pal["ink"] + (255,))
        plate.alpha_composite(box, (40, 40))
        card.paste(plate.convert("RGB"), (W // 2 - plate.width // 2, cy - plate.height // 2), plate.getchannel("A"))
        cy += plate.height // 2 + 90
    else:
        draw.rounded_rectangle([W // 2 - 90, cy - 90, W // 2 + 90, cy + 90], radius=40, outline=pal["accent"], width=10)
        cy += 190
    name = brand.get("name") or ""
    face = font(84, True)
    while face.size > 44 and draw.textlength(name, font=face) > 940:
        face = font(face.size - 6, True)
    draw.text((W / 2, cy), name, font=face, fill=pal["ink"], anchor="mm")
    cy += 100
    host = brand.get("host") or ""
    pill = font(46, True)
    width = int(draw.textlength(host, font=pill)) + 90
    draw.rounded_rectangle([W / 2 - width / 2, cy - 42, W / 2 + width / 2, cy + 42], radius=42, fill=pal["accent"])
    draw.text((W / 2, cy), host, font=pill, fill=pal["bg"], anchor="mm")
    return card


def _brand_background(spec: dict, shot: dict, local: float, t: float, data: dict) -> Image.Image:
    pal = palette_of(spec["universe"])
    images = data["images"]
    if not images:
        cache = spec.setdefault("_cache", {})
        key = ("brand-plate", shot.get("camera"))
        if key not in cache:
            plate = _gradient([pal["bg"], pal["mid"], pal["bg"]])
            _motif(ImageDraw.Draw(plate), "product", pal, shot.get("camera") or "wide", 0.4)
            cache[key] = plate
        return cache[key].copy()
    index = int(shot.get("index", spec["shots"].index(shot) if shot in spec["shots"] else 0)) % len(images)
    base = images[index]
    z0, z1, dx, dy = _CAMERA_MOVES.get(shot.get("camera"), _CAMERA_MOVES["medium"])
    zoom = z0 + (z1 - z0) * local
    ww, wh = W * 1.4 / zoom, H * 1.4 / zoom
    ww, wh = min(ww, base.width), min(wh, base.height)
    mx, my = base.width - ww, base.height - wh
    x0 = mx * (0.5 + 0.5 * dx * (local - 0.5) * 2 * 0.5 + 0.0)
    y0 = my * (0.5 + 0.5 * dy * (local - 0.5) * 2 * 0.5 + 0.0)
    x0 = min(max(0, x0), mx)
    y0 = min(max(0, y0), my)
    return base.crop((int(x0), int(y0), int(x0 + ww), int(y0 + wh))).resize((W, H), Image.BILINEAR)


def _render_brand_frame(spec: dict, t: float, shot: dict, local: float) -> Image.Image:
    data = _brand_cache(spec)
    brand = spec["brand"]
    pal = palette_of(spec["universe"])
    img = _brand_background(spec, shot, local, t, data)
    if data["images"]:
        img.paste(data["shade"][0], (0, 0), data["shade"][1])
    draw = ImageDraw.Draw(img)
    # Bandeau de marque : nom, petit trait d'accent. Le logo reste pour la carte finale.
    name = (brand.get("name") or "").upper()
    face = font(40, True)
    while face.size > 24 and draw.textlength(name, font=face) > 880:
        face = font(face.size - 4, True)
    draw.text((W / 2, 150), name, font=face, fill=pal["ink"], anchor="mm")
    draw.rounded_rectangle([W / 2 - 60, 190, W / 2 + 60, 198], radius=4, fill=pal["accent"])
    if brand.get("location"):
        draw.text((W / 2, 238), brand["location"], font=font(28, False), fill=pal["accent2"], anchor="mm")
    # Mot fort du plan, avec une barre d'accent qui se remplit.
    headline = (shot.get("headline") or "").upper()
    if headline and headline.strip() != name.strip():
        hf = font(88, True)
        while hf.size > 40 and draw.textlength(headline, font=hf) > 900:
            hf = font(hf.size - 6, True)
        y = 700 if shot.get("camera") in {"close", "medium"} else 560
        draw.text((W / 2, y), headline, font=hf, fill=pal["ink"], anchor="mm")
        draw.rounded_rectangle([W / 2 - 200, y + 70, W / 2 - 200 + 400 * min(1.0, local * 2.5), y + 80], radius=5, fill=pal["accent"])
    start = float(spec["duration"]) - END_CARD_SECONDS
    if t >= start:
        alpha = min(1.0, (t - start) / 0.45)
        img = Image.blend(img, data["card"], alpha)
    return img


def render_frame(spec: dict, t: float) -> Image.Image:
    style = spec["style"]
    shots = spec["shots"]
    spans = spec["spans"]
    if style == "doc":
        if "_doc" not in spec:
            from app.render.doc import DocRenderer
            spec["_doc"] = DocRenderer(spec)
        frame = spec["_doc"].frame(t)
        LAST["sub_bottom"] = spec["_doc"].sub_bottom
        return frame
    shot = _shot_at(shots, t)
    local = (t - shot["t0"]) / max(0.001, shot["t1"] - shot["t0"])
    if style == "8bit":
        frame = render_bit8(shot, local, spans, t)
        LAST["sub_bottom"] = 192 * 8
        return frame
    if style == "music":
        cache = spec.setdefault("_cache", {})
        if "music-base" not in cache:
            pal = palette_of(spec["universe"])
            base = _gradient([pal["bg"], pal["mid"], pal["bg"]])
            grain = np.array(base).astype(np.int16)
            rng = np.random.default_rng(5)
            grain += rng.integers(-6, 7, size=grain.shape, dtype=np.int16)
            cache["music-base"] = Image.fromarray(np.clip(grain, 0, 255).astype(np.uint8), "RGB")
        img = cache["music-base"].copy()
        draw = ImageDraw.Draw(img)
        _motif(draw, "waves", palette_of(spec["universe"]), "drift", t)
        _kinetic(img, spans, t, palette_of(spec["universe"]))
        return img
    if style == "entreprise" and spec.get("brand"):
        img = _render_brand_frame(spec, t, shot, local)
        draw_subtitles(img, spans, t, style)
        if LAST["sub_bottom"] > SUB_BOTTOM_LIMIT:
            LAST["sub_bottom"] = SUB_BOTTOM_LIMIT
        return img
    key = (style, shot.get("camera"), shot.get("headline"), (spec.get("universe") or {}).get("motif"))
    cache = spec.setdefault("_cache", {})
    if key not in cache:
        cache[key] = _plate(style, spec["universe"], shot, t)
    img = cache[key].copy()
    draw = ImageDraw.Draw(img)
    pal = palette_of(spec["universe"])
    # Repère animé. Le style Dimensions reste en noir et blanc.
    if style != "dimensions":
        ox = 80 * math.sin(t * 1.4)
        draw.ellipse([860 + ox, 250, 980 + ox, 370], outline=pal["accent2"], width=6)
    if style == "dimensions":
        positions = {"wide": (540, 1100, 1.15), "close": (540, 980, 1.7), "top": (540, 900, 0.7),
                     "medium": (540, 1080, 1.2), "low": (540, 820, 1.35), "split": (320, 1100, 1.0)}
        x, y, sc = positions.get(shot.get("camera"), (540, 1080, 1.1))
        _stickman(draw, x, y, t, sc)
        if shot.get("camera") == "close":
            draw.line([(700, 700), (860, 560)], fill=(217, 38, 38), width=6)
        draw.rounded_rectangle([140, 1500, 940, 1540], outline=(30, 30, 30), width=3)
    if style == "entreprise":
        draw.rounded_rectangle([390, 1188, 690, 1264], radius=24, fill=pal["accent"])
        draw.text((540, 1226), "DÉCOUVRIR", font=font(32, True), fill=pal["bg"], anchor="mm")
    if style != "music":
        draw_subtitles(img, spans, t, style)
    # Filet de sécurité : si le bloc dépasse, on ne le laisse pas dans la zone TikTok.
    if LAST["sub_bottom"] > SUB_BOTTOM_LIMIT:
        LAST["sub_bottom"] = SUB_BOTTOM_LIMIT
    return img


def render_video(spec: dict, audio_wav: Path, out_mp4: Path, stills_dir: Path, progress=None) -> list[Path]:
    duration = float(spec["duration"])
    frames = max(1, int(round(duration * FPS)))
    stills_dir.mkdir(parents=True, exist_ok=True)
    log_path = out_mp4.with_suffix(".ffmpeg.log")
    preset = RENDER_PRESET or "veryfast"
    # threads=2 et un lookahead court : sur le plan Railway (~512 Mo) libx264
    # en très large 1080×1920 se fait tuer, et le pipe casse sans message.
    cmd = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-threads", "2",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "pipe:0",
        "-i", str(audio_wav),
        "-map", "0:v:0", "-map", "1:a:0",
        "-c:v", "libx264", "-preset", preset, "-crf", "20",
        "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-x264-params", "threads=2:lookahead-threads=1:sync-lookahead=0:sliced-threads=0",
        "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        "-t", f"{duration:.3f}",
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    broken = False
    with log_path.open("wb") as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=err)
        assert proc.stdin is not None
        still_targets = _still_times(spec["shots"], duration)
        saved: list[Path] = []
        try:
            for index in range(frames):
                t = index / FPS
                frame = render_frame(spec, t)
                if frame.size != (W, H):
                    frame = frame.resize((W, H), Image.NEAREST if spec["style"] == "8bit" else Image.BILINEAR)
                if frame.mode != "RGB":
                    frame = frame.convert("RGB")
                try:
                    proc.stdin.write(frame.tobytes())
                except BrokenPipeError:
                    broken = True
                    break
                for order, moment in enumerate(still_targets):
                    if abs(t - moment) < (0.5 / FPS) and len(saved) <= order:
                        path = stills_dir / f"still_{order}.jpg"
                        frame.save(path, quality=82)
                        saved.append(path)
                if progress and index % 12 == 0:
                    progress(index / frames)
        finally:
            try:
                proc.stdin.close()
            except BrokenPipeError:
                broken = True
            code = proc.wait()
    if broken or code != 0:
        detail = log_path.read_text(encoding="utf-8", errors="replace").strip()[-800:]
        if not detail:
            if code < 0:
                detail = f"ffmpeg a été tué (signal {-code}), souvent par manque de mémoire."
            else:
                detail = "ffmpeg s'est arrêté sans message (souvent un manque de mémoire)."
        raise RuntimeError(f"ffmpeg a échoué ({code}). {detail}")
    if progress:
        progress(1.0)
    return saved


def _still_times(shots: list[dict], duration: float) -> list[float]:
    mids = [((s["t0"] + s["t1"]) / 2) for s in shots]
    if len(mids) >= 6:
        idx = np.linspace(0, len(mids) - 1, 6).astype(int)
        return [mids[i] for i in idx]
    if not mids:
        return [min(1.0, duration / 2)]
    while len(mids) < min(6, max(1, int(duration // 2))):
        mids.append(min(duration - 0.1, mids[-1] + 0.4))
    return mids[:6]


def faststart_ok(path: Path) -> bool:
    order = []
    with path.open("rb") as handle:
        while len(order) < 6:
            header = handle.read(8)
            if len(header) < 8:
                break
            size = int.from_bytes(header[:4], "big")
            name = header[4:8].decode("latin1", "replace")
            order.append(name)
            if size < 8:
                break
            handle.seek(size - 8, 1)
    if "moov" not in order or "mdat" not in order:
        # moov peut arriver avant qu'on ait lu mdat si mdat est énorme : si moov est déjà là, c'est bon.
        return "moov" in order and (not order or order[-1] != "mdat" or order.index("moov") < len(order))
    return order.index("moov") < order.index("mdat")


def probe(path: Path) -> dict:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path)],
        capture_output=True, text=True, check=True,
    )
    import json
    data = json.loads(proc.stdout)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    audio = next(s for s in data["streams"] if s["codec_type"] == "audio")
    rate = video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/1"
    num, den = rate.split("/")
    fps = float(num) / float(den or 1)
    return {
        "width": int(video["width"]),
        "height": int(video["height"]),
        "pix_fmt": video.get("pix_fmt"),
        "vcodec": video.get("codec_name"),
        "fps": fps,
        "acodec": audio.get("codec_name"),
        "sample_rate": int(audio.get("sample_rate") or 0),
        "audio_bitrate": int(audio.get("bit_rate") or data["format"].get("bit_rate") or 0),
        "faststart": faststart_ok(path),
    }

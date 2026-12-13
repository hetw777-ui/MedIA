"""Rendu 8-bit : grille 135×240, 5 couleurs, agrandissement ×8 au plus proche."""

from __future__ import annotations

import numpy as np
from PIL import Image

from app.render.pixel_font import blit, text_width

LW, LH = 135, 240
SCALE = 8
PAL = {
    "black": (0, 0, 0),
    "teal": (11, 59, 73),
    "cyan": (0, 240, 255),
    "white": (255, 255, 255),
    "magenta": (255, 0, 170),
}


def _rect(img, x0, y0, x1, y1, color):
    img[max(0, int(y0)):min(LH, int(y1)), max(0, int(x0)):min(LW, int(x1))] = color


def _wrap(text: str, limit: int = 16) -> list[str]:
    words = (text or "").upper().split()
    lines, cur = [], ""
    for word in words:
        trial = (cur + " " + word).strip()
        if len(trial) <= limit:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = word[:limit]
    if cur:
        lines.append(cur)
    return lines[:3]


def render_bit8(shot: dict, local: float, spans: list[dict], t: float) -> Image.Image:
    img = np.zeros((LH, LW, 3), np.uint8)
    img[:, :] = PAL["teal"]
    camera = shot.get("camera") or "wide"
    _rect(img, 0, 0, LW, 22, PAL["black"])
    blit(img, "8-BIT", 6, 6, PAL["cyan"], 1)
    blit(img, f"{int(shot.get('t0', 0)):02d}", LW - 16, 6, PAL["magenta"], 1)

    if camera == "close":
        _rect(img, 28, 40, 108, 120, PAL["black"])
        _rect(img, 40, 52, 96, 100, PAL["teal"])
        _rect(img, 50, 66, 62, 74, PAL["white"])
        _rect(img, 74, 66, 86, 74, PAL["white"])
        _rect(img, 58, 88, 78, 94, PAL["magenta"])
    elif camera == "top":
        for i in range(4):
            _rect(img, 16, 36 + i * 22, 118, 52 + i * 22, PAL["black"])
        _rect(img, 40, 70, 52, 82, PAL["cyan"])
        _rect(img, 70, 48, 82, 60, PAL["magenta"])
    elif camera == "low":
        _rect(img, 0, 100, LW, 140, PAL["black"])
        _rect(img, 50, 48, 86, 130, PAL["cyan"])
        _rect(img, 58, 36, 78, 52, PAL["white"])
    elif camera == "split":
        _rect(img, 8, 36, 64, 128, PAL["black"])
        _rect(img, 71, 36, 127, 128, PAL["black"])
        _rect(img, 18, 70, 40, 110, PAL["cyan"])
        _rect(img, 88, 60, 112, 110, PAL["magenta"])
    elif camera == "medium":
        _rect(img, 46, 78, 90, 128, PAL["black"])
        _rect(img, 54, 50, 82, 78, PAL["black"])
        _rect(img, 60, 60, 68, 66, PAL["white"])
        _rect(img, 74, 60, 82, 66, PAL["white"])
        _rect(img, 20, 90, 40, 100, PAL["cyan"])
        _rect(img, 96, 80, 118, 92, PAL["magenta"])
    else:
        _rect(img, 0, 108, LW, 140, PAL["black"])
        for x in (12, 36, 78, 104):
            _rect(img, x, 70, x + 18, 120, PAL["black"])
            _rect(img, x + 4, 78, x + 8, 84, PAL["cyan"])
        _rect(img, 58, 88, 78, 128, PAL["magenta"])
        _rect(img, 62, 70, 74, 88, PAL["black"])

    # Boîte RPG : y 146–192, marge au-dessus de y 132.
    _rect(img, 8, 146, 127, 194, PAL["black"])
    _rect(img, 10, 148, 125, 192, PAL["teal"])
    active = ""
    for span in spans:
        if span["t0"] <= t <= span["t1"] + 0.01:
            active = span.get("display_text") or ""
            break
    if not active and spans:
        active = spans[0]["display_text"]
    lines = _wrap(active)
    for i, line in enumerate(lines):
        width = text_width(line, 1)
        x = max(14, (LW - width) // 2)
        blit(img, line, x, 154 + i * 10, PAL["white"], 1)
    # Zone basse 194–239 laissée vide (interface TikTok).
    frame = Image.fromarray(img, "RGB").resize((LW * SCALE, LH * SCALE), Image.NEAREST)
    return frame

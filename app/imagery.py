"""Images générées par plan (xAI Grok Imagine), avec repli procédural si l'API refuse.

Une image par idée visuelle. Les plans issus d'une découpe (ou marqués image_from)
réutilisent l'image d'un plan précédent avec un autre cadrage.
"""

from __future__ import annotations

import asyncio
import base64
import io
import logging
from pathlib import Path

import httpx
from PIL import Image, ImageFilter

from app.config import env

log = logging.getLogger("studio.imagery")

PLATE_W, PLATE_H = 1296, 2304  # 1,2 × 1080×1920 : marge pour les mouvements de caméra

_NEGATIVE = (
    "Vertical 9:16 composition, the main subject clearly centered, generous empty space around it, "
    "lower third kept calm and uncluttered, no text, no letters, no captions, no watermark, no logo, no pixel art."
)


def image_settings() -> dict:
    mode = env("IMAGE_GEN", "auto").lower()
    key = env("IMAGE_API_KEY") or env("LLM_API_KEY")
    base = (env("IMAGE_BASE_URL") or env("LLM_BASE_URL", "https://api.x.ai/v1")).rstrip("/")
    models = [m for m in [env("IMAGE_MODEL", "grok-imagine-image-2.0"), "grok-imagine-image", "grok-2-image-1212"] if m]
    try:
        limit = max(0, int(env("IMAGE_MAX", "10")))
    except ValueError:
        limit = 10
    enabled = bool(key) and mode not in {"0", "off", "false", "non"} and ("x.ai" in base or mode in {"1", "on", "true"})
    return {"enabled": enabled, "key": key, "base": base, "models": list(dict.fromkeys(models)), "limit": limit}


def plate_path(folder: Path, index: int) -> Path:
    return folder / f"plate_{index:02d}.jpg"


def fit_plate(img: Image.Image) -> Image.Image:
    """Recadre et agrandit une image en plaque 1296×2304 (couverture, centré), netteté légère."""
    img = img.convert("RGB")
    ratio = max(PLATE_W / img.width, PLATE_H / img.height)
    size = (max(PLATE_W, int(round(img.width * ratio))), max(PLATE_H, int(round(img.height * ratio))))
    img = img.resize(size, Image.LANCZOS)
    x0 = (img.width - PLATE_W) // 2
    y0 = (img.height - PLATE_H) // 2
    img = img.crop((x0, y0, x0 + PLATE_W, y0 + PLATE_H))
    if ratio > 1.15:
        img = img.filter(ImageFilter.UnsharpMask(radius=2, percent=60, threshold=2))
    return img


def source_index(shots: list[dict], i: int) -> int:
    """Indice du plan dont l'image sert au plan i."""
    shot = shots[i]
    seen = 0
    while seen < len(shots):
        seen += 1
        ref = shot.get("image_from")
        if shot.get("derived") and i > 0:
            i -= 1
            shot = shots[i]
            continue
        if isinstance(ref, int) and 0 <= ref < i:
            i = ref
            shot = shots[i]
            continue
        break
    return i


class _Stop(Exception):
    pass


async def _one(client: httpx.AsyncClient, cfg: dict, prompt: str, state: dict) -> Image.Image:
    last = ""
    for model in list(state.get("models") or cfg["models"]):
        payload = {"model": model, "prompt": prompt[:1800], "n": 1, "response_format": "b64_json", "aspect_ratio": "9:16"}
        for attempt in range(2):
            resp = await client.post(f"{cfg['base']}/images/generations", json=payload,
                                     headers={"Authorization": f"Bearer {cfg['key']}"})
            if resp.status_code < 300:
                state["models"] = [model]
                item = (resp.json().get("data") or [{}])[0]
                if item.get("b64_json"):
                    raw = base64.b64decode(item["b64_json"])
                elif item.get("url"):
                    got = await client.get(item["url"])
                    got.raise_for_status()
                    raw = got.content
                else:
                    raise RuntimeError("réponse image vide")
                return Image.open(io.BytesIO(raw))
            body = resp.text[:300]
            last = f"{resp.status_code} {body}"
            if resp.status_code in (401, 403):
                raise _Stop(f"clé refusée pour les images ({resp.status_code})")
            if resp.status_code == 429:
                await asyncio.sleep(2.0 + attempt * 3)
                continue
            if resp.status_code == 400 and "aspect" in body.lower() and "aspect_ratio" in payload:
                payload.pop("aspect_ratio")
                continue
            break  # modèle inconnu ou autre refus : modèle suivant
    raise RuntimeError(last or "génération d'image impossible")


async def generate_plates(shots: list[dict], art: dict, folder: Path) -> tuple[dict[int, Path], str]:
    """Génère (ou relit) une plaque par idée visuelle. Retourne {indice de plan: chemin} et une note."""
    folder.mkdir(parents=True, exist_ok=True)
    plates: dict[int, Path] = {}
    wanted: list[int] = []
    for i, shot in enumerate(shots):
        if source_index(shots, i) != i:
            continue
        existing = plate_path(folder, i)
        if existing.exists():
            plates[i] = existing
        elif (shot.get("visual") or "").strip():
            wanted.append(i)
    cfg = image_settings()
    if not wanted:
        return plates, (f"{len(plates)} images prêtes." if plates else "Aucune description d'image : décors vectoriels.")
    if not cfg["enabled"]:
        return plates, "Génération d'images désactivée ou sans clé xAI : décors vectoriels dessinés pour ce sujet."
    wanted = wanted[: cfg["limit"]]
    style = (art or {}).get("style_prompt") or ""
    state: dict = {}
    sem = asyncio.Semaphore(4)
    errors: list[str] = []
    stop = {"flag": ""}

    async def work(i: int, client: httpx.AsyncClient) -> None:
        if stop["flag"]:
            return
        async with sem:
            if stop["flag"]:
                return
            prompt = f"{shots[i]['visual']}. Art direction: {style}. {_NEGATIVE}"
            try:
                img = await _one(client, cfg, prompt, state)
                plate = fit_plate(img)
                path = plate_path(folder, i)
                plate.save(path, quality=90)
                plates[i] = path
            except _Stop as exc:
                stop["flag"] = str(exc)
            except Exception as exc:  # une image ratée ne bloque pas la vidéo
                log.warning("image du plan %s: %s", i, exc)
                errors.append(str(exc)[:160])

    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15)) as client:
        # La première sert de sonde : si la clé est refusée, inutile d'en lancer d'autres.
        await work(wanted[0], client)
        if not stop["flag"] and len(wanted) > 1:
            await asyncio.gather(*(work(i, client) for i in wanted[1:]))
    made = sum(1 for i in wanted if i in plates)
    model = (state.get("models") or ["?"])[0]
    if stop["flag"]:
        return plates, f"Images refusées ({stop['flag']}) : décors vectoriels dessinés pour ce sujet."
    note = f"{made}/{len(wanted)} images générées ({model})."
    if errors:
        note += f" Repli vectoriel pour {len(wanted) - made} plan(s) : {errors[0]}"
    return plates, note

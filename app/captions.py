"""Légende et hashtags d'une publication TikTok : nettoyage, suggestions, titre final.

Le titre envoyé à TikTok (post_info.title) est la légende suivie des hashtags, limité à 2200 caractères.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from pathlib import Path

import httpx

log = logging.getLogger("studio.captions")

TITLE_LIMIT = 2200
TAG_MAX = 30
BROAD_FR = ["#pourtoi", "#fyp", "#apprendresurtiktok", "#tiktokfrance", "#astuce", "#viral"]
NICHE = {
    "skyline": ["#jeuxvideo", "#gaming", "#gamer"],
    "lab": ["#tech", "#ia", "#technologie"],
    "space": ["#espace", "#science", "#astronomie"],
    "sport": ["#sport", "#football", "#actusport"],
    "food": ["#cuisine", "#recette", "#food"],
    "dossier": ["#histoire", "#culturegenerale", "#documentaire"],
    "chart": ["#economie", "#finance", "#argent"],
    "nature": ["#nature", "#ecologie", "#environnement"],
    "waves": ["#musique", "#newmusic", "#chanson"],
    "product": ["#entreprise", "#pme", "#petiteentreprise"],
    "abstract": ["#culturegenerale", "#savoir", "#explication"],
}
STYLE_TAGS = {"8bit": ["#8bit", "#pixelart", "#retrogaming"], "dimensions": ["#stickman", "#explication"], "ego": ["#documentaire", "#explication"]}
STOP = {
    "pourquoi", "comment", "est", "dans", "avec", "pour", "cette", "votre", "quel", "quelle", "quoi", "sont", "plus", "mais",
    "présenter", "presenter", "présentation", "presentation", "tout", "tous", "cela", "faire", "fait", "entre", "leur", "leurs",
}


def clean_tag(raw: str) -> str:
    """« Mon Tag ! » -> « #montag ». Vide si rien d'exploitable."""
    text = unicodedata.normalize("NFC", str(raw or "")).strip().lstrip("#").strip()
    text = re.sub(r"[^\w]", "", text, flags=re.UNICODE).lower()
    text = text[:TAG_MAX]
    return "#" + text if text else ""


def normalize_tags(values) -> list[str]:
    if isinstance(values, str):
        values = re.split(r"[\s,]+", values)
    seen: set[str] = set()
    out: list[str] = []
    for value in values or []:
        tag = clean_tag(value)
        if tag and tag not in seen:
            seen.add(tag)
            out.append(tag)
    return out


def build_title(caption: str, tags: list[str]) -> str:
    return " ".join(part for part in [(caption or "").strip(), " ".join(tags or [])] if part).strip()


def title_length(title: str) -> int:
    """Longueur en unités UTF-16 (comme String.length côté navigateur)."""
    return len(title.encode("utf-16-le")) // 2


def load_brand(data_dir: Path, video_id: str) -> dict:
    path = data_dir / "videos" / video_id / "brand.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def suggest_tags(video: dict, brand: dict | None = None, exclude: list[str] | None = None) -> list[str]:
    """Sujet + niche + quelques tags larges FR. Sans doublon, sans ceux déjà choisis."""
    from app.planner import detect_theme

    brand = brand or {}
    subject = str(video.get("subject") or "")
    agent = str(video.get("agent") or "videos")
    style = str(video.get("style") or "")
    ordered: list[str] = []
    if brand.get("name"):
        ordered += [brand["name"], brand.get("city") or "", brand.get("area") or "", brand.get("region") or ""]
        low = " ".join(str(brand.get(k) or "") for k in ("area", "region", "location")).lower()
        if "suisse" in low or "romand" in low:
            ordered += ["suisse", "suisseromande"]
    words = [w for w in re.findall(r"[A-Za-zÀ-ÿ0-9]{4,}", subject) if w.lower() not in STOP]
    ordered += words[:4]
    if len(words) >= 2:
        ordered.append("".join(words[:2]))
    motif = detect_theme(subject + " " + str(video.get("script") or "")[:300], agent)["motif"]
    ordered += [t for t in NICHE.get(motif, NICHE["abstract"])]
    ordered += STYLE_TAGS.get(style, [])
    if agent == "music":
        ordered += ["#suno", "#musiqueia", "#nouveautemusicale"]
    ordered += BROAD_FR
    skip = set(exclude or [])
    out: list[str] = []
    for tag in normalize_tags(ordered):
        if tag not in skip and tag not in out:
            out.append(tag)
    return out[:18]


def local_caption(video: dict, brand: dict | None = None) -> str:
    brand = brand or {}
    script = str(video.get("script") or "").strip()
    first = re.split(r"(?<=[.!?])\s+", script)[0] if script else ""
    base = first or str(video.get("subject") or "").strip()
    if brand.get("name"):
        place = brand.get("city") or brand.get("area") or ""
        return f"{brand['name']}" + (f" 📍 {place}" if place else "") + (f" — {base}" if base else "")
    return base[:180]


async def grok_caption(video: dict, brand: dict | None, base_url: str, api_key: str, model: str, post=None) -> dict:
    """Légende + hashtags par Grok, à partir du script et de la fiche. Retourne {} en cas d'échec."""
    brand = brand or {}
    facts = ""
    if brand.get("name"):
        facts = f"Entreprise : {brand['name']} ; lieu : {brand.get('location') or brand.get('city') or 'inconnu'} ; site : {brand.get('host') or ''}. "
    prompt = (
        "Écris la légende TikTok (français, 150 caractères maximum, une accroche, sans hashtag dedans) et 5 à 8 hashtags "
        "pour cette vidéo. "
        f"Sujet : {video.get('subject')}. Agent : {video.get('agent')}. Script : {str(video.get('script') or '')[:900]}. {facts}"
        "N'invente aucun prix ni chiffre. Réponds par un seul objet JSON : "
        '{"caption":"...","hashtags":["#..."]}'
    )
    payload = {"model": model, "temperature": 0.6, "messages": [{"role": "user", "content": prompt}]}
    try:
        if post is None:
            async def post(url, body):
                async with httpx.AsyncClient(timeout=60) as client:
                    response = await client.post(url, headers={"Authorization": f"Bearer {api_key}"}, json=body)
                if response.status_code >= 300:
                    raise RuntimeError(f"HTTP {response.status_code}")
                return response.json()
        data = await post(f"{base_url}/chat/completions", payload)
        text = data["choices"][0]["message"]["content"]
        match = re.search(r"\{[\s\S]*\}", text)
        found = json.loads(match.group(0)) if match else {}
    except Exception as exc:
        log.info("légende Grok indisponible: %s", exc)
        return {}
    caption = re.sub(r"#\w+", "", str(found.get("caption") or "")).strip()
    return {"caption": caption[:300], "hashtags": normalize_tags(found.get("hashtags") or [])[:8]} if caption else {}

"""Adapte la légende + hashtags de MedIA aux règles de chaque plateforme."""

from __future__ import annotations

import re

from app.captions import normalize_tags

YT_TITLE_MAX = 100
YT_DESCRIPTION_BYTES = 5000
YT_TAGS_CHARS = 500
IG_CAPTION_MAX = 2200
IG_HASHTAGS_MAX = 30


def _strip_tags(text: str) -> str:
    return re.sub(r"\s{2,}", " ", re.sub(r"#[\w]+", "", text or "", flags=re.UNICODE)).strip()


def _cut(text: str, limit: int) -> str:
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    cut = text[: limit - 1]
    if " " in cut[limit // 2:]:
        cut = cut[: cut.rfind(" ")]
    return cut.rstrip(" ,;:-") + "…"


def _utf8_cut(text: str, max_bytes: int) -> str:
    data = text.encode("utf-8")
    if len(data) <= max_bytes:
        return text
    return data[:max_bytes].decode("utf-8", errors="ignore").rstrip()


def youtube_title(caption: str, explicit: str = "") -> str:
    base = (explicit or "").strip() or _strip_tags(caption)
    if not explicit:
        first = re.split(r"(?<=[.!?])\s+", base)[0] if base else ""
        base = first or base
    base = base.replace("<", "").replace(">", "")
    return _cut(base, YT_TITLE_MAX) or "Vidéo MedIA"


def youtube_tags(tags: list[str]) -> list[str]:
    """Sans #, total ≤ 500 caractères (virgules comprises), comme l'exige YouTube."""
    out: list[str] = []
    total = 0
    for tag in normalize_tags(tags):
        word = tag.lstrip("#")
        cost = len(word) + (1 if out else 0)
        if total + cost > YT_TAGS_CHARS:
            break
        out.append(word)
        total += cost
    return out


def youtube_payload(caption: str, tags: list[str], title: str = "", privacy: str = "private", ai_disclosure: bool = True) -> dict:
    clean = normalize_tags(tags)
    if "#shorts" not in clean:
        clean = clean + ["#shorts"]
    shown = [("#Shorts" if t == "#shorts" else t) for t in clean]
    body = (caption or "").strip()
    description = (body + ("\n\n" if body else "") + " ".join(shown)).replace("<", "").replace(">", "")
    if privacy not in {"public", "unlisted", "private"}:
        privacy = "private"
    status = {"privacyStatus": privacy, "selfDeclaredMadeForKids": False, "embeddable": True}
    if ai_disclosure:
        status["containsSyntheticMedia"] = True
    return {
        "snippet": {
            "title": youtube_title(caption, title),
            "description": _utf8_cut(description, YT_DESCRIPTION_BYTES),
            "tags": youtube_tags(clean),
            "categoryId": "27",
            "defaultLanguage": "fr",
            "defaultAudioLanguage": "fr",
        },
        "status": status,
    }


def instagram_caption(caption: str, tags: list[str]) -> str:
    clean = normalize_tags(tags)[:IG_HASHTAGS_MAX]
    body = (caption or "").strip()
    inline = re.findall(r"#\w+", body, flags=re.UNICODE)
    room = max(0, IG_HASHTAGS_MAX - len(inline))
    clean = [t for t in clean if t not in {i.lower() for i in inline}][:room]
    tail = " ".join(clean)
    if len(body) + (2 if tail else 0) + len(tail) > IG_CAPTION_MAX:
        body = _cut(body, max(0, IG_CAPTION_MAX - len(tail) - 2))
    return (body + ("\n\n" if body and tail else "") + tail).strip()[:IG_CAPTION_MAX]


def facebook_description(caption: str, tags: list[str]) -> str:
    clean = normalize_tags(tags)
    body = (caption or "").strip()
    return (body + ("\n\n" if body and clean else "") + " ".join(clean)).strip()[:5000]

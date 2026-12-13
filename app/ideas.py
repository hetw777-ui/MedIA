"""Idées de vidéos à partir des tendances du jour."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import httpx

from app.config import LLM_API_KEY, LLM_BASE_URL, LLM_MODEL
from app.search import tavily_hits, tavily_key

log = logging.getLogger("studio.ideas")

AGENTS = ("videos", "music", "entreprise")
TTL_S = 3600
UNVERIFIED = "tendances non vérifiées"
SHORT = "35–45 s"
LONG = "61–65 s"

_cache: dict[str, dict] = {}
_locks: dict[str, asyncio.Lock] = {}


def clear_cache() -> None:
    _cache.clear()


def _setting(name: str, fallback: str) -> str:
    if name in os.environ:
        return os.environ.get(name, "").strip()
    return (fallback or "").strip()


def llm_key() -> str:
    return _setting("LLM_API_KEY", LLM_API_KEY)


def llm_base() -> str:
    return _setting("LLM_BASE_URL", LLM_BASE_URL).rstrip("/")


def llm_model() -> str:
    return _setting("LLM_MODEL", LLM_MODEL) or "grok-4.7"


def normalize_duration(value) -> str:
    text = str(value or "").lower().replace(" ", "")
    if any(token in text for token in ("61", "62", "63", "64", "65", "minute")):
        return LONG
    return SHORT


def source_name(url: str | None) -> str | None:
    if not url:
        return None
    host = urlparse(url).netloc.lower().removeprefix("www.")
    if "tiktok.com" in host:
        return "TikTok"
    if host in {"x.com", "twitter.com"} or host.endswith(".x.com"):
        return "X"
    if "youtube.com" in host or host == "youtu.be":
        return "YouTube"
    return host or None


def _http_url(value) -> str | None:
    url = str(value or "").strip()
    if url.startswith(("http://", "https://")) and len(url) <= 500:
        return url
    return None


def _line(value, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit].strip()


def _clean_ideas(raw_ideas, spare_urls: list[str], allowed: set[str] | None = None) -> list[dict]:
    cleaned = []
    urls = [url for url in spare_urls if _http_url(url)]
    used = set()
    for item in raw_ideas or []:
        if isinstance(item, str):
            item = {"title": item, "hook": item, "subject": item}
        if not isinstance(item, dict):
            continue
        title = _line(item.get("title"), 90)
        hook = _line(item.get("hook") or item.get("question"), 180)
        why = _line(item.get("why") or item.get("reason"), 280)
        subject = _line(item.get("subject") or hook or title, 240)
        if not title or not hook or not subject:
            continue
        url = _http_url(item.get("source_url") or item.get("url"))
        if allowed is not None and url not in allowed:
            url = None
        if not url and urls:
            url = next((candidate for candidate in urls if candidate not in used), None)
        if url:
            used.add(url)
        cleaned.append({
            "title": title,
            "hook": hook,
            "why": why or "Tendance repérée aujourd'hui.",
            "source_url": url,
            "source_name": source_name(url),
            "duration": normalize_duration(item.get("duration") or item.get("duration_s")),
            "subject": subject,
        })
        if len(cleaned) == 8:
            break
    return cleaned


def _pack(agent: str, ideas: list[dict], source: str, verified: bool, label: str) -> dict:
    return {
        "agent": agent,
        "source": source,
        "verified": verified,
        "label": label,
        "cached": False,
        "fetched_at": int(time.time()),
        "ideas": ideas,
    }


def _read_cache(agent: str) -> dict | None:
    row = _cache.get(agent)
    if not row:
        return None
    if time.time() - row["at"] > TTL_S:
        return None
    return dict(row["payload"])


def _write_cache(agent: str, payload: dict) -> None:
    stored = {key: value for key, value in payload.items() if key != "cached"}
    _cache[agent] = {"at": time.time(), "payload": stored}


def _opening(agent: str) -> str:
    if agent == "music":
        return "Je cherche les ambiances et les sons qui tournent aujourd'hui, pour une boucle visuelle Suno."
    if agent == "entreprise":
        return "Je cherche des angles de mini-pub réalistes, branchés sur ce qui se regarde aujourd'hui."
    return "Je cherche ce qui tourne aujourd'hui sur TikTok, YouTube, X et dans l'actualité, pour une courte explication style Ego."


def _agent_brief(agent: str) -> str:
    if agent == "music":
        return (
            "Agent TIK TOK MUSIC. Propose des concepts de boucle visuelle pour un morceau Suno : "
            "une seule scène qui évolue, pas de personnage, pas de voix-off. "
            "Le sujet doit décrire l'ambiance et le type de morceau."
        )
    if agent == "entreprise":
        return (
            "Agent TIK TOK ENTREPRISE. Propose des angles de mini-pub réalistes : "
            "produit ou service en situation, lumière vraie, pas de visage généré. "
            "Le sujet est une question ou une promesse concrète."
        )
    return (
        "Agent TIK TOK VIDEOS, style Ego : courte explication curiosité, tech, jeux ou actu. "
        "La première seconde est une question. Le sujet est cette question, en français."
    )


def _json_contract() -> str:
    return (
        "Réponds uniquement avec un objet JSON, sans markdown, de la forme "
        '{"ideas":[{"title":"titre court","hook":"une question ou une ligne",'
        '"why":"pourquoi ça tourne aujourd\'hui","source_url":"https://... ou null",'
        '"duration":"35-45 ou 61-65","subject":"texte à coller dans le sujet"}]}. '
        "Entre 6 et 8 idées. duration vaut seulement 35-45 ou 61-65. "
        "N'invente aucune URL : source_url est un lien vraiment trouvé, sinon null. "
        "Tout est en français."
    )


async def get_ideas(agent: str, refresh: bool = False, on_status=None) -> dict:
    if agent not in AGENTS:
        raise ValueError(agent)
    lock = _locks.setdefault(agent, asyncio.Lock())
    async with lock:
        if not refresh:
            cached = _read_cache(agent)
            if cached:
                if on_status:
                    await on_status("Ces idées sont encore en cache, moins d'une heure.")
                cached["cached"] = True
                return cached
        if on_status:
            await on_status(_opening(agent))
        if not llm_key():
            if on_status:
                await on_status("Mode démo : pas de clé LLM. Voici des exemples, pas les tendances vérifiées du jour.")
            payload = _pack(agent, demo_ideas(agent), "demo", False, "Exemples de démo")
        else:
            payload = await _live(agent, on_status)
        payload["cached"] = False
        _write_cache(agent, payload)
        return payload


async def _live(agent: str, on_status) -> dict:
    searched = None
    try:
        if on_status:
            await on_status("Recherche en direct avec Grok : web et X.")
        ideas, searched = await _xai_ideas(agent)
        if len(ideas) >= 6 and searched:
            return _pack(agent, ideas[:8], "xai", True, "Tendances du jour")
        if len(ideas) >= 6:
            log.info("idées grok sans trace de recherche")
    except Exception as exc:
        log.info("idées grok indisponibles: %s", exc)
        ideas = []
    if tavily_key():
        if on_status:
            await on_status("Je relance la recherche avec Tavily.")
        hits = await tavily_hits(_tavily_query(agent), max_results=6)
        urls = [hit["url"] for hit in hits if hit.get("url")]
        if hits and urls:
            try:
                shaped = _clean_ideas(await _chat_ideas(agent, _hits_context(hits)), urls, allowed=set(urls))
            except Exception as exc:
                log.info("idées tavily+llm: %s", exc)
                shaped = []
            if len(shaped) >= 6:
                return _pack(agent, shaped[:8], "tavily", True, "Tendances du jour")
    if len(ideas) >= 6:
        if on_status:
            await on_status("Pas de source vérifiée. Ces pistes restent à confirmer.")
        for item in ideas:
            item["source_url"] = None
            item["source_name"] = None
        return _pack(agent, ideas[:8], "llm", False, UNVERIFIED)
    if on_status:
        await on_status("Aucune recherche externe n'a répondu. Le modèle propose seul, sans vérifier les tendances.")
    try:
        shaped = await _chat_ideas(agent, "")
    except Exception as exc:
        log.info("idées llm seul: %s", exc)
        raise RuntimeError("pas assez d'idées") from exc
    lone = _clean_ideas(shaped, [])
    if len(lone) < 6:
        raise RuntimeError("pas assez d'idées")
    for item in lone:
        item["source_url"] = None
        item["source_name"] = None
    return _pack(agent, lone[:8], "llm", False, UNVERIFIED)


def _tavily_query(agent: str) -> str:
    today = datetime.now(timezone.utc).date().isoformat()
    if agent == "music":
        return f"viral music sounds TikTok today {today}"
    if agent == "entreprise":
        return f"viral product consumer trends TikTok ads today {today}"
    return f"worldwide viral trends TikTok YouTube news tech today {today}"


def _hits_context(hits: list[dict]) -> str:
    lines = []
    for hit in hits[:6]:
        url = hit.get("url") or "sans lien"
        lines.append(f"- {hit.get('title') or 'Résultat'} ({url}) : {hit.get('content') or ''}")
    return "\n".join(lines)


async def _xai_ideas(agent: str) -> tuple[list[dict], bool]:
    today = datetime.now(timezone.utc).date()
    payload = {
        "model": llm_model(),
        "input": [{
            "role": "user",
            "content": (
                f"Nous sommes le {today.isoformat()} (UTC). {_agent_brief(agent)} "
                "Appuie-toi sur les tendances virales mondiales de ces dernières 24 heures "
                "(TikTok, YouTube, X, presse). Utilise les outils de recherche. "
                f"{_json_contract()}"
            ),
        }],
        "tools": [
            {"type": "web_search"},
            {
                "type": "x_search",
                "from_date": (today - timedelta(days=1)).isoformat(),
                "to_date": (today + timedelta(days=1)).isoformat(),
            },
        ],
        "include": ["web_search_call.action.sources"],
    }
    data = await _post(f"{llm_base()}/responses", payload, timeout=120)
    text, citations, searched = _read_xai(data)
    ideas = _clean_ideas(_load_ideas(text), citations)
    return ideas, searched


def _read_xai(data: dict) -> tuple[str, list[str], bool]:
    texts = []
    citations = []
    searched = False
    if data.get("output_text"):
        texts.append(str(data["output_text"]))
    for item in data.get("output") or []:
        kind = str(item.get("type") or "")
        name = str(item.get("name") or "")
        if "search" in kind or "search" in name:
            searched = True
        action = item.get("action") or {}
        for source in action.get("sources") or []:
            url = source if isinstance(source, str) else (source.get("url") if isinstance(source, dict) else "")
            if _http_url(url):
                citations.append(url)
                searched = True
        for content in item.get("content") or []:
            if not isinstance(content, dict):
                continue
            if content.get("text"):
                texts.append(str(content["text"]))
            for note in content.get("annotations") or []:
                if isinstance(note, dict) and _http_url(note.get("url")):
                    citations.append(note["url"])
                    searched = True
    deduped = []
    for url in citations:
        if url not in deduped:
            deduped.append(url)
    return "\n".join(texts), deduped, searched


async def _chat_ideas(agent: str, context: str) -> list[dict]:
    today = datetime.now(timezone.utc).date().isoformat()
    if context:
        facts = f"Sources à utiliser, sans rien inventer au-delà :\n{context}"
    else:
        facts = "Aucune source externe. N'invente pas de lien ni de chiffre. source_url reste null."
    payload = {
        "model": llm_model(),
        "temperature": 0.6,
        "messages": [
            {"role": "system", "content": f"{_agent_brief(agent)} {_json_contract()}"},
            {"role": "user", "content": f"Date : {today}.\n{facts}"},
        ],
    }
    data = await _post(f"{llm_base()}/chat/completions", payload, timeout=60)
    content = data["choices"][0]["message"]["content"]
    if isinstance(content, list):
        content = "".join(str(part.get("text") or "") if isinstance(part, dict) else str(part) for part in content)
    return _load_ideas(content)


def _load_ideas(text: str) -> list:
    raw = (text or "").strip()
    if "```" in raw:
        raw = re.sub(r"```(?:json)?", "", raw).replace("```", "").strip()
    match = re.search(r"\{[\s\S]*\}", raw)
    if not match:
        raise ValueError("réponse sans JSON")
    data = json.loads(match.group(0))
    ideas = data.get("ideas") if isinstance(data, dict) else None
    if not isinstance(ideas, list):
        raise ValueError("JSON sans idées")
    return ideas


async def _post(url: str, payload: dict, timeout: float) -> dict:
    headers = {"Authorization": f"Bearer {llm_key()}", "Content-Type": "application/json"}
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(url, headers=headers, json=payload)
    if response.status_code >= 300:
        detail = response.text[:180].replace("\n", " ")
        raise RuntimeError(f"HTTP {response.status_code} {detail}")
    return response.json()


def demo_ideas(agent: str) -> list[dict]:
    rows = DEMO[agent]
    ideas = []
    for title, hook, why, duration in rows:
        ideas.append({
            "title": title,
            "hook": hook,
            "why": why,
            "source_url": None,
            "source_name": None,
            "duration": duration,
            "subject": hook,
        })
    return ideas


DEMO = {
    "videos": [
        ("L'IA qui répond à ta place", "Tu savais que des gens laissent une IA répondre à leurs messages ?", "Exemple de démo, format curiosité tech, pas une tendance vérifiée aujourd'hui.", SHORT),
        ("La puce qui change le prix", "Pourquoi une puce peut faire varier le prix de tout ce qui est intelligent ?", "Exemple de démo pour une explication style Ego.", LONG),
        ("Le jeu disparu des classements", "Tu savais qu'un jeu peut être partout, puis plus nulle part, en une semaine ?", "Exemple de démo, accroche question, sujet jeux.", SHORT),
        ("La batterie invisible", "Comment un téléphone tient plus longtemps sans que tu changes tes gestes ?", "Exemple de démo, mécanisme expliqué en une minute.", LONG),
        ("Le robot de la cuisine", "Et si le robot de cuisine n'était pas celui que tu imagines ?", "Exemple de démo, curiosité du quotidien.", SHORT),
        ("Le câble au fond de l'océan", "Pourquoi un câble sous-marin peut couper Internet pour tout un pays ?", "Exemple de démo, fait structurel, sans chiffre inventé.", LONG),
        ("La photo qui n'a jamais existé", "Tu savais que certaines images virales n'ont jamais été prises ?", "Exemple de démo sur les images générées.", SHORT),
    ],
    "music": [
        ("Pluie sur un toit", "Boucle visuelle : pluie sur un toit en tôle, morceau Suno lent, sans personnage.", "Exemple de démo pour une boucle musicale.", SHORT),
        ("Néon et vapeur", "Boucle visuelle : rue néon, vapeur, tempo régulier, refrain Suno.", "Exemple de démo, une seule scène qui pulse.", SHORT),
        ("Chambre à trois heures", "Boucle visuelle : chambre à 3 heures, un objet qui tourne, ballade Suno.", "Exemple de démo, plan fixe, lumière basse.", LONG),
        ("Mer très calme", "Boucle visuelle : horizon fixe, une vague qui revient, morceau Suno ambient.", "Exemple de démo, boucle fondue, pas de voix-off.", LONG),
        ("Train de nuit", "Boucle visuelle : fenêtre de train, lumières qui passent, beat régulier.", "Exemple de démo, mouvement continu.", SHORT),
        ("Sillon de vinyle", "Boucle visuelle : gros plan sur un vinyle, poussière dans la lumière.", "Exemple de démo, détail et rythme.", SHORT),
        ("Ville au ralenti", "Boucle visuelle : foule floue, ville au ralenti, morceau Suno qui ne coupe pas.", "Exemple de démo, une scène, une minute.", LONG),
    ],
    "entreprise": [
        ("Le premier café", "Et si on voyait seulement la tasse, la vapeur, et le premier café ?", "Exemple de démo, mini-pub réaliste, pas de visage généré.", SHORT),
        ("La main, pas le slogan", "Pourquoi montrer le geste d'usage donne plus envie qu'un slogan ?", "Exemple de démo, produit en situation.", SHORT),
        ("Une vraie cuisine", "Et si le produit se voyait dans une vraie cuisine, sans effet magique ?", "Exemple de démo, avant / après concret.", LONG),
        ("La matière en gros plan", "Et si la pub tenait dans le son et la matière, en gros plan ?", "Exemple de démo, détail tactile.", SHORT),
        ("La lumière du jour", "Et si la mini-pub se passait dans un vrai lieu, en lumière du jour ?", "Exemple de démo, cadre crédible.", SHORT),
        ("Ce que le client fait ensuite", "Et si on montrait l'usage, juste après l'achat, sans visage inventé ?", "Exemple de démo, suite concrète.", LONG),
        ("Le prix, une seule fois", "Et si l'offre était dite une seule fois, puis montrée ?", "Exemple de démo, promesse claire.", SHORT),
    ],
}

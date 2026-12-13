"""Recherche de faits. Tavily si une clé est fournie, sinon Wikipédia."""

from __future__ import annotations

import logging

import httpx

from app.config import TAVILY_API_KEY, WEB_SEARCH

log = logging.getLogger("studio.search")
WIKI_UA = {"User-Agent": "TikTokStudio/1.0 (usage personnel; contact: local)"}


async def search_facts(query: str) -> str:
    if WEB_SEARCH in {"0", "off", "false", "non"}:
        return ""
    query = (query or "").strip()
    if not query:
        return ""
    if TAVILY_API_KEY and WEB_SEARCH in {"auto", "tavily", "on", "true"}:
        text = await _tavily(query)
        if text:
            return text
    return await _wikipedia(query)


async def _tavily(query: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": TAVILY_API_KEY,
                    "query": query,
                    "max_results": 3,
                    "include_answer": True,
                    "search_depth": "basic",
                },
            )
        data = response.json()
    except Exception as exc:
        log.info("tavily indisponible: %s", exc)
        return ""
    lines = []
    answer = (data.get("answer") or "").strip()
    if answer:
        lines.append(answer)
    for item in (data.get("results") or [])[:3]:
        title = (item.get("title") or "").strip()
        content = (item.get("content") or "").strip().replace("\n", " ")
        if title or content:
            lines.append(f"{title} — {content[:320]}".strip(" —"))
    return "\n".join(lines)[:1800]


async def _wikipedia(query: str) -> str:
    try:
        async with httpx.AsyncClient(timeout=15, headers=WIKI_UA) as client:
            search = await client.get(
                "https://fr.wikipedia.org/w/api.php",
                params={"action": "opensearch", "search": query, "limit": 1, "namespace": 0, "format": "json"},
            )
            titles = search.json()[1] if search.status_code == 200 else []
            if not titles:
                return ""
            title = titles[0]
            summary = await client.get(
                f"https://fr.wikipedia.org/api/rest_v1/page/summary/{title.replace(' ', '_')}"
            )
            if summary.status_code != 200:
                return ""
            extract = (summary.json().get("extract") or "").strip()
    except Exception as exc:
        log.info("wikipedia indisponible: %s", exc)
        return ""
    if not extract or "peut désigner" in extract.lower():
        return ""
    return f"Wikipédia — {title} : {extract[:700]}"

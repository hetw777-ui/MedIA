"""Recherche de faits. Tavily si une clé est fournie, sinon Wikipédia."""

from __future__ import annotations

import logging
import os

import httpx

from app.config import TAVILY_API_KEY, WEB_SEARCH

log = logging.getLogger("studio.search")
WIKI_UA = {
    "User-Agent": "MedIA/1.0 (personal video studio; +https://github.com/hetw777-ui/MedIA)",
    "Accept": "application/json",
}


async def search_facts(query: str) -> str:
    if WEB_SEARCH in {"0", "off", "false", "non"}:
        return ""
    query = (query or "").strip()
    if not query:
        return ""
    if tavily_key() and WEB_SEARCH in {"auto", "tavily", "on", "true"}:
        text = await _tavily(query)
        if text:
            return text
    return await _wikipedia(query)


def tavily_key() -> str:
    if "TAVILY_API_KEY" in os.environ:
        return os.environ.get("TAVILY_API_KEY", "").strip()
    return (TAVILY_API_KEY or "").strip()


async def tavily_hits(query: str, max_results: int = 6) -> list[dict]:
    key = tavily_key()
    query = (query or "").strip()
    if not key or not query:
        return []
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": key,
                    "query": query,
                    "max_results": max_results,
                    "include_answer": True,
                    "search_depth": "basic",
                },
            )
        data = response.json()
    except Exception as exc:
        log.info("tavily indisponible: %s", exc)
        return []
    hits = []
    answer = (data.get("answer") or "").strip()
    if answer:
        hits.append({"title": "Synthèse", "url": "", "content": answer[:500]})
    for item in (data.get("results") or [])[:max_results]:
        url = str(item.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            url = ""
        title = (item.get("title") or "").strip()
        content = (item.get("content") or "").strip().replace("\n", " ")
        if title or content or url:
            hits.append({"title": title, "url": url, "content": content[:400]})
    return hits


async def _tavily(query: str) -> str:
    hits = await tavily_hits(query, max_results=3)
    lines = []
    for item in hits:
        if item["title"] == "Synthèse":
            lines.append(item["content"])
            continue
        title = item["title"]
        content = item["content"]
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

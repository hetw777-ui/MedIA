"""Facebook Reels sur une Page : /{page-id}/video_reels (START), envoi vers rupload.facebook.com, puis FINISH."""

from __future__ import annotations

import asyncio
import os
from typing import Awaitable, Callable

import httpx

from app.publishers.common import file_chunks
from app.publishers.meta import MetaClient, explain_meta_error, version


async def upload_binary(client: MetaClient, upload_url: str, page_token: str, path: str) -> dict:
    size = os.path.getsize(path)
    async with httpx.AsyncClient(timeout=900, transport=client.transport) as http:
        r = await http.post(upload_url, content=file_chunks(path), headers={
            "Authorization": f"OAuth {page_token}",
            "offset": "0",
            "file_size": str(size),
            "Content-Length": str(size),
            "Content-Type": "application/octet-stream",
        })
    try:
        data = r.json()
    except Exception:
        data = {}
    if not isinstance(data, dict):
        data = {}
    data["_http_status"] = r.status_code
    if r.status_code >= 300 and "error" not in data:
        data["error"] = {"message": r.text[:300]}
    return data


async def publish_reel(
    client: MetaClient,
    page_id: str,
    page_token: str,
    path: str,
    description: str,
    progress: Callable[[str, str], Awaitable[None]] | None = None,
    poll_every: float = 5.0,
    max_wait: float = 600.0,
) -> dict:
    async def note(status: str, label: str) -> None:
        if progress:
            await progress(status, label)

    start = await client.post(f"{page_id}/video_reels", {"upload_phase": "start", "access_token": page_token})
    video_id = start.get("video_id")
    if start.get("error") or not video_id:
        return {"ok": False, "error": explain_meta_error(start, start.get("_http_status", 0)) or "Facebook n'a pas ouvert l'envoi."}
    upload_url = start.get("upload_url") or f"https://rupload.facebook.com/video-upload/{version()}/{video_id}"
    await note("UPLOADING", "Envoi de la vidéo à Facebook")
    sent = await upload_binary(client, upload_url, page_token, path)
    if sent.get("error") or sent.get("success") is False:
        return {"ok": False, "error": explain_meta_error(sent, sent.get("_http_status", 0)) or "Facebook a refusé l'envoi du fichier."}
    finish = await client.post(f"{page_id}/video_reels", {
        "upload_phase": "finish",
        "video_id": str(video_id),
        "video_state": "PUBLISHED",
        "description": description,
        "access_token": page_token,
    })
    if finish.get("error") or finish.get("success") is False:
        return {"ok": False, "error": explain_meta_error(finish, finish.get("_http_status", 0)) or "Facebook a refusé la publication."}
    await note("PROCESSING", "Facebook traite la vidéo")
    waited = 0.0
    while waited <= max_wait:
        info = await client.get(str(video_id), {"fields": "status,permalink_url", "access_token": page_token})
        if info.get("error"):
            return {"ok": False, "error": explain_meta_error(info, info.get("_http_status", 0))}
        status = info.get("status") or {}
        video_status = str(status.get("video_status") or "")
        publishing = str(((status.get("publishing_phase") or {}).get("status")) or "")
        processing = status.get("processing_phase") or {}
        if video_status == "error" or publishing == "error" or str(processing.get("status") or "") == "error":
            errors = processing.get("errors") or (status.get("uploading_phase") or {}).get("errors") or []
            detail = "; ".join(str(e.get("message") or e) for e in errors if e)[:300]
            return {"ok": False, "error": "Facebook n'a pas pu traiter la vidéo." + (f" (Facebook : {detail})" if detail else "")}
        if publishing == "complete" or video_status in {"ready", "published"} and publishing in {"", "complete"}:
            link = str(info.get("permalink_url") or "")
            if link.startswith("/"):
                link = "https://www.facebook.com" + link
            return {"ok": True, "video_id": str(video_id), "url": link}
        await asyncio.sleep(poll_every)
        waited += poll_every
    return {"ok": True, "video_id": str(video_id), "url": "", "pending": True}

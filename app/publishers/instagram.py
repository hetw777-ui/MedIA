"""Instagram Reels : conteneur media_type=REELS (video_url publique signée), attente de status_code, puis media_publish."""

from __future__ import annotations

import asyncio
from typing import Awaitable, Callable

from app.publishers.meta import MetaClient, explain_meta_error

STATUS_LABELS = {
    "IN_PROGRESS": "Instagram traite la vidéo",
    "FINISHED": "Prête à publier",
    "PUBLISHED": "Publiée",
    "ERROR": "Échec du traitement Instagram",
    "EXPIRED": "Conteneur expiré (non publié sous 24 h)",
}


async def publish_reel(
    client: MetaClient,
    ig_id: str,
    page_token: str,
    video_url: str,
    caption: str,
    progress: Callable[[str, str], Awaitable[None]] | None = None,
    poll_every: float = 5.0,
    max_wait: float = 600.0,
    share_to_feed: bool = True,
) -> dict:
    """Retourne {'ok': True, 'media_id', 'url'} ou {'ok': False, 'error': message FR}."""

    async def note(status: str, label: str) -> None:
        if progress:
            await progress(status, label)

    created = await client.post(f"{ig_id}/media", {
        "media_type": "REELS",
        "video_url": video_url,
        "caption": caption,
        "share_to_feed": "true" if share_to_feed else "false",
        "access_token": page_token,
    })
    container = created.get("id")
    if created.get("error") or not container:
        return {"ok": False, "error": explain_meta_error(created, created.get("_http_status", 0)) or "Instagram n'a pas créé le conteneur."}
    await note("PROCESSING", STATUS_LABELS["IN_PROGRESS"])
    waited = 0.0
    status_code = "IN_PROGRESS"
    last: dict = {}
    while waited <= max_wait:
        last = await client.get(container, {"fields": "status_code,status", "access_token": page_token})
        if last.get("error"):
            return {"ok": False, "error": explain_meta_error(last, last.get("_http_status", 0))}
        status_code = str(last.get("status_code") or "IN_PROGRESS")
        if status_code in {"FINISHED", "PUBLISHED"}:
            break
        if status_code in {"ERROR", "EXPIRED"}:
            detail = str(last.get("status") or "")
            return {"ok": False, "error": f"{STATUS_LABELS[status_code]}." + (f" (Instagram : {detail[:300]})" if detail else "")}
        await asyncio.sleep(poll_every)
        waited += poll_every
    else:
        return {"ok": False, "error": "Instagram traite encore la vidéo après 10 minutes. Réessayez plus tard."}
    if status_code == "PUBLISHED":
        return {"ok": True, "media_id": container, "url": ""}
    await note("PUBLISHING", "Publication sur Instagram")
    published = await client.post(f"{ig_id}/media_publish", {"creation_id": container, "access_token": page_token})
    media_id = published.get("id")
    if published.get("error") or not media_id:
        return {"ok": False, "error": explain_meta_error(published, published.get("_http_status", 0)) or "Instagram n'a pas publié la vidéo."}
    link = await client.get(str(media_id), {"fields": "permalink", "access_token": page_token})
    return {"ok": True, "media_id": media_id, "url": str(link.get("permalink") or "")}

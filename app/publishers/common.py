from __future__ import annotations

from typing import AsyncIterator

CHUNK = 1024 * 1024


async def file_chunks(path: str, chunk: int = CHUNK) -> AsyncIterator[bytes]:
    """Lit le fichier par morceaux pour ne pas charger toute la vidéo en mémoire."""
    with open(path, "rb") as handle:
        while True:
            data = handle.read(chunk)
            if not data:
                break
            yield data

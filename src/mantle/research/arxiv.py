"""Download one paper's source and PDF from arXiv, and from nowhere else (m33 §5)."""

import asyncio
from dataclasses import dataclass
from urllib.parse import urlsplit

import httpx2

HOSTS = frozenset({"arxiv.org", "www.arxiv.org", "export.arxiv.org"})
MAX_BYTES = 50_000_000


class FetchFailed(Exception):
    """The message is a stored error code."""


@dataclass(frozen=True, slots=True)
class Fetched:
    source: bytes | None
    pdf: bytes | None


async def _get(client: httpx2.AsyncClient, url: str) -> bytes | None:
    """The body, or None when arXiv has no such file. Redirects may not leave arXiv."""
    for _ in range(4):
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in HOSTS or parts.port:
            raise FetchFailed("fetch_unavailable")
        try:
            async with client.stream("GET", url) as reply:
                if reply.is_redirect:
                    url = str(reply.next_request.url) if reply.next_request else ""
                    continue
                if reply.status_code in (400, 403, 404):
                    return None
                if reply.status_code != 200:
                    raise FetchFailed("fetch_unavailable")
                body = bytearray()
                async for chunk in reply.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        raise FetchFailed("too_large")
                return bytes(body)
        except httpx2.HTTPError:
            raise FetchFailed("fetch_unavailable") from None
    raise FetchFailed("fetch_unavailable")


async def fetch_arxiv(
    arxiv: str, *, client: httpx2.AsyncClient | None = None, pause: float = 1.0
) -> Fetched:
    """``arxiv`` is an identifier already checked by ``papers_protocol.arxiv_id``."""
    if client is None:
        async with httpx2.AsyncClient(
            timeout=60, follow_redirects=False, headers={"user-agent": "mantle-paper-reader/1"}
        ) as made:
            return await fetch_arxiv(arxiv, client=made, pause=pause)
    source = await _get(client, f"https://export.arxiv.org/e-print/{arxiv}")
    await asyncio.sleep(pause)  # arXiv asks automated readers to go slowly.
    pdf = await _get(client, f"https://export.arxiv.org/pdf/{arxiv}")
    if source is not None and source[:5] == b"%PDF-":
        source, pdf = None, pdf or source  # Submitted as a PDF; there is no source.
    if pdf is not None and pdf[:5] != b"%PDF-":
        pdf = None
    if source is None and pdf is None:
        raise FetchFailed("fetch_not_found")
    return Fetched(source, pdf)

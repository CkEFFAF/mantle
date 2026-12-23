"""Try the outside services papers depend on, with nothing of the reader's in the request."""

import io
from collections.abc import Awaitable, Callable
from typing import Literal

import httpx2
from PIL import Image, ImageDraw, ImageFont

from .arxiv import HOSTS
from .formulas import Formula, KeyRejected

type ServiceState = Literal["ok", "unset", "invalid", "busy", "unreachable"]
_ARXIV = "https://export.arxiv.org/abs/1706.03762"
_SECONDS = 15


def sample_picture() -> bytes:
    """A small made-up formula, drawn here."""
    picture = Image.new("RGB", (260, 80), "white")
    ImageDraw.Draw(picture).text(
        (20, 12), "x + 1 = 2", fill="black", font=ImageFont.load_default(44)
    )
    out = io.BytesIO()
    picture.save(out, "WEBP", lossless=True)
    return out.getvalue()


async def check_formulas(
    key: str | None, recognize: Callable[[bytes, str], Awaitable[Formula | None]]
) -> ServiceState:
    if key is None:
        return "unset"
    try:
        found = await recognize(sample_picture(), key)
    except KeyRejected:
        return "invalid"
    except httpx2.HTTPError:
        return "unreachable"
    except TimeoutError:
        return "busy"
    return "unreachable" if found is None else "ok"


async def check_arxiv(client: httpx2.AsyncClient | None = None) -> ServiceState:
    if client is None:
        async with httpx2.AsyncClient(
            timeout=_SECONDS, headers={"user-agent": "mantle-paper-reader/1"}
        ) as made:
            return await check_arxiv(made)
    try:
        reply = await client.head(_ARXIV, follow_redirects=False)
    except httpx2.HTTPError:
        return "unreachable"
    if reply.status_code == 429:
        return "busy"
    if reply.is_redirect and reply.next_request is not None:
        return "ok" if reply.next_request.url.host in HOSTS else "unreachable"
    return "ok" if reply.status_code == 200 else "unreachable"

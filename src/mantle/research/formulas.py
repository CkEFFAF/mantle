"""Displayed formulas from a PDF as LaTeX, read by SimpleTex with the reader's own key (0013 §4.4).

Only the cut-out picture of a formula leaves the server: no paper, title or account goes with it.
A formula that cannot be read stays the picture it was.
"""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass

import httpx2

URL = "https://server.simpletex.cn/api/latex_ocr"
SECONDS = 25
TOTAL_SECONDS = 150
ATTEMPTS = 3
BUSY_ATTEMPTS = 6  # It limits calls per second, so "busy" is worth waiting out for 20 seconds.
TOGETHER = 3
MIN_CONFIDENCE = 0.6
_TOKEN = re.compile(r"[A-Za-z0-9_-]{16,200}")
# The number printed beside a formula comes back as part of it.
_NUMBER = re.compile(
    r"(?:\\(?:quad|qquad|[:;,! ])|\s|~)*(?:\\tag\{\(?|\\(?:text|mathrm)\{\s*\(|\(|\\left\()\s*"
    r"([A-Z]?\.?\d{1,3}(?:\.\d{1,3})?[a-z]?)\s*(?:\\right\)|\)\s*\}|\)|\})\s*$"
)
# Commands that load, write or link something have no place in a formula.
_UNSAFE = re.compile(r"\\(?:href|url|include|input|html\w*|def|gdef|let|write|csname|catcode)\b")


@dataclass(frozen=True, slots=True)
class Formula:
    latex: str
    confidence: float


class KeyRejected(Exception):
    """SimpleTex does not accept this key, or its quota is used up."""


type ReadFormula = Callable[[bytes], Awaitable[Formula | None]]


def valid_token(value: str) -> bool:
    return _TOKEN.fullmatch(value) is not None


def tidy(latex: str, number: str | None) -> str | None:
    """The formula without its printed number, or nothing if it cannot be shown."""
    text = latex.strip()
    for sign in ("$$", "$"):
        if text.startswith(sign) and text.endswith(sign) and len(text) > 2 * len(sign):
            text = text[len(sign) : -len(sign)].strip()
    if number and (m := _NUMBER.search(text)) and m[1] == number and m.start() > 0:
        text = text[: m.start()].strip()
    if not text or len(text) > 8000 or "$" in text or _UNSAFE.search(text):
        return None
    depth = 0
    for c in re.sub(r"\\.", "", text):
        depth += (c == "{") - (c == "}")
        if depth < 0:
            return None
    return text if depth == 0 else None


async def simpletex(
    image: bytes, token: str, *, client: httpx2.AsyncClient, url: str = URL
) -> Formula | None:
    reply = await client.post(
        url, headers={"token": token}, files={"file": ("formula.webp", image, "image/webp")}
    )
    if reply.status_code in (401, 402, 403):
        raise KeyRejected
    if reply.status_code == 429:
        raise TimeoutError
    if reply.status_code != 200 or len(reply.content) > 100_000:
        return None
    try:
        body = json.loads(reply.content)
        found = body["res"]
        latex, confidence = found["latex"], float(found.get("conf") or 0)
    except (ValueError, KeyError, TypeError):
        return None
    if body.get("status") is not True or not isinstance(latex, str):
        return None
    return Formula(latex, confidence)


async def read_formulas(
    images: dict[str, tuple[bytes, str | None]],
    read: ReadFormula,
    done: Callable[[int, int], Awaitable[None]],
    *,
    pause: float = 1.5,
) -> dict[str, Formula]:
    """``images`` maps a key to a picture and its printed number. What fails is left out."""
    out: dict[str, Formula] = {}
    waiting, finished, failed = list(images), 0, 0

    async def work() -> None:
        nonlocal finished, failed
        while waiting and failed < 6:
            key = waiting.pop(0)
            picture, number = images[key]
            found = None
            for attempt in range(1, BUSY_ATTEMPTS + 1):
                try:
                    found = await read(picture)
                    break
                except (TimeoutError, httpx2.HTTPError) as error:
                    if attempt >= (BUSY_ATTEMPTS if isinstance(error, TimeoutError) else ATTEMPTS):
                        failed += 1
                        break
                    await asyncio.sleep(pause * attempt)
            latex = tidy(found.latex, number) if found is not None else None
            if found is not None and latex and found.confidence >= MIN_CONFIDENCE:
                out[key] = Formula(latex, found.confidence)
            finished += 1
            await done(finished, len(images))

    try:
        with suppress(TimeoutError):
            async with asyncio.timeout(TOTAL_SECONDS), asyncio.TaskGroup() as group:
                for _ in range(TOGETHER):
                    group.create_task(work())
    except* KeyRejected:
        if not out:
            raise KeyRejected from None
    return out


__all__ = ["Formula", "KeyRejected", "ReadFormula", "read_formulas", "simpletex", "tidy"]

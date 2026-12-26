"""Extract bounded facts from outside material without granting tools or memory."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from mantle.core.tenancy import TenantContext
from mantle.core.trust import external_text

type Extract = Callable[[TenantContext, str, str], Awaitable[str]]
RAW_TOKENS = 2000
"""How much text from the user's own machines and chats is passed on as it is."""
OMITTED = "[External material omitted; isolated extraction unavailable.]"


class Facts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    facts: list[Annotated[str, StringConstraints(min_length=1, max_length=400)]] = Field(
        max_length=8
    )


class QuarantinedReader:
    def __init__(self, extract: Extract, count: Callable[[str], int]) -> None:
        self._extract = extract
        self._count = count

    async def read(
        self, ctx: TenantContext, content: str, sources: tuple[str, ...], question: str
    ) -> str:
        """The result retains the input's untrusted label and original references at the call site."""
        if (
            not any(source.startswith(("web:", "email:", "connector:")) for source in sources)
            and self._count(content) <= RAW_TOKENS
        ):
            return content
        if len(content) > 64_000:
            return OMITTED
        source = sources[0] if sources else "unknown:source"
        try:
            async with asyncio.timeout(20):
                raw = await self._extract(
                    ctx, external_text(content, "untrusted", source), question[:512]
                )
                if len(raw) > 8192:
                    return OMITTED
                facts = Facts.model_validate_json(raw)
                text = facts.model_dump_json()
                if any("\x00" in fact for fact in facts.facts):
                    return OMITTED
                return text
        except (ValueError, TimeoutError, RuntimeError):
            # Never retry a failed isolation call by inserting the raw input.
            return OMITTED

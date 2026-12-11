"""Build bounded summaries from a conversation's previous coverage and new messages."""

import json
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Literal

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, content_trust, derive, origin
from mantle.substrate.conversations_protocol import MAX_TEXT, Summary, SummaryBatch, SummaryTarget
from mantle.substrate.jobs_protocol import JobDraft

SUMMARY_JOB = "conversation.summarize"
IDLE_FOR = timedelta(minutes=30)
MAX_MESSAGE_CHARS = MAX_TEXT
MAX_SUMMARY_CHARS = 8_000
START = "start"
type SummaryRequest = Literal["idle", "manual"]
type Summarize = Callable[[TenantContext, str, str], Awaitable[tuple[str, str, TrustLevel]]]


def summary_job(
    ctx: TenantContext, target: SummaryTarget, kind: SummaryRequest, now: datetime
) -> JobDraft:
    after = START if target.after_id is None else str(target.after_id)
    key = f"{SUMMARY_JOB}:{target.conversation_id}:{target.revision}:{after}:{target.through_id}"
    if kind == "manual":
        key += ":manual"
    return JobDraft(
        "background",
        SUMMARY_JOB,
        now,
        key,
        ctx.user_id,
        {
            "conversation_id": str(target.conversation_id),
            "revision": str(target.revision),
            "after_id": after,
            "through_id": str(target.through_id),
            "kind": kind,
        },
        priority=10 if kind == "manual" else 0,
    )


async def summarize_batch(
    ctx: TenantContext,
    target: SummaryTarget,
    batch: SummaryBatch,
    kind: SummaryRequest,
    *,
    summarize: Summarize,
    clock: Clock,
    ids: IdSource,
) -> Summary | None:
    turns: list[JsonObject] = []
    levels: list[TrustLevel] = ["internal"]
    if batch.previous is not None:
        levels.append(content_trust(batch.previous.trust, batch.previous.provenance))
    through = None
    remaining = MAX_MESSAGE_CHARS
    for message in batch.messages:
        if turns and len(message.text) > remaining:
            break
        turns.append({"role": message.role, "text": message.text})
        levels.append(message.trust_for(ctx.user_id))
        remaining -= len(message.text)
        through = message.id
    if through is None:
        return None
    transcript = json.dumps(
        {"previous": None if batch.previous is None else batch.previous.content, "messages": turns},
        ensure_ascii=False,
    )
    raw, model, trust = await summarize(ctx, batch.scope_id, transcript)
    levels.append(trust)
    content = (
        raw.replace("\x00", "").encode("utf-8", "replace").decode().strip()[:MAX_SUMMARY_CHARS]
    )
    if not content:
        raise ValueError("The summarizer returned no text")
    summary_id = ids()
    return Summary(
        summary_id,
        target.conversation_id,
        through,
        content,
        model[:128],
        kind,
        clock.now(),
        derive(levels),
        origin("provider", f"summary:{summary_id}"),
    )

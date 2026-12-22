"""``daily.capture``: bots propose, the inbox decides; untrusted runs never claim "explicit"."""

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.daily.inbox import Inbox
from mantle.runtime.daily_tools import build_daily_tools, dedupe_key
from mantle.runtime.tools import (
    ALWAYS_AVAILABLE,
    ToolContext,
    ToolError,
    ToolRegistry,
    check_arguments,
)
from mantle.substrate.captures_fakes import InMemoryCaptureStore
from mantle.substrate.captures_protocol import Capture
from mantle.substrate.daily_fakes import InMemoryPlannerStore

ME = TenantContext(UUID(int=5411))
NOW = datetime(2026, 12, 19, 2, tzinfo=UTC)
BOT = UUID(int=0x5410_0001)
CONVERSATION = UUID(int=0x5410_0002)


def _call(trust: str = "internal", conversation: UUID | None = CONVERSATION) -> ToolContext:
    bot = SimpleNamespace(id=BOT, name="研究伙伴", scope_id="x", projects=[])
    task = SimpleNamespace(conversation_id=conversation, scope_id=None)
    run = SimpleNamespace(id=UUID(int=0x5410_0003))
    return ToolContext(ME, cast(Any, bot), cast(Any, task), cast(Any, run), trust=trust)  # type: ignore[arg-type]


def _tools() -> tuple[Any, Inbox]:
    counter = iter(range(1, 1000))

    def ids() -> UUID:
        return UUID(int=0x5410_1000 + next(counter))

    async def member(ctx: TenantContext, bot_id: UUID) -> bool:
        return ctx == ME and bot_id == BOT

    box = Inbox(
        InMemoryCaptureStore(),
        InMemoryPlannerStore(),
        None,
        ids,
        FakeClock(NOW).now,
        daily_member=member,
    )

    async def submit(ctx: TenantContext, draft: Capture) -> tuple[str, UUID | None]:
        done = await box.submit(ctx, draft)
        return done.outcome, done.capture.id if done.capture else None

    (tool,) = build_daily_tools(submit=submit, ids=ids)
    return tool, box


async def test_capture_waits_in_the_inbox_with_its_origin() -> None:
    tool, box = _tools()
    assert tool.name == "daily.capture" and tool.action_class == "record.write"
    # Only workspace bots are offered the tool; other bots keep their read-only default.
    assert "daily.capture" not in ALWAYS_AVAILABLE
    registry = ToolRegistry([tool])
    hub = f"user:{ME.user_id}/domain:daily/project:hub"
    workspace_bot = SimpleNamespace(tools=[], sidebar=[], projects=[hub])
    plain_bot = SimpleNamespace(tools=[], sidebar=[], projects=[f"user:{ME.user_id}/project:x"])
    assert registry.for_bot(cast(Any, workspace_bot)) == [tool]
    assert registry.for_bot(cast(Any, plain_bot)) == []
    args = {
        "kind": "todo",
        "text": "周五交台账",
        "quote": "对了，周五要交台账",
        "proposal": {"title": "交台账", "due": "2026-12-25"},
    }
    assert check_arguments(tool.parameters, args) is None
    reply = await tool.handler(_call(), args)
    assert "inbox" in reply.content
    (stored,) = await box.captures.captures(ME, NOW)
    assert stored.bot_id == BOT and stored.source.ref == str(CONVERSATION)
    assert stored.source.label == "和研究伙伴的对话" and stored.trust == "internal"
    assert stored.dedupe_key == dedupe_key(BOT, "todo", "周五交台账")
    # The same thing said twice is one card.
    await tool.handler(_call(), {**args, "text": "周五  交台账"})
    assert len(await box.captures.captures(ME, NOW)) == 1
    assert await box.planner.todos(ME) == []


async def test_untrusted_runs_cannot_claim_the_user_asked() -> None:
    tool, box = _tools()
    args = {
        "kind": "event",
        "text": "体检",
        "explicit": True,
        "proposal": {"title": "体检", "start": "2026-12-28T09:00"},
    }
    await tool.handler(_call("untrusted"), args)
    (stored,) = await box.captures.captures(ME, NOW)
    assert stored.trust == "untrusted" and not stored.explicit
    # From a trusted run the built-in "记一下" rule records it directly.
    await tool.handler(_call(), {**args, "text": "体检 2"})
    assert len(await box.planner.events_between(ME, NOW, datetime(2027, 1, 1, tzinfo=UTC))) == 1


async def test_invalid_proposals_are_tool_errors() -> None:
    tool, _ = _tools()
    with pytest.raises(ToolError):
        await tool.handler(_call(), {"kind": "todo", "text": "x", "proposal": {"title": ""}})
    with pytest.raises(ToolError):
        await tool.handler(_call(), {"kind": "todo", "text": "x", "proposal": "买牛奶"})
    assert check_arguments(tool.parameters, {"kind": "party", "text": "x", "proposal": {}})

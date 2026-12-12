import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest

from mantle.gateway.search_coordinator import SearchHit, combined, rank


def hit(kind, n, title, age=0):
    return SearchHit(
        kind=kind,
        id=UUID(int=n),
        scope_id="user:example",
        title=title,
        snippet="",
        updated_at=datetime(2026, 1, 1, tzinfo=UTC) - timedelta(days=age),
    )


def test_mixed_golden_order_recency_ties_and_group_duplicates():
    rows = [
        hit("file", 2, "数据集.xlsx"),
        hit("task", 4, "导出数据"),
        hit("record", 9, "数据", age=3),
        hit("message", 5, "数据", age=2),
        hit("task", 3, "数据集"),
        hit("memory", 1, "研究"),
        hit("user", 6, "数据", age=3),
        hit("user", 6, "数据", age=3),
    ]
    for source in (rows, rows[::-1]):
        assert [h.id.int for h in rank(" 数据 ", source, 6)] == [5, 9, 6, 2, 3, 4]
    assert (
        rank("BETA", [hit("file", 1, "my beta"), hit("task", 2, "Ｂｅｔａ")], 1)[0].kind == "task"
    )


async def test_one_budget_preserves_completed_categories_and_cancels_the_rest():
    entered = asyncio.Event()
    exited = asyncio.Event()

    async def lookup(kind):
        if kind == "bot":
            try:
                entered.set()
                await asyncio.Event().wait()
            finally:
                exited.set()
        if kind == "message":
            raise TimeoutError
        await entered.wait()
        return [hit(kind, 1, "fast")]

    reply = await combined("fast", ["bot", "file", "message", "bot"], 10, lookup, seconds=0.05)
    assert reply.partial and reply.timed_out == ["message", "bot"]
    assert reply.items == [hit("file", 1, "fast")] and exited.is_set()


async def test_success_failure_and_disconnect_are_not_partial_success():
    exited = asyncio.Event()
    entered = asyncio.Event()

    async def lookup(kind):
        if kind == "record":
            raise ValueError("invalid record")
        if kind == "memory":
            try:
                entered.set()
                await asyncio.Event().wait()
            finally:
                exited.set()
        return [hit(kind, 1, "ok")]

    reply = await combined("ok", ["file", "file"], 1, lookup)
    assert not reply.partial and not reply.timed_out and len(reply.items) == 1
    with pytest.raises(ValueError):
        await combined("invalid", ["record"], 1, lookup)
    request = asyncio.create_task(combined("x", ["memory", "user"], 2, lookup))
    await entered.wait()
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert exited.is_set()


async def test_slow_rollback_outlives_the_response_and_completes():
    release, started, completed = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def lookup(kind):
        if kind == "task":
            return [hit(kind, 1, "ok")]
        try:
            await asyncio.Event().wait()
        finally:
            started.set()
            await release.wait()
            completed.set()
        return []

    try:
        async with asyncio.timeout(1):
            reply = await combined("ok", ["task", "file"], 2, lookup, seconds=0.02)
            assert started.is_set() and not completed.is_set()
            assert reply.items == [hit("task", 1, "ok")] and reply.timed_out == ["file"]
    finally:
        release.set()
    async with asyncio.timeout(1):
        await completed.wait()

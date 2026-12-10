"""A dedicated LISTEN connection for PostgreSQL notifications."""

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager

import asyncpg

from .database import _verify_app_role, asyncpg_dsn

type Notice = tuple[str, str] | None
"""A (channel, payload) pair, or None when the connection ends."""


@asynccontextmanager
async def listen(dsn: str, channels: Iterable[str]) -> AsyncIterator[asyncio.Queue[Notice]]:
    """Listen on a separate application-role connection so requests keep the pool capacity.

    The queue keeps the newest 4096 notices; consumers treat a notice as a hint to read
    durable state, so dropping old ones loses nothing.
    """
    connection = await asyncpg.connect(asyncpg_dsn(dsn), timeout=5, command_timeout=5)
    notices: asyncio.Queue[Notice] = asyncio.Queue(maxsize=4096)

    def put(notice: Notice) -> None:
        if notices.full():
            notices.get_nowait()
        notices.put_nowait(notice)

    def receive(_conn: object, _pid: int, channel: str, payload: object) -> None:
        if isinstance(payload, str):
            put((channel, payload))

    try:
        await _verify_app_role(connection)
        connection.add_termination_listener(lambda _conn: put(None))
        for channel in channels:
            await connection.add_listener(channel, receive)
        yield notices
    finally:
        await connection.close(timeout=2)

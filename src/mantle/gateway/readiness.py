import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryFile

from mantle.core.protocol import IdSource
from mantle.core.secrets import KeyRing
from mantle.core.settings import Settings
from mantle.substrate.database import CONNECTION_ERRORS, Database, WrongDatabaseRole

_LOGGER = logging.getLogger(__name__)
_DEPENDENCY_TIMEOUT = 1.4
_QUERY_TIMEOUT = 1.2


class _Retry:
    _next_attempt: float
    _delay: int

    def __init__(self, now: Callable[[], float]) -> None:
        self._now = now
        self.reset()

    def allowed(self) -> bool:
        return self._now() >= self._next_attempt

    def fail(self) -> None:
        self._next_attempt = self._now() + self._delay
        self._delay = min(30, self._delay * 2)

    def reset(self) -> None:
        self._next_attempt = float("-inf")
        self._delay = 1


def _check_storage(path: Path) -> bool:
    try:
        with TemporaryFile(dir=path) as file:
            file.write(b"ready")
            file.flush()
    except OSError:
        return False
    return True


class DatabaseProvider:
    """Own one pool and at most one background connection attempt."""

    def __init__(self, settings: Settings, *, now: Callable[[], float] = time.monotonic) -> None:
        self._settings = settings
        self._database: Database | None = None
        self.action_ids: IdSource | None = None
        self.audit_failure: Callable[[], None] | None = None
        self.action_keys: KeyRing | None = None
        self._attempt: asyncio.Task[None] | None = None
        self._retry = _Retry(now)
        self._closing = False

    async def get(self) -> Database | None:
        dsn = self._settings.database_url
        if (
            dsn is not None
            and not self._closing
            and self._database is None
            and self._attempt is None
            and self._retry.allowed()
        ):
            self._attempt = asyncio.create_task(self._open(dsn.get_secret_value()))
        return self._database

    async def _open(self, dsn: str) -> None:
        try:
            async with asyncio.timeout(5):
                self._database = await Database.open(
                    dsn,
                    min_size=self._settings.database_pool_min_size,
                    max_size=self._settings.database_pool_max_size,
                    command_timeout=self._settings.database_command_timeout,
                )
                self._database.audit_failure = self.audit_failure
                if {"m2", "m4"} <= self._settings.features:
                    self._database.inbox_enabled = True
                    self._database.channels_enabled = "m5" in self._settings.features
                    self._database.action_ids = self.action_ids
                if "m2" in self._settings.features and self._settings.features & {"m4", "m5"}:
                    self._database.action_keys = self.action_keys
        except WrongDatabaseRole:
            self._retry.fail()
            _LOGGER.error("MANTLE_DATABASE_URL must connect as the mantle_app role")
        except (*CONNECTION_ERRORS, ValueError) as error:
            self._retry.fail()
            _LOGGER.warning("Database unavailable: %s", type(error).__name__)
        except Exception as error:
            # Keep backing off on unexpected failures instead of retrying on every probe.
            self._retry.fail()
            _LOGGER.error("Database pool failed to open: %s", type(error).__name__)
        else:
            self._retry.reset()
        finally:
            self._attempt = None

    async def close(self) -> None:
        self._closing = True
        if self._attempt is not None:
            self._attempt.cancel()
            with suppress(asyncio.CancelledError):
                await self._attempt
            self._attempt = None
        if self._database is not None:
            await self._database.close()
            self._database = None
        self._retry.reset()
        self._closing = False

    def pool_sizes(self) -> tuple[int, int]:
        return self._database.pool_sizes() if self._database is not None else (0, 0)


class DependencyReadiness:
    def __init__(
        self,
        settings: Settings,
        databases: DatabaseProvider,
        *,
        now: Callable[[], float] = time.monotonic,
    ) -> None:
        self._settings = settings
        self._databases = databases
        self._query_lock = asyncio.Lock()
        self._query_retry = _Retry(now)
        self._storage_task: asyncio.Task[bool] | None = None

    async def _check_database(self) -> tuple[str, ...]:
        database = await self._databases.get()
        if database is None:
            return ("database",)
        async with self._query_lock:
            if not self._query_retry.allowed():
                return ("database",)
            try:
                async with asyncio.timeout(_QUERY_TIMEOUT):
                    current = await database.schema_ready()
            except (*CONNECTION_ERRORS, WrongDatabaseRole, ValueError):
                self._query_retry.fail()
                return ("database",)
            self._query_retry.reset()
        return () if current else ("migrations",)

    async def unavailable(self) -> tuple[str, ...]:
        database = asyncio.create_task(self._check_database())
        if self._storage_task is None or self._storage_task.done():
            self._storage_task = asyncio.create_task(
                asyncio.to_thread(_check_storage, self._settings.storage_path)
            )
        storage = self._storage_task
        try:
            done, _ = await asyncio.wait((database, storage), timeout=_DEPENDENCY_TIMEOUT)
            result = database.result() if database in done else ("database",)
            return result + (() if storage in done and storage.result() else ("storage",))
        finally:
            if not database.done():
                database.cancel()

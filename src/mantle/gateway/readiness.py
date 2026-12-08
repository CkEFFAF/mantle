import asyncio
import logging
from pathlib import Path
from tempfile import TemporaryFile

from mantle.core.settings import Settings
from mantle.substrate.database import CONNECTION_ERRORS, Database, WrongDatabaseRole

_LOGGER = logging.getLogger(__name__)


def _check_storage(path: Path) -> bool:
    try:
        with TemporaryFile(dir=path) as file:
            file.write(b"ready")
            file.flush()
    except OSError:
        return False
    return True


class DatabaseProvider:
    """Open the application pool on first use and retry until the database is reachable.

    The server starts even when PostgreSQL is down; readiness reports the database as
    unavailable until a pool can be opened.
    """

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._database: Database | None = None
        self._lock = asyncio.Lock()

    async def get(self) -> Database | None:
        if self._database is not None:
            return self._database
        dsn = self._settings.database_url
        if dsn is None:
            return None
        async with self._lock:
            if self._database is None:
                try:
                    self._database = await asyncio.wait_for(
                        Database.open(
                            dsn.get_secret_value(),
                            min_size=self._settings.database_pool_min_size,
                            max_size=self._settings.database_pool_max_size,
                        ),
                        timeout=5,
                    )
                except WrongDatabaseRole:
                    _LOGGER.error("MANTLE_DATABASE_URL must connect as the mantle_app role")
                except CONNECTION_ERRORS as error:
                    _LOGGER.warning("Database unavailable: %s", type(error).__name__)
        return self._database

    async def close(self) -> None:
        if self._database is not None:
            await self._database.close()
            self._database = None


class DependencyReadiness:
    def __init__(self, settings: Settings, databases: DatabaseProvider) -> None:
        self._settings = settings
        self._databases = databases

    async def _check_database(self) -> tuple[str, ...]:
        database = await self._databases.get()
        if database is None:
            return ("database",)
        try:
            current = await asyncio.wait_for(database.schema_ready(), timeout=2)
        except TimeoutError:
            return ("database",)
        return () if current else ("migrations",)

    async def unavailable(self) -> tuple[str, ...]:
        database, storage = await asyncio.gather(
            self._check_database(), asyncio.to_thread(_check_storage, self._settings.storage_path)
        )
        return database + (() if storage else ("storage",))

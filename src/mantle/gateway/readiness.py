import asyncio
from pathlib import Path
from tempfile import TemporaryFile

from mantle.core.settings import Settings
from mantle.substrate.database import check_database


def _check_storage(path: Path) -> bool:
    try:
        with TemporaryFile(dir=path) as file:
            file.write(b"ready")
            file.flush()
    except OSError:
        return False
    return True


class DependencyReadiness:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    async def _check_database(self) -> bool:
        dsn = self._settings.database_url
        if dsn is None:
            return False
        try:
            return await asyncio.wait_for(check_database(dsn.get_secret_value()), timeout=2)
        except TimeoutError:
            return False

    async def unavailable(self) -> tuple[str, ...]:
        database, storage = await asyncio.gather(
            self._check_database(), asyncio.to_thread(_check_storage, self._settings.storage_path)
        )
        checks = (("database", database), ("storage", storage))
        return tuple(name for name, available in checks if not available)

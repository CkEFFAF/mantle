from typing import Protocol


class Readiness(Protocol):
    async def unavailable(self) -> tuple[str, ...]: ...

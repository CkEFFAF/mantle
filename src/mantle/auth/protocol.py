from typing import Protocol

from mantle.core.principal import Principal


class AuthPort(Protocol):
    """Boundary for the auth package."""

    async def resolve_principal(self) -> Principal | None: ...

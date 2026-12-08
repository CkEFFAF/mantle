from mantle.core.principal import Principal

from .protocol import AuthPort


class FakeAuth(AuthPort):
    """In-memory implementation of the auth boundary."""

    def __init__(self, principal: Principal | None = None) -> None:
        self._principal = principal

    async def resolve_principal(self) -> Principal | None:
        return self._principal

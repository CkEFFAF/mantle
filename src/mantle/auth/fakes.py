from mantle.core.principal import Principal

from .mail import MailMessage
from .protocol import AuthPort


class FakeAuth(AuthPort):
    """In-memory implementation of the auth boundary."""

    def __init__(self, principal: Principal | None = None) -> None:
        self._principal = principal

    async def resolve_principal(self) -> Principal | None:
        return self._principal


class RecordingMailer:
    """Record auth messages in tests without opening a network connection."""

    def __init__(self) -> None:
        self._messages: list[MailMessage] = []

    @property
    def messages(self) -> tuple[MailMessage, ...]:
        return tuple(self._messages)

    async def send(self, message: MailMessage) -> None:
        self._messages.append(message)

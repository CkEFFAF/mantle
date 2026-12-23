"""Find the access token a device was given for the experiment SDK (m32 §4.18)."""

from datetime import datetime
from uuid import UUID

from mantle.auth.tokens import TokenService
from mantle.core.principal import Principal
from mantle.substrate.auth_protocol import TokenListing

_KIND = "实验 SDK · "


def _mark(device_id: UUID) -> str:
    """Ends the token's name, so the token of a device is found again after it is renamed."""
    return f"· {device_id.hex[-12:]}"


def token_name(device: str, device_id: UUID) -> str:
    title = "".join(c for c in device if c.isprintable())[:60].strip()
    return f"{_KIND}{title} {_mark(device_id)}"


async def device_tokens(
    service: TokenService, principal: Principal, device_id: UUID, now: datetime
) -> list[TokenListing]:
    """The tokens made here for this device that still work."""
    found: list[TokenListing] = []
    cursor: UUID | None = None
    while True:
        page = await service.list(principal, limit=100, cursor=cursor)
        found += [
            item
            for item in page.items
            if item.info.name.startswith(_KIND)
            and item.info.name.endswith(_mark(device_id))
            and item.info.revoked_at is None
            and item.info.expires_at > now
        ]
        cursor = page.next_cursor
        if cursor is None:
            return found

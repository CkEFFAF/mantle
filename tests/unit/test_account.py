from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from uuid import UUID

import pytest

from mantle.auth.account import AccountService
from mantle.auth.principal import _issue_principal
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.principal import PrincipalKind
from mantle.substrate.auth_fakes import InMemoryAccountStore, InMemoryAuthStore
from mantle.substrate.auth_protocol import SessionRecord, UserRecord
from mantle.substrate.events_fakes import InMemoryEventLog


async def test_account_service_holds_owner_boundary_and_masks_session_metadata() -> None:
    clock = FakeClock(datetime(2026, 12, 9, tzinfo=UTC))
    auth = InMemoryAuthStore()
    events = InMemoryEventLog(clock)
    store = InMemoryAccountStore(auth, events)
    service = AccountService(store, clock)
    now = clock.now()
    owner = UUID(int=900_071)
    stranger = UUID(int=900_072)
    session_id = UUID(int=900_073)
    await auth.create_user(
        UserRecord(owner, "owner", "owner@example.test", "fixture", "active", now)
    )
    await auth.create_session(
        SessionRecord(
            session_id,
            owner,
            b"s" * 32,
            b"c" * 32,
            now,
            now,
            now + timedelta(days=1),
            now + timedelta(days=2),
            client_ip=ip_address("2001:db8:4567:1::9"),
        )
    )
    current = _issue_principal(kind=PrincipalKind.SESSION, user_id=owner, session_id=session_id)
    peer = _issue_principal(
        kind=PrincipalKind.SESSION, user_id=stranger, session_id=UUID(int=900_074), is_admin=True
    )
    caller_sessions = await service.sessions(current)
    assert (
        caller_sessions[0].current and caller_sessions[0].client_ip_prefix == "2001:db8:4567::/48"
    )
    with pytest.raises(MantleError) as denied:
        await service.revoke(peer, session_id)
    assert denied.value.code is ErrorCode.NOT_FOUND
    with pytest.raises(MantleError) as zone:
        await service.update_profile(current, {"time_zone": "Unknown/Zone"})
    assert zone.value.code is ErrorCode.VALIDATION_FAILED and zone.value.details == {
        "field": "time_zone"
    }
    await service.logout(current)
    assert await service.sessions(current) == []

from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import SecretBytes, SecretStr

from mantle.auth.fakes import RecordingMailer
from mantle.auth.management import ManagementService
from mantle.auth.passwords import PasswordHasher
from mantle.auth.principal import _issue_principal
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.principal import PrincipalKind
from mantle.core.secrets import KeyRing
from mantle.core.settings import PasswordKdfSettings
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth_fakes import (
    InMemoryAuthStore,
    InMemoryManagementStore,
    InMemoryTokenStore,
)
from mantle.substrate.auth_protocol import SessionRecord, UserRecord
from mantle.substrate.events_fakes import InMemoryEventLog


async def test_management_requires_an_admin_session_and_checks_recovery_delivery() -> None:
    now = datetime(2026, 12, 9, tzinfo=UTC)
    clock = FakeClock(now)
    ids = UUID7Source(clock)
    auth = InMemoryAuthStore()
    admin = InMemoryInstanceAdmin(clock)
    events = InMemoryEventLog(clock)
    store = InMemoryManagementStore(auth, admin, events, InMemoryTokenStore(auth, admin, events))
    admin_id, member_id, session_id = UUID(int=1), UUID(int=2), UUID(int=3)
    for identity, name in ((admin_id, "manager"), (member_id, "member")):
        await auth.create_user(
            UserRecord(
                identity,
                name,
                f"{name}@example.test",
                "fixture",
                "active",
                now,
                is_admin=identity == admin_id,
            )
        )
    await auth.create_session(
        SessionRecord(
            session_id,
            admin_id,
            b"a" * 32,
            b"b" * 32,
            now,
            now,
            now + timedelta(hours=1),
            now + timedelta(hours=2),
            step_up_at=now,
        )
    )
    passwords = PasswordHasher(
        KeyRing(SecretBytes(b"x" * 32), {}), PasswordKdfSettings(time_cost=1, memory_cost_kib=8)
    )
    manual = ManagementService(store, passwords, clock, ids, mailer=None, public_url=None)
    operator = _issue_principal(
        kind=PrincipalKind.SESSION,
        user_id=admin_id,
        session_id=session_id,
        is_admin=True,
        step_up_at=now,
    )
    token = _issue_principal(
        kind=PrincipalKind.PAT, user_id=admin_id, token_id=UUID(int=4), is_admin=True
    )
    with pytest.raises(MantleError) as denied:
        await manual.settings(token)
    assert denied.value.code is ErrorCode.FORBIDDEN
    with pytest.raises(MantleError) as invalid:
        await manual.issue_invite(operator, now)
    assert invalid.value.code is ErrorCode.VALIDATION_FAILED
    with pytest.raises(MantleError) as weak:
        await manual.create_user(operator, "new_member", "new@example.test", SecretStr("short"))
    assert weak.value.details == {"field": "password"}
    with pytest.raises(MantleError) as unavailable:
        await manual.issue_reset(operator, member_id, manual=False)
    assert unavailable.value.code is ErrorCode.SERVICE_UNAVAILABLE

    reset = await manual.issue_reset(operator, member_id, manual=True)
    assert reset.url.startswith("/password-reset#token=")
    assert reset.expires_at == now + timedelta(minutes=30)
    assert reset.url not in repr(reset)
    mailer = RecordingMailer()
    emailed = ManagementService(
        store,
        passwords,
        clock,
        ids,
        mailer=mailer,
        public_url="https://mantle.example.test",
    )
    with pytest.raises(MantleError) as conflict:
        await emailed.issue_reset(operator, member_id, manual=True)
    assert conflict.value.code is ErrorCode.STATE_CONFLICT
    notice = await emailed.issue_reset(operator, member_id, manual=False)
    await emailed.deliver_reset(notice)
    assert mailer.messages[0].recipient == "member@example.test"
    assert notice.url in mailer.messages[0].text
    clock.advance(timedelta(minutes=11))
    with pytest.raises(MantleError) as expired:
        await emailed.change_user(operator, member_id, "suspend")
    assert expired.value.code is ErrorCode.STEP_UP_REQUIRED
    assert (await emailed.settings(operator)).registration_mode == "invite"

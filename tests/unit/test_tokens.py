from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import UUID

import pytest
from pydantic import SecretBytes

from mantle.auth.principal import _issue_principal
from mantle.auth.tokens import TokenService
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.grants import GrantOperation, covers, grant_scope, parse_operation
from mantle.core.ids import UUID7Source
from mantle.core.principal import Grant, PrincipalKind
from mantle.core.secrets import KeyRing
from mantle.substrate.admin_fakes import InMemoryInstanceAdmin
from mantle.substrate.auth_fakes import InMemoryAuthStore, InMemoryTokenStore
from mantle.substrate.auth_protocol import SessionRecord, UserRecord
from mantle.substrate.events_fakes import InMemoryEventLog

NOW = datetime(2026, 12, 9, tzinfo=UTC)
OWNER = UserRecord(
    UUID(int=1_140_001),
    "unit_pat",
    "unit-pat@example.test",
    "fixture",
    "active",
    NOW,
    is_admin=True,
)
SESSION = SessionRecord(
    UUID(int=1_140_002),
    OWNER.id,
    b"s" * 32,
    b"c" * 32,
    NOW,
    NOW,
    NOW + timedelta(hours=2),
    NOW + timedelta(hours=4),
    step_up_at=NOW,
)
ROOT = f"user:{OWNER.id}"
PROFILE = Grant(ROOT, ("account.read",))


def test_grants_match_scope_boundaries_and_qualified_operations() -> None:
    subtree = ROOT + "/project:paper"
    grant = Grant(subtree + "/**", ("records.write:Paper|Note", "sessions.open:research"))
    assert grant_scope(grant.scope_pattern) == subtree
    assert covers(grant, subtree, GrantOperation.RECORDS_WRITE, "Paper")
    assert covers(grant, subtree + "/task:run", GrantOperation.RECORDS_WRITE, "Note")
    assert covers(grant, subtree, GrantOperation.SESSIONS_OPEN, "research")
    assert not covers(grant, subtree + "s/task:run", GrantOperation.RECORDS_WRITE, "Paper")
    assert not covers(grant, subtree, GrantOperation.RECORDS_WRITE, "Other")
    assert not covers(grant, subtree, GrantOperation.RECORDS_WRITE, None)
    assert not covers(grant, subtree, GrantOperation.SESSIONS_OPEN, "other")
    assert not covers(grant, ROOT, GrantOperation.SESSIONS_OPEN, "research")
    for invalid in (ROOT + "/*", ROOT + "/**/task:child", ROOT + "/../task:child"):
        with pytest.raises(ValueError):
            grant_scope(invalid)
    for invalid in ("account.read:all", "unknown.write", "records.write:A||B", "sessions.open:*"):
        with pytest.raises(ValueError):
            parse_operation(invalid)


@pytest.mark.parametrize(
    ("pattern", "confirmation_required", "denial"),
    [
        (ROOT, False, ErrorCode.SCOPE_FORBIDDEN),
        (ROOT + "/**", False, None),
        (ROOT + "/**", True, ErrorCode.APPROVAL_REQUIRED),
    ],
)
async def test_descendant_reads_respect_token_scope_and_confirmation(
    pattern: str, confirmation_required: bool, denial: ErrorCode | None
) -> None:
    clock = FakeClock(NOW)
    store = InMemoryTokenStore(
        InMemoryAuthStore(), InMemoryInstanceAdmin(clock), InMemoryEventLog(clock)
    )
    service = TokenService(store, KeyRing(SecretBytes(b"x" * 32), {}), clock, UUID7Source(clock))
    grants = (Grant(pattern, ("records.read",)),)
    if confirmation_required:
        grants += (Grant(ROOT + "/project:restricted", ("records.read",), "always"),)
    principal = _issue_principal(
        kind=PrincipalKind.PAT, user_id=OWNER.id, token_id=UUID(int=55), grants=grants
    )
    await service.require_grant(principal, GrantOperation.RECORDS_READ, ROOT)
    if denial is None:
        await service.require_grant(
            principal, GrantOperation.RECORDS_READ, ROOT, include_descendants=True
        )
    else:
        with pytest.raises(MantleError) as error:
            await service.require_grant(
                principal, GrantOperation.RECORDS_READ, ROOT, include_descendants=True
            )
        assert error.value.code is denial


async def test_rotated_keys_and_active_account_policy_control_bearer_authentication() -> None:
    clock = FakeClock(NOW)
    events = InMemoryEventLog(clock)
    auth = InMemoryAuthStore()
    await auth.create_user(OWNER)
    await auth.create_session(SESSION)
    admin = InMemoryInstanceAdmin(clock)
    store = InMemoryTokenStore(auth, admin, events)
    old, new = SecretBytes(b"a" * 32), SecretBytes(b"b" * 32)
    ids = UUID7Source(clock)
    service = TokenService(store, KeyRing(old, {}), clock, ids)
    browser = _issue_principal(
        kind=PrincipalKind.SESSION,
        user_id=OWNER.id,
        session_id=SESSION.id,
        step_up_at=NOW,
    )
    result = await service.create(browser, "Test script", NOW + timedelta(hours=1), (PROFILE,))
    assert result.token not in repr(result)
    retained = TokenService(store, KeyRing(new, {"v1": old}), clock, ids)
    cleared = TokenService(store, KeyRing(new, {}), clock, ids)
    assert await cleared.authenticate_bearer(result.token) is None
    verified = await retained.authenticate_bearer(result.token)
    assert verified is not None and verified.touch
    assert verified.principal.grants == (PROFILE,)
    assert verified.principal.kind is PrincipalKind.PAT
    assert verified.principal.step_up_at is None and not verified.principal.is_admin
    await retained.require_grant(verified.principal, GrantOperation.ACCOUNT_READ, ROOT)
    with pytest.raises(MantleError) as missing_grant:
        await retained.require_grant(verified.principal, GrantOperation.EVENTS_READ, ROOT)
    assert missing_grant.value.code is ErrorCode.SCOPE_FORBIDDEN
    with pytest.raises(MantleError) as other_owner:
        await retained.require_grant(
            verified.principal, GrantOperation.ACCOUNT_READ, f"user:{UUID(int=123)}"
        )
    assert other_owner.value.code is ErrorCode.NOT_FOUND
    await retained.touch(verified)
    again = await retained.authenticate_bearer(result.token)
    assert again is not None and not again.touch

    policy = await admin.registration_policy()
    assert await admin.update_settings(policy.settings_version, {"mfa_required": "all"}) is not None
    assert await retained.authenticate_bearer(result.token) is None
    auth.users[OWNER.id] = replace(OWNER, mfa_enabled=True)
    assert await retained.authenticate_bearer(result.token) is not None
    auth.users[OWNER.id] = replace(OWNER, status="suspended", mfa_enabled=True)
    assert await retained.authenticate_bearer(result.token) is None
    auth.users[OWNER.id] = replace(OWNER, mfa_enabled=True)
    clock.advance(timedelta(hours=1))
    assert await retained.authenticate_bearer(result.token) is None


async def test_token_create_requires_recent_browser_and_valid_grants() -> None:
    clock = FakeClock(NOW)
    auth = InMemoryAuthStore()
    await auth.create_user(OWNER)
    await auth.create_session(SESSION)
    store = InMemoryTokenStore(auth, InMemoryInstanceAdmin(clock), InMemoryEventLog(clock))
    service = TokenService(store, KeyRing(SecretBytes(b"a" * 32), {}), clock, UUID7Source(clock))
    browser = _issue_principal(
        kind=PrincipalKind.SESSION,
        user_id=OWNER.id,
        session_id=SESSION.id,
        step_up_at=NOW,
    )
    for name, expiry, grants in (
        ("  ", NOW + timedelta(days=1), (PROFILE,)),
        ("script", NOW + timedelta(days=366), (PROFILE,)),
        ("script", NOW + timedelta(days=1), ()),
        ("script", NOW + timedelta(days=1), (Grant(ROOT, ("unsupported",)),)),
    ):
        with pytest.raises(MantleError) as invalid:
            await service.create(browser, name, expiry, grants)
        assert invalid.value.code is ErrorCode.VALIDATION_FAILED
    with pytest.raises(MantleError) as forbidden:
        await service.create(
            browser,
            "script",
            NOW + timedelta(days=1),
            (Grant(f"user:{UUID(int=2)}", ("account.read",)),),
        )
    assert forbidden.value.code is ErrorCode.SCOPE_FORBIDDEN
    clock.advance(timedelta(minutes=11))
    with pytest.raises(MantleError) as expired:
        await service.create(browser, "script", NOW + timedelta(days=1), (PROFILE,))
    assert expired.value.code is ErrorCode.STEP_UP_REQUIRED
    assert (await service.list(browser, limit=50, cursor=None)).items == ()

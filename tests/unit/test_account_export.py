import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import UUID
from zipfile import ZipFile

import pytest

from mantle.auth.account import DELETION_WAIT, AccountClosure
from mantle.auth.principal import _issue_principal
from mantle.core.errors import ErrorCode, MantleError
from mantle.core.fakes import FakeClock
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.tenancy import TenantContext
from mantle.files.account_export import AccountExport
from mantle.files.account_purge import purge_accounts
from mantle.files.objects import Prepared
from mantle.substrate.account_export_fakes import InMemoryAccountExport
from mantle.substrate.account_export_protocol import (
    EXPORTED,
    NOT_EXPORTED,
    ExportedFile,
    folder_path,
    safe_name,
)
from mantle.substrate.auth_fakes import (
    InMemoryAccountClosure,
    InMemoryAccountStore,
    InMemoryAuthStore,
)
from mantle.substrate.auth_protocol import STEP_UP_TTL, UserRecord
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.library_protocol import StorageUnavailable

NOW = datetime(2026, 12, 22, tzinfo=UTC)
ADMIN, MEMBER = UUID(int=1), UUID(int=2)


class Objects:
    def __init__(self, files: dict[str, bytes], broken: str = "") -> None:
        self.files = files
        self.broken = broken

    async def put(self, user: UUID, file: Prepared) -> None:
        raise AssertionError

    async def open(self, user: UUID, sha: str, start: int, size: int) -> AsyncIterator[bytes]:
        if sha not in self.files:
            raise StorageUnavailable
        data = self.files[sha]

        async def chunks() -> AsyncIterator[bytes]:
            for at in range(0, len(data), 7):
                yield data[at : at + 7]

        return chunks()

    async def delete(self, user: UUID, sha: str) -> None:
        if sha == self.broken:
            raise StorageUnavailable
        self.files.pop(sha, None)


def _principal(user: UUID, *, stepped: datetime | None = NOW, admin: bool = False) -> Principal:
    return _issue_principal(
        kind=PrincipalKind.SESSION,
        user_id=user,
        session_id=UUID(int=9),
        is_admin=admin,
        step_up_at=stepped,
    )


async def test_export_streams_rows_and_files_and_reports_what_is_missing() -> None:
    store = InMemoryAccountExport()
    ctx = TenantContext(MEMBER)
    store.owned[(MEMBER, "messages")] = ['{"text": "你好"}', '{"text": "b"}']
    store.owned[(ADMIN, "memory_items")] = ['{"text": "someone else"}']
    store.library[MEMBER] = [
        ExportedFile("论文/a.pdf", "a", 20),
        ExportedFile("论文/A.pdf", "b", 3),
        ExportedFile("gone.txt", "missing", 5),
    ]
    objects = Objects({"a": b"x" * 20, "b": b"abc"})
    blocks = [b async for b in AccountExport(store, objects, FakeClock(NOW)).stream(ctx)]
    with ZipFile(BytesIO(b"".join(blocks))) as archive:
        assert archive.testzip() is None
        assert archive.namelist() == [
            "README.txt",
            "data/conversations/messages.jsonl",
            "files/论文/a.pdf",
            "files/论文/A (2).pdf",
            "manifest.json",
        ]
        rows = archive.read("data/conversations/messages.jsonl").decode().splitlines()
        assert [json.loads(row)["text"] for row in rows] == ["你好", "b"]
        assert archive.read("files/论文/a.pdf") == b"x" * 20
        manifest = json.loads(archive.read("manifest.json"))
    assert manifest["rows"] == {"messages": 2}
    assert manifest["files"] == 2 and manifest["unreadable_files"] == ["files/gone.txt"]


def test_paths_are_safe_and_every_table_is_listed_once() -> None:
    top, loop = UUID(int=11), UUID(int=12)
    assert folder_path({top: (None, "a/b"), loop: (top, "..")}, loop) == "a_b/_"
    assert len(folder_path({loop: (loop, "x")}, loop).split("/")) == 64
    assert safe_name(' con:1\n". ') == "con_1__"
    tables = [t for group in EXPORTED.values() for t in group.split()]
    tables += [t for group in NOT_EXPORTED for t in group.split()]
    assert len(tables) == len(set(tables))


async def test_deletion_waits_a_week_can_be_undone_and_protects_shared_roles() -> None:
    clock = FakeClock(NOW)
    auth = InMemoryAuthStore()
    events = InMemoryEventLog(clock)
    for key, name, admin in ((ADMIN, "alice", True), (MEMBER, "Bob", False)):
        await auth.create_user(
            UserRecord(key, name, f"{name}@example.test", "x", "active", NOW, is_admin=admin)
        )
    store = InMemoryAccountClosure(auth, events)
    accounts = InMemoryAccountStore(auth, events)
    service = AccountClosure(store, accounts, clock)

    async def refused(principal: Principal, name: str) -> tuple[ErrorCode, object]:
        with pytest.raises(MantleError) as error:
            await service.request(principal, name)
        return error.value.code, error.value.details.get("reason")

    stale = _principal(MEMBER, stepped=NOW - STEP_UP_TTL - timedelta(seconds=1))
    assert (await refused(stale, "bob"))[0] is ErrorCode.STEP_UP_REQUIRED
    assert (await refused(_principal(MEMBER), "alice"))[0] is ErrorCode.VALIDATION_FAILED
    assert await refused(_principal(ADMIN, admin=True), "alice") == (
        ErrorCode.STATE_CONFLICT,
        "last_admin",
    )
    store.sole_group_owners.add(MEMBER)
    assert (await refused(_principal(MEMBER), "bob"))[1] == "group_owner"
    store.sole_group_owners.clear()

    at = await service.request(_principal(MEMBER), " bob ")
    assert at == NOW + DELETION_WAIT
    assert await service.request(_principal(MEMBER), "bob") == at
    profile = await accounts.profile(MEMBER)
    assert profile is not None and profile.delete_after == at
    await service.cancel(_principal(MEMBER))
    await service.cancel(_principal(MEMBER))
    assert await store.due(at) == []
    kinds = [event.type for event in await events.list(TenantContext(MEMBER))]
    assert kinds == ["user.deletion_requested", "user.deletion_cancelled"]

    await service.request(_principal(MEMBER), "bob")
    store.files[MEMBER] = ["a", "b"]
    objects = Objects({"a": b"1", "b": b"2", "c": b"3"}, broken="b")
    assert await purge_accounts(store, objects, clock) == 0
    clock.advance(DELETION_WAIT)
    # A storage failure keeps the rows, so the next run knows what is left to remove.
    assert await purge_accounts(store, objects, clock) == 0 and MEMBER in auth.users
    objects.broken = ""
    assert await purge_accounts(store, objects, clock) == 1
    assert set(auth.users) == {ADMIN} and set(objects.files) == {"c"}

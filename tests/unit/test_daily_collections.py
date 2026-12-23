"""Collections service and the row path through the inbox and bot tools (D-03)."""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, cast
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.daily.collections import Vault, check_value, split_values
from mantle.daily.inbox import Inbox
from mantle.daily.templates import TEMPLATES
from mantle.runtime.daily_tools import build_daily_tools
from mantle.runtime.tools import ToolContext, ToolError
from mantle.substrate.captures_fakes import InMemoryCaptureStore
from mantle.substrate.captures_protocol import (
    Capture,
    CaptureSource,
    InvalidCapture,
    RouteRule,
    RuleMatch,
)
from mantle.substrate.collections_fakes import InMemoryCollectionStore
from mantle.substrate.collections_protocol import (
    Field,
    InvalidCollection,
    Readers,
    check_collection,
)
from mantle.substrate.daily_fakes import InMemoryPlannerStore

ME = TenantContext(UUID(int=5501))
THEM = TenantContext(UUID(int=5502))
NOW = datetime(2026, 12, 19, 2, tzinfo=UTC)
BOT = UUID(int=0x5500_0099)


def world() -> tuple[Vault, Inbox]:
    counter = iter(range(1, 10_000))

    def ids() -> UUID:
        return UUID(int=0x5500_0000 + next(counter))

    clock = FakeClock(NOW)
    vault = Vault(InMemoryCollectionStore(), ids, clock.now)

    async def member(ctx: TenantContext, bot_id: UUID) -> bool:
        return ctx == ME and bot_id == BOT

    box = Inbox(
        InMemoryCaptureStore(),
        InMemoryPlannerStore(),
        None,
        ids,
        clock.now,
        vault=vault,
        daily_member=member,
    )
    return vault, box


def test_every_template_is_a_valid_collection() -> None:
    from mantle.substrate.collections_protocol import Collection

    assert len(TEMPLATES) == 12 and len({t.key for t in TEMPLATES}) == 12
    for t in TEMPLATES:
        check_collection(
            Collection(UUID(int=1), t.key, t.name, t.icon, t.description, fields=t.fields)
        )
    assert any(f.private for f in next(t for t in TEMPLATES if t.key == "ids").fields)


@pytest.mark.parametrize(
    ("field", "value", "stored"),
    [
        (Field("d", "日期", "date"), "2026-12-24", "2026-12-24"),
        (
            Field("m", "金额", "money", {"currency": "CNY"}),
            459,
            {"amount": "459.00", "currency": "CNY"},
        ),
        (
            Field("m", "金额", "money"),
            {"amount": "9.9", "currency": "USD"},
            {"amount": "9.90", "currency": "USD"},
        ),
        (Field("s", "状态", "select", {"choices": ["在读", "读完"]}), "在读", "在读"),
        (Field("ms", "标签", "multiselect", {"choices": ["a", "b"]}), ["a", "a", "b"], ["a", "b"]),
        (Field("u", "链接", "url"), " https://effaf.me ", "https://effaf.me"),
        (Field("b", "完成", "bool"), True, True),
        (Field("n", "学分", "number"), 2.5, 2.5),
    ],
)
def test_values_are_checked_and_normalized(field: Field, value: Any, stored: Any) -> None:
    assert check_value(field, value) == stored


@pytest.mark.parametrize(
    ("field", "value"),
    [
        (Field("d", "日期", "date"), "2026.11"),
        (Field("m", "金额", "money"), "很多"),
        (Field("m", "金额", "money"), {"amount": "1", "currency": "rmb"}),
        (Field("s", "状态", "select", {"choices": ["在读"]}), "想读"),
        (Field("u", "链接", "url"), "javascript:alert(1)"),
        (Field("n", "学分", "number"), True),
        (Field("t", "名称"), "x" * 501),
    ],
)
def test_bad_values_name_the_field(field: Field, value: Any) -> None:
    with pytest.raises(InvalidCollection, match=field.key):
        check_value(field, value)


async def test_template_rows_split_private_values() -> None:
    vault, _ = world()
    ids = await vault.from_template(ME, "ids")
    again = await vault.from_template(ME, "ids")
    assert (ids.key, again.key) == ("ids", "ids_2")
    with pytest.raises(InvalidCollection, match="kind"):
        await vault.add_row(ME, ids.id, {"number": "E1"})  # required field missing
    with pytest.raises(InvalidCollection, match="nickname"):
        await vault.add_row(ME, ids.id, {"kind": "护照", "nickname": "x"})
    row = await vault.add_row(ME, ids.id, {"kind": "护照", "number": "E1", "expires": "2027-02-14"})
    assert row.values == {"kind": "护照", "expires": "2027-02-14"} and row.secret_keys == (
        "number",
    )
    assert await vault.store.reveal(ME, row.id) == {"number": "E1"}
    edited = await vault.update_row(ME, row.id, {"kind": "护照（新）", "number": None}, row.version)
    assert edited.secret_keys == () and edited.values == {"kind": "护照（新）"}
    unconfirmed = await vault.add_row(ME, ids.id, {"kind": "学生证"}, confirmed=False)
    assert (await vault.confirm(ME, unconfirmed.id, 1)).confirmed
    with pytest.raises(InvalidCollection):
        await vault.from_template(ME, "nope")
    with pytest.raises(InvalidCollection):
        split_values(ids, {"expires": "明年"}, creating=False)


async def test_row_captures_never_carry_private_values() -> None:
    vault, box = world()
    profile = await vault.from_template(ME, "profile")
    ids = await vault.from_template(ME, "ids")

    def capture(n: int, collection: str, values: dict[str, Any]) -> Capture:
        return Capture(
            vault.new_id(),
            "row",
            f"捕获 {n}",
            {"collection": collection, "values": values},
            CaptureSource("conversation", "c1", "和研究伙伴的对话"),
            bot_id=BOT,
            dedupe_key=f"row-{n}",
        )

    sent = await box.submit(
        ME,
        capture(1, "profile", {"when": "2026.11", "title": "校级一等奖学金", "category": "获奖"}),
    )
    assert sent.outcome == "pending" and sent.capture is not None
    done = await box.accept(ME, sent.capture.id, 1)
    (row,) = await vault.store.rows(ME, profile.id)
    assert done.capture.result == {
        "kind": "row",
        "id": str(row.id),
        "collection_id": str(profile.id),
    }
    assert row.source.kind == "capture" and row.values["title"] == "校级一等奖学金"
    # A bot may not hand over a private value: the capture stays pending.
    risky = await box.submit(ME, capture(2, "ids", {"kind": "身份证", "number": "110101"}))
    assert risky.capture is not None
    with pytest.raises(InvalidCapture):
        await box.accept(ME, risky.capture.id, 1)
    assert await vault.store.rows(ME, ids.id) == []
    # Undo removes the row again.
    await box.undo(ME, sent.capture.id, done.capture.version)
    assert await vault.store.rows(ME, profile.id) == []
    # Users may let rows in automatically (m34 §2.1: todo and row).
    await box.captures.save_rule(
        ME, RouteRule(vault.new_id(), RuleMatch(kind="row", bot_id=BOT), "auto_accept"), NOW
    )
    auto = await box.submit(ME, capture(3, "profile", {"title": "数学建模省一"}))
    assert auto.outcome == "accepted"


async def test_bots_read_only_shared_collections_without_private_fields() -> None:
    vault, box = world()
    contacts = await vault.from_template(ME, "contacts")
    await vault.add_row(
        ME, contacts.id, {"name": "妈妈", "relation": "家人", "phone": "13800000000"}
    )
    secret = await vault.from_template(ME, "ids")
    await vault.add_row(ME, secret.id, {"kind": "护照"})

    async def submit(ctx: TenantContext, draft: Capture) -> tuple[str, UUID | None]:
        return "pending", None

    tools = {
        t.name: t
        for t in build_daily_tools(submit=submit, ids=vault.new_id, collections=vault.store)
    }
    query = tools["daily.collection.query"]
    assert query.action_class == "read"
    bot = SimpleNamespace(id=BOT, name="生活助理", scope_id="x", projects=[])
    call = ToolContext(
        ME, cast(Any, bot), cast(Any, SimpleNamespace(conversation_id=None)), cast(Any, None)
    )
    assert "not shared" in (await query.handler(call, {})).content
    with pytest.raises(ToolError):
        await query.handler(call, {"collection": "contacts"})
    await vault.store.update_collection(
        ME, replace(contacts, readers=Readers("bots", (BOT,))), NOW, expected=1
    )
    listing = (await query.handler(call, {})).content
    assert "contacts" in listing and "电话" not in listing and "ids" not in listing
    rows = (await query.handler(call, {"collection": "contacts"})).content
    assert "妈妈" in rows and "13800000000" not in rows
    with pytest.raises(ToolError):
        await query.handler(call, {"collection": "ids"})

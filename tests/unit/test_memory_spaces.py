import asyncio
from dataclasses import dataclass, replace
from datetime import timedelta
from itertools import count
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.memory.spaces import MemorySpaceService
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.groups_fakes import InMemoryGroupStore
from mantle.substrate.memory_fakes import InMemoryMemoryStore
from mantle.substrate.memory_protocol import (
    InvalidMemory,
    MemoryChanges,
    MemoryConflict,
    MemoryDraft,
    MemoryForbidden,
    MemoryNotFound,
    Sensitivity,
)
from mantle.substrate.memory_spaces_fakes import InMemoryMemorySpaceStore
from mantle.substrate.memory_spaces_protocol import SpaceRules
from mantle.substrate.protocol import Owner
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import Scope, user_root

GROUP, BOT, SOURCE = (UUID(int=x) for x in range(20, 23))
OWNER, EDITOR, OTHER = (TenantContext(UUID(int=x), (GROUP,), (GROUP,)) for x in range(1, 4))
VIEWER = TenantContext(UUID(int=4), (GROUP,))
OUTSIDER = TenantContext(UUID(int=5))


@dataclass
class Lab:
    service: MemorySpaceService
    store: InMemoryMemorySpaceStore
    memory: InMemoryMemoryStore
    groups: InMemoryGroupStore
    clock: FakeClock


@pytest.fixture
async def lab() -> Lab:
    clock = FakeClock()
    now = clock.now()
    ids = count(100)
    events = InMemoryEventLog(clock)
    groups = InMemoryGroupStore(
        events,
        {
            OWNER.user_id: "owner",
            EDITOR.user_id: "editor",
            OTHER.user_id: "other",
            VIEWER.user_id: "viewer",
            OUTSIDER.user_id: "outsider",
        },
    )
    await groups.create(OWNER, GROUP, "Lab", now)
    await groups.set_member(OWNER, GROUP, "editor", "editor", now)
    await groups.set_member(OWNER, GROUP, "other", "editor", now)
    await groups.set_member(OWNER, GROUP, "viewer", "viewer", now)
    scopes = InMemoryScopeStore(
        events,
        [Scope(f"group:{GROUP}", Owner.group(GROUP), "group", None, "Lab", "active", {}, now, now)],
    )
    for ctx in (OWNER, EDITOR, OUTSIDER):
        await scopes.roots(ctx, now)
    memory = InMemoryMemoryStore(events, scopes)
    store = InMemoryMemorySpaceStore(groups, memory, events, lambda: UUID(int=next(ids)))
    return Lab(MemorySpaceService(store, memory, clock), store, memory, groups, clock)


async def test_direct_share_only_copies_publishable_content_and_tier(lab: Lab) -> None:
    await lab.service.put_rules(OWNER, GROUP, SpaceRules(submit="direct"))
    content = "Run the tests. 姓名：张三；alice@example.test, +1 (555) 555-0199"
    source = await lab.memory.remember(
        EDITOR,
        MemoryDraft(
            SOURCE,
            user_root(EDITOR.user_id),
            "fact",
            content,
            summary="private summary",
            provenance={"conversation_id": "private conversation"},
            tier="confirmed",
        ),
        lab.clock.now(),
    )
    shared = await lab.service.share(EDITOR, source.id, GROUP, redact=False)
    assert shared.state == "approved"
    assert shared.source_memory_id == SOURCE
    assert shared.result_memory_id is not None
    copy = await lab.memory.get(VIEWER, shared.result_memory_id)
    assert copy is not None
    assert copy.owner == Owner.group(GROUP)
    assert copy.content.startswith("Run the tests.")
    assert not any(fragment in copy.content for fragment in ("张三", "alice@", "555"))
    assert copy.summary is None
    assert copy.provenance == {"kind": "system", "ref": f"memory:{copy.id}"}
    assert str(SOURCE) not in str(copy.provenance)
    assert copy.tier == "confirmed"
    assert copy.trust == "internal"
    assert await lab.memory.get(EDITOR, SOURCE) == source
    assert await lab.memory.get(VIEWER, copy.id, bot_id=BOT) is None
    assert (await lab.service.proposals(OWNER, GROUP))[0].source_memory_id is None
    assert (await lab.service.spaces(VIEWER))[0].memory_count == 1


async def test_share_rule_can_allow_preserving_text_but_credentials_are_removed(lab: Lab) -> None:
    await lab.service.put_rules(OWNER, GROUP, SpaceRules(submit="direct", redact=False))
    item = await lab.memory.remember(
        EDITOR,
        MemoryDraft(
            SOURCE,
            user_root(EDITOR.user_id),
            "fact",
            "Contact: Dr Alice Smith, alice@example.test\nAuthorization: my-secret",
        ),
        lab.clock.now(),
    )
    proposed = await lab.service.share(EDITOR, item.id, GROUP, redact=False)
    assert "Dr Alice Smith, alice@example.test" in proposed.text
    assert "my-secret" not in proposed.text


async def test_self_confirmation_conflict_records_one_group_memory(lab: Lab) -> None:
    await lab.service.put_rules(OWNER, GROUP, SpaceRules(submit="self_confirm"))
    row = await lab.service.propose(EDITOR, GROUP, "fact", "Use the shared test plan.")
    assert row.state == "pending"
    assert (await lab.service.spaces(EDITOR))[0].pending_count == 1
    assert (await lab.service.spaces(OTHER))[0].pending_count == 0
    assert (await lab.service.spaces(OWNER))[0].memory_count == 0
    with pytest.raises(MemoryForbidden):
        await lab.service.decide(OWNER, row.id, "approve")
    with pytest.raises(MemoryNotFound):
        await lab.service.decide(OTHER, row.id, "approve")
    attempts = await asyncio.gather(
        lab.service.decide(EDITOR, row.id, "approve"),
        lab.service.decide(EDITOR, row.id, "approve"),
        return_exceptions=True,
    )
    assert sum(isinstance(attempt, MemoryConflict) for attempt in attempts) == 1
    assert (await lab.service.spaces(OWNER))[0].memory_count == 1
    assert (await lab.service.spaces(OWNER))[0].pending_count == 0


async def test_kind_requires_owner_and_owner_only_sees_redacted_source(lab: Lab) -> None:
    await lab.service.put_rules(OWNER, GROUP, SpaceRules(submit="direct"))
    item = await lab.memory.remember(
        EDITOR,
        MemoryDraft(SOURCE, user_root(EDITOR.user_id), "decision", "Review at noon."),
        lab.clock.now(),
    )
    row = await lab.service.share(EDITOR, item.id, GROUP)
    assert row.approval == "admin_approval"
    assert row.result_memory_id is None
    with pytest.raises(MemoryForbidden):
        await lab.service.decide(EDITOR, row.id, "approve")
    with pytest.raises(MemoryForbidden):
        await lab.service.decide(OWNER, row.id, "withdraw")
    approved = await lab.service.decide(OWNER, row.id, "approve")
    assert approved.result_memory_id is not None
    assert approved.source_memory_id is None


async def test_withdraw_reject_and_exact_expiry(lab: Lab) -> None:
    first = await lab.service.propose(EDITOR, GROUP, "decision", "Review at noon.")
    assert (await lab.service.decide(EDITOR, first.id, "withdraw")).state == "withdrawn"
    second = await lab.service.propose(EDITOR, GROUP, "decision", "Review in the morning.")
    rejected = await lab.service.decide(OWNER, second.id, "reject", "Ask bob@example.test")
    assert rejected.state == "rejected"
    assert rejected.reason == "Ask [REDACTED]"
    third = await lab.service.propose(EDITOR, GROUP, "decision", "Review in the afternoon.")
    lab.clock.advance(timedelta(days=30) - timedelta(microseconds=1))
    assert (await lab.service.proposals(EDITOR, GROUP, "pending")) == [third]
    lab.clock.advance(timedelta(microseconds=1))
    assert (await lab.service.proposals(EDITOR, GROUP, "expired"))[0].id == third.id
    assert not await lab.service.proposals(EDITOR, GROUP, "pending")
    with pytest.raises(MemoryConflict):
        await lab.service.decide(OWNER, third.id, "approve")


async def test_preview_rechecks_source_and_membership_before_direct_share(lab: Lab) -> None:
    await lab.service.put_rules(OWNER, GROUP, SpaceRules(submit="direct", redact=False))
    item = await lab.memory.remember(
        EDITOR,
        MemoryDraft(SOURCE, user_root(EDITOR.user_id), "fact", "Review synthetic@example.test"),
        lab.clock.now(),
    )
    preview = await lab.service.preview_share(EDITOR, item.id, GROUP)
    assert preview.approval == "direct" and "synthetic@" not in preview.text
    assert preview.source_version == item.version
    await lab.memory.update(
        EDITOR,
        item.id,
        MemoryChanges(content="This was never previewed."),
        item.version,
        lab.clock.now(),
    )
    with pytest.raises(MemoryConflict):
        await lab.service.share(
            EDITOR,
            item.id,
            GROUP,
            source_version=preview.source_version,
            rules_version=preview.rules_version,
        )
    fresh = await lab.service.preview_share(EDITOR, item.id, GROUP)
    await lab.groups.remove_member(OWNER, GROUP, EDITOR.user_id, lab.clock.now())
    with pytest.raises(MemoryNotFound):
        await lab.service.share(
            EDITOR,
            item.id,
            GROUP,
            source_version=fresh.source_version,
            rules_version=fresh.rules_version,
        )
    assert await lab.service.proposals(OWNER, GROUP) == []
    assert (await lab.service.spaces(OWNER))[0].memory_count == 0


async def test_changed_rules_and_changed_or_deleted_source_cannot_publish(lab: Lab) -> None:
    item = await lab.memory.remember(
        EDITOR,
        MemoryDraft(SOURCE, user_root(EDITOR.user_id), "decision", "Review at noon."),
        lab.clock.now(),
    )
    old = await lab.service.share(EDITOR, item.id, GROUP)
    rules = await lab.service.put_rules(OWNER, GROUP, SpaceRules())
    with pytest.raises(MemoryConflict) as stale_rules:
        await lab.service.decide(OWNER, old.id, "approve")
    assert stale_rules.value.current == rules.version
    assert (await lab.service.decide(OWNER, old.id, "reject")).state == "rejected"
    latest = await lab.service.share(EDITOR, item.id, GROUP)
    await lab.memory.update(
        EDITOR,
        item.id,
        MemoryChanges(content="Review in the morning."),
        item.version,
        lab.clock.now(),
    )
    with pytest.raises(MemoryConflict) as stale_source:
        await lab.service.decide(OWNER, latest.id, "approve")
    assert stale_source.value.current == 0
    deleted = await lab.service.share(EDITOR, item.id, GROUP)
    await lab.memory.retract(EDITOR, item.id, lab.clock.now())
    with pytest.raises(MemoryConflict):
        await lab.service.decide(OWNER, deleted.id, "approve")
    assert (await lab.service.spaces(OWNER))[0].memory_count == 0


async def test_viewer_foreign_member_and_stale_membership_get_checked(lab: Lab) -> None:
    assert await lab.service.spaces(OUTSIDER) == []
    with pytest.raises(MemoryNotFound):
        await lab.service.rules(OUTSIDER, GROUP)
    with pytest.raises(MemoryNotFound):
        await lab.service.rules(replace(OUTSIDER, group_ids=(GROUP,)), GROUP)
    with pytest.raises(MemoryForbidden):
        await lab.service.put_rules(EDITOR, GROUP, SpaceRules(submit="direct"))
    with pytest.raises(MemoryForbidden):
        await lab.service.propose(VIEWER, GROUP, "fact", "Run tests.")
    pending = await lab.service.propose(EDITOR, GROUP, "fact", "Run tests.")
    with pytest.raises(MemoryNotFound):
        await lab.service.decide(OUTSIDER, pending.id, "approve")
    await lab.groups.set_member(OWNER, GROUP, "editor", "viewer", lab.clock.now())
    with pytest.raises(MemoryConflict):
        await lab.service.decide(OWNER, pending.id, "approve")
    with pytest.raises(MemoryForbidden):
        await lab.service.decide(EDITOR, pending.id, "withdraw")
    await lab.groups.remove_member(OWNER, GROUP, EDITOR.user_id, lab.clock.now())
    with pytest.raises(MemoryNotFound):
        await lab.service.proposals(EDITOR, GROUP)
    assert (await lab.service.proposals(OWNER, GROUP, "withdrawn"))[0].id == pending.id


async def test_bot_identity_cannot_be_spoofed_and_cannot_publish_directly(lab: Lab) -> None:
    rules = await lab.service.put_rules(OWNER, GROUP, SpaceRules(submit="direct"))
    with pytest.raises(MemoryForbidden):
        await lab.service.propose(EDITOR, GROUP, "fact", "Run tests.", bot_id=BOT)
    native = MemorySpaceService(lab.store, lab.memory, lab.clock, trusted_bot_id=BOT)
    with pytest.raises(MemoryForbidden):
        await native.propose(EDITOR, GROUP, "fact", "Run tests.")
    with pytest.raises(MemoryNotFound):
        await native.propose(EDITOR, GROUP, "fact", "Run tests.", bot_id=BOT)
    lab.memory.bots.add((EDITOR.user_id, BOT))
    row = await native.propose(EDITOR, GROUP, "fact", "Run tests.", bot_id=BOT)
    assert row.approval == "self_confirm"
    assert row.state == "pending"
    assert row.result_memory_id is None
    with pytest.raises(MemoryForbidden):
        await native.decide(EDITOR, row.id, "approve")
    approved = await lab.service.decide(EDITOR, row.id, "approve")
    assert approved.result_memory_id is not None
    await lab.service.put_rules(OWNER, GROUP, replace(rules, reader_policy="members_bots"))
    assert await lab.memory.get(EDITOR, approved.result_memory_id, bot_id=BOT) is not None
    next_row = await native.propose(EDITOR, GROUP, "fact", "Run the other tests.", bot_id=BOT)
    lab.memory.bots.remove((EDITOR.user_id, BOT))
    with pytest.raises(MemoryConflict):
        await lab.service.decide(EDITOR, next_row.id, "approve")


async def test_forbidden_sensitivities_private_sources_and_input_limits(lab: Lab) -> None:
    await lab.service.put_rules(OWNER, GROUP, SpaceRules(forbidden_sensitivity=("personal",)))
    memories: tuple[tuple[UUID, TenantContext, str, Sensitivity], ...] = (
        (SOURCE, OUTSIDER, "Outside the group.", "normal"),
        (UUID(int=23), EDITOR, "An ordinary note.", "sensitive"),
        (UUID(int=24), EDITOR, "Another ordinary note.", "personal"),
        (UUID(int=25), EDITOR, "Found in a medical record.", "normal"),
    )
    for memory_id, ctx, content, sensitivity in memories:
        item = await lab.memory.remember(
            ctx,
            MemoryDraft(
                memory_id, user_root(ctx.user_id), "fact", content, sensitivity=sensitivity
            ),
            lab.clock.now(),
        )
        error = MemoryNotFound if ctx == OUTSIDER else MemoryForbidden
        with pytest.raises(error):
            await lab.service.share(EDITOR, item.id, GROUP)
    with pytest.raises(MemoryForbidden):
        await lab.service.propose(EDITOR, GROUP, "fact", "确\u200b诊记录")
    with pytest.raises(InvalidMemory):
        await lab.service.propose(EDITOR, GROUP, "knowledge", "Learning note.")
    for text in ("  ", "a\x00b", "x" * 501):
        with pytest.raises(InvalidMemory):
            await lab.service.propose(EDITOR, GROUP, "fact", text)
    assert not await lab.service.proposals(OWNER, GROUP)

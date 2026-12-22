from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import pytest

from mantle.context.workspaces import WorkspaceSettings
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_fakes import InMemoryBotStore, InMemoryTemplateStore, sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.channels_fakes import InMemoryChannelStore
from mantle.substrate.channels_protocol import ChannelTarget, NewChannel, proof
from mantle.substrate.conversations_fakes import InMemoryConversationStore
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.inbox_fakes import InMemoryInboxStore
from mantle.substrate.inbox_protocol import Preferences, QuietHours
from mantle.substrate.protocol import Owner
from mantle.substrate.routing_fakes import InMemoryRoutingStore
from mantle.substrate.scopes_fakes import InMemoryScopeStore
from mantle.substrate.scopes_protocol import Scope, ScopeChanges
from mantle.substrate.workspaces_fakes import FakeWorkspaceStore
from mantle.substrate.workspaces_protocol import (
    InvalidSetting,
    LimitExceeded,
    NotFound,
    VersionConflict,
    WorkspaceBot,
)
from mantle.workspaces.manager import WorkspaceManager
from mantle.workspaces.service import WorkspaceBootstrap

AT = datetime(2026, 12, 20, tzinfo=UTC)
GROUP = UUID(int=9)
USER = TenantContext(UUID(int=3), (GROUP,))
OTHER = TenantContext(UUID(int=4))


class World:
    def __init__(self):
        self.clock = FakeClock(AT)
        self.events = InMemoryEventLog(self.clock)
        self.shared = Scope(
            f"group:{GROUP}", Owner("group", GROUP), "group", None, "Team", "active", {}, AT, AT
        )
        self.scopes = InMemoryScopeStore(self.events, seed=[self.shared])
        self.routes = InMemoryRoutingStore()
        self.channels = InMemoryChannelStore()
        self.settings = WorkspaceSettings(self.scopes, self.routes, self.channels, ("chat", "fast"))
        self.bots = InMemoryBotStore(self.events)
        self.store = FakeWorkspaceStore(events=self.events)
        self.chats = InMemoryConversationStore(
            self.events,
            lambda ctx, bot: (ctx.user_id, bot) in self.store.bots,
            lambda ctx, scope: scope.startswith(f"user:{ctx.user_id}/"),
        )
        count = iter(range(100, 10000))

        def ids():
            return UUID(int=next(count))

        self.boot = WorkspaceBootstrap(
            self.scopes,
            self.bots,
            InMemoryTemplateStore([]),
            self.chats,
            ids,
            self.clock.now,
            self.store,
        )
        self.service = WorkspaceManager(
            self.store,
            self.scopes,
            self.boot,
            self.clock,
            ids,
            self.events.unit_of_work,
            self.settings.validate,
        )

    async def legacy(self, n, role, *domains):
        bot = await self.bots.create(
            USER,
            BotDraft(
                UUID(int=n),
                f"person-{n}",
                "Test",
                "#123456",
                sample_template(role),
                projects=tuple(f"user:{USER.user_id}/domain:{d}/project:one" for d in domains),
            ),
            AT,
        )
        self.store.bots.add((USER.user_id, bot.id))
        return bot.id

    async def create(self, key, title="Team"):
        return await self.service.create(
            USER, key=key, title=title, icon="folder", idx=None, hidden=False, settings={}
        )


async def test_backfill_only_once_and_respect_legacy_projects_and_single_primary():
    w = World()
    research = await w.legacy(1, "lab")
    tutor = await w.legacy(2, "tutor")
    other = await w.legacy(3, "general")
    mixed = await w.legacy(4, "writing", "daily", "learning")
    first = await w.boot.ensure(USER, create=False)
    assert [set(row.bot_ids) for row in first] == [{research}, {tutor, mixed}, {other, mixed}]
    assert sum(b.primary for r in first for b in r.workspace.bots if b.bot_id == mixed) == 1
    assert await w.store.keys_for_bot(USER, mixed) == ("learning", "daily")
    original = first[1].workspace
    saved = await w.service.members(USER, original.id, original.version, (WorkspaceBot(other),))
    again = await w.boot.ensure(USER, create=False)
    assert again[1].bot_ids == (other,)
    assert again[1].group_id == saved.group_id
    assert await w.store.keys_for_bot(USER, tutor) == ()
    assert await w.store.keys_for_bot(USER, mixed) == ("daily",)
    assert all(not r.bot_ids for r in await w.boot.ensure(OTHER, create=False))


async def test_configuration_preserves_other_overrides_and_reset_is_explicit():
    w = World()
    created = await w.create("c-test")
    original = created.workspace
    saved = await w.service.patch(
        USER,
        original.id,
        1,
        settings={
            "automation.paused": True,
            "memory.write_scope": original.scope_id,
            "budget.daily_cents": 10,
        },
    )
    assert saved.workspace.hidden is False
    edited = await w.service.patch(
        USER,
        original.id,
        2,
        title=" Personal ",
        hidden=True,
        idx=0,
        settings={"budget.daily_cents": None, "routing.profile": "fast"},
    )
    assert edited.workspace.title == "Personal" and edited.workspace.hidden
    assert edited.workspace.settings == {
        "automation.paused": True,
        "memory.write_scope": original.scope_id,
        "routing.profile": "fast",
    }
    with pytest.raises(VersionConflict):
        await w.service.patch(USER, original.id, 2, settings={"automation.paused": False})
    with pytest.raises(NotFound):
        await w.service.patch(OTHER, original.id, 3, title="leak")
    with pytest.raises(InvalidSetting):
        await w.service.patch(USER, original.id, 3, icon="unknown")
    with pytest.raises(InvalidSetting):
        await w.service.patch(USER, original.id, 3, title="a\nb")
    await w.service.delete(USER, original.id, 3)
    assert await w.scopes.get(USER, original.scope_id) and await w.scopes.get(USER, created.hub_id)
    restored = await w.create("c-test")
    assert restored.workspace.id != original.id and not restored.workspace.settings
    await w.service.delete(USER, restored.workspace.id, 1)
    await w.scopes.update(USER, created.hub_id, ScopeChanges(status="archived"), AT)
    with pytest.raises(InvalidSetting):
        await w.create("c-test")


async def test_custom_limit_and_builtins():
    w = World()
    for key in ("research", "c-empty-", "not-a-workspace"):
        with pytest.raises(InvalidSetting):
            await w.create(key)
    for n in range(8):
        await w.create("c-test-" + str(n))
    with pytest.raises(VersionConflict):
        await w.create("c-test-0")
    with pytest.raises(LimitExceeded):
        await w.create("c-over")
    assert not await w.scopes.get(USER, f"user:{USER.user_id}/domain:c-over")
    builtin = (await w.boot.ensure(USER, create=False))[0]
    with pytest.raises(InvalidSetting):
        await w.service.delete(USER, builtin.workspace.id, 1)


@pytest.mark.parametrize(
    "patch",
    [
        {"unknown": None},
        {"connectors.enabled": []},
        {"automation.paused": 1},
        {"budget.daily_cents": True},
        {"routing.profile": "not_configured"},
        {"notify.channels": ["invalid"]},
        {"notify.quiet_hours": {"start": "09:00", "end": "09:00", "tz": "UTC"}},
        {"notify.quiet_hours": {"start": "09:00", "end": "10:00", "tz": "Missing/Zone"}},
        {"memory.read_scopes": ["a", "a"]},
        {"ui.pins": ["bot:x"]},
        {"ui.pins": [f"bot:{GROUP}", f"bot:{GROUP}"]},
        {"ui.panels": [{"id": "a1b2", "kind": "script", "title": "x"}]},
        {"ui.panels": [{"id": "a1b2", "kind": "note", "title": "x"}] * 2},
        {"ui.panels": [{"id": "a1b2", "kind": "note", "title": "x", "body": "x" * 8001}]},
        {"memory.write_scope": f"group:{GROUP}"},
    ],
)
async def test_reject_unknown_invalid_and_unwritable_settings(patch):
    with pytest.raises(InvalidSetting):
        await World().settings.validate(USER, patch)


async def test_scope_and_profile_visibility_and_verified_channels_only():
    w = World()
    read = {"memory.read_scopes": [w.shared.id]}
    assert await w.settings.validate(USER, read) == read
    with pytest.raises(NotFound):
        await w.settings.validate(OTHER, read)
    writer = TenantContext(USER.user_id, (GROUP,), (GROUP,))
    write = {"memory.write_scope": w.shared.id}
    assert await w.settings.validate(writer, write) == write
    await w.routes.put(USER, "draft", [], None, AT)
    profile = {"routing.profile": "draft"}
    assert await w.settings.validate(USER, profile) == profile
    with pytest.raises(InvalidSetting):
        await w.settings.validate(OTHER, profile)
    key = UUID(int=901)
    await w.channels.create(
        USER,
        key,
        NewChannel(
            kind="email", name="Inbox", destination=ChannelTarget(address="demo@example.test")
        ),
        AT,
    )
    patch = {"notify.channels": [str(key)]}
    with pytest.raises(InvalidSetting):
        await w.settings.validate(USER, patch)
    with pytest.raises(NotFound):
        await w.settings.validate(OTHER, patch)
    await w.channels.verify(USER, key, proof(w.channels._secret, USER.user_id, key, 1), AT)
    assert await w.settings.validate(USER, patch) == patch
    with pytest.raises(InvalidSetting):
        await w.settings.validate(USER, {"notify.channels": [str(key), key.hex]})


async def test_resolver_layers_resets_and_lost_references_never_expand_scope():
    w = World()
    inbox = InMemoryInboxStore(w.events)
    row = (await w.boot.ensure(USER, create=False))[0].workspace
    read = await w.settings.effective(USER, inbox, row)
    assert len(read) == 8 and all(r.source == "instance" for r in read.values())
    assert read["routing.profile"].value == "chat"
    assert read["memory.read_scopes"].value == [f"user:{USER.user_id}"]
    assert not read["automation.paused"].value and read["budget.daily_cents"].value is None

    await inbox.save(USER, Preferences(version=0, quiet_hours=QuietHours(enabled=True)))
    await w.routes.put(USER, "chat", [], None, AT)
    personal = await w.settings.effective(USER, inbox)
    assert personal["notify.quiet_hours"].source == "user"
    assert personal["notify.quiet_hours"].value["start"] == "22:00"
    assert personal["routing.profile"].source == "user"

    writer = TenantContext(USER.user_id, (GROUP,), (GROUP,))
    await w.routes.put(USER, "academic", [], None, AT)
    card = UUID(int=809)
    await w.channels.create(
        USER,
        card,
        NewChannel(
            kind="email", name="Mail", destination=ChannelTarget(address="user@example.test")
        ),
        AT,
    )
    await w.channels.verify(USER, card, proof(w.channels._secret, USER.user_id, card, 1), AT)
    patch = {
        "notify.quiet_hours": {"start": "01:00", "end": "08:00", "tz": "UTC"},
        "notify.channels": [str(card)],
        "automation.paused": True,
        "routing.profile": "academic",
        "budget.daily_cents": 0,
        "memory.read_scopes": [w.shared.id, row.scope_id],
        "memory.write_scope": w.shared.id,
    }
    row = (await w.service.patch(writer, row.id, 1, settings=patch)).workspace
    resolved = await w.settings.effective(writer, inbox, row)
    assert all(resolved[k].source == "workspace" and resolved[k].available for k in patch)
    assert resolved["memory.read_scopes"].value == [
        f"user:{USER.user_id}",
        w.shared.id,
        row.scope_id,
    ]
    assert resolved["notify.quiet_hours"].value == patch["notify.quiet_hours"]
    assert resolved["budget.daily_cents"].value == 0
    assert resolved["notify.channels"].value == [str(card)]
    with pytest.raises(NotFound):
        await w.settings.effective(OTHER, inbox, row)

    await w.routes.delete(USER, "academic")
    await w.channels.remove(USER, card, 2)
    limited = await w.settings.effective(TenantContext(USER.user_id), inbox, row)
    for key in ("notify.channels", "memory.read_scopes", "memory.write_scope", "routing.profile"):
        assert not limited[key].available and limited[key].source == "workspace"
    assert limited["notify.channels"].value == []
    assert limited["memory.read_scopes"].value == [f"user:{USER.user_id}", row.scope_id]
    assert limited["memory.write_scope"].value is None
    reset = (
        await w.service.patch(USER, row.id, row.version, settings={k: None for k in patch})
    ).workspace
    assert await w.settings.effective(USER, inbox, reset) == personal
    with pytest.raises(NotFound):
        await w.settings.effective(USER, inbox, replace(reset, scope_id=f"user:{OTHER.user_id}"))

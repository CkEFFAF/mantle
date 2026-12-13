"""Exercise working copies and bot handoff without the HTTP or database layers."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from mantle.attention.continuity import Continuity
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_fakes import InMemoryBotStore, InMemoryTemplateStore, sample_template
from mantle.substrate.bots_protocol import TemplateNotFound
from mantle.substrate.continuity_fakes import InMemoryContinuityStore
from mantle.substrate.continuity_protocol import Draft, Missing, Packet, Reference, Stale
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.layouts_protocol import LayoutUnavailable
from mantle.substrate.tasks_fakes import InMemoryTaskStore
from mantle.substrate.tasks_protocol import TaskNotFound

ME, OTHER = TenantContext(UUID(int=600)), TenantContext(UUID(int=601))
KEY = UUID(int=602)
TREE = {"type": "group", "active": "tasks", "tabs": ["tasks", "devices"]}


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "prompt", "body": {"text": " "}},
        {"kind": "record_schema", "body": {"fields": ["a", "a"]}},
        {"kind": "workflow", "body": {"steps": []}},
        {"kind": "layout", "body": {"tree": {"type": "external"}}},
        {
            "kind": "bot",
            "body": {"role": "general", "version": 1, "instructions": "Hi", "permission_mode": {}},
        },
    ],
)
def test_drafts_cannot_inject_execution_options(body: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Draft.model_validate({"name": "Report", **body})


async def test_native_copies_and_private_task_context() -> None:
    ids = iter(UUID(int=k) for k in range(700, 720))
    clock = FakeClock()
    store = InMemoryContinuityStore()
    events = InMemoryEventLog(clock)
    bots = InMemoryBotStore(events)
    service = Continuity(store, clock, ids.__next__)
    await store.save(
        ME,
        KEY,
        Draft(
            kind="bot",
            name="Notes",
            body={"role": "general", "version": 1, "instructions": "Summarize."},
        ),
        None,
    )
    with pytest.raises(Stale):
        await service.instantiate(
            ME,
            KEY,
            2,
            None,
            bots=bots,
            roles=InMemoryTemplateStore(),
            layouts=store.layouts,
            work=None,
        )
    with pytest.raises(Missing):
        await service.instantiate(
            OTHER,
            KEY,
            1,
            None,
            bots=bots,
            roles=InMemoryTemplateStore(),
            layouts=store.layouts,
            work=None,
        )
    with pytest.raises(TemplateNotFound):
        await service.instantiate(
            ME,
            KEY,
            1,
            None,
            bots=bots,
            roles=InMemoryTemplateStore([sample_template(version=2)]),
            layouts=store.layouts,
            work=None,
        )
    assert not await store.instances(ME, None, 25)
    copy = await service.instantiate(
        ME,
        KEY,
        1,
        "Notebook",
        bots=bots,
        roles=InMemoryTemplateStore([sample_template(), sample_template(version=2)]),
        layouts=store.layouts,
        work=None,
    )
    bot = await bots.get(ME, copy.id)
    assert (
        bot
        and bot.name == "Notebook"
        and bot.role == "general@1"
        and bot.instructions == "Summarize."
    )
    assert not await bots.get(OTHER, copy.id)
    tasks = InMemoryTaskStore(
        events, lambda tenant, key: (1, "active") if tenant == ME and key == copy.id else None
    )
    packet = Packet(
        refs=[Reference(kind="selection", text="A passage")],
        to_bot=copy.id,
        summary="Read\nAppendix",
        next_step="Check totals",
    )
    task = await tasks.get(ME, await service.handoff(ME, packet, tasks, None))
    assert (
        task
        and task.title == "Read"
        and "A passage" in task.description
        and "Check totals" in task.description
    )
    assert task.conversation_id is None and not store.packets
    assert task.untrusted_handoff and task.created_by["id"] == str(ME.user_id)
    plain = Packet(refs=[], to_bot=copy.id, summary="Read")
    plain_task = await tasks.get(ME, await service.handoff(ME, plain, tasks, None))
    assert plain_task and not plain_task.untrusted_handoff
    with pytest.raises(TaskNotFound):
        await service.handoff(OTHER, packet, tasks, None)
    with pytest.raises(Missing):
        await service.handoff(ME, Packet(refs=[], to_device=KEY, summary="Notes"), None, None)
    store.layouts.devices.add((ME.user_id, KEY))
    handoff = await service.handoff(ME, Packet(refs=[], to_device=KEY, summary="Notes"), None, None)
    assert (await store.handoff(ME, handoff)).packet.summary == "Notes"
    store.layouts.devices.clear()
    with pytest.raises(Missing):
        await store.handoff(ME, handoff)


async def test_layout_copy_checks_targets_before_creating_history() -> None:
    clock = FakeClock()
    store = InMemoryContinuityStore()
    bots = InMemoryBotStore(InMemoryEventLog(clock))
    service = Continuity(store, clock, lambda: UUID(int=603))
    await store.save(
        ME,
        KEY,
        Draft.model_validate(
            {"kind": "layout", "name": "Desk", "body": {"tree": TREE, "scope_id": "scope:expired"}}
        ),
        None,
    )
    with pytest.raises(LayoutUnavailable):
        await service.instantiate(
            ME,
            KEY,
            1,
            None,
            bots=bots,
            roles=InMemoryTemplateStore(),
            layouts=store.layouts,
            work=None,
        )
    assert not await store.instances(ME, None, 25)
    await store.save(
        ME, KEY, Draft.model_validate({"kind": "layout", "name": "Desk", "body": {"tree": TREE}}), 1
    )
    instance = await service.instantiate(
        ME, KEY, 2, None, bots=bots, roles=InMemoryTemplateStore(), layouts=store.layouts, work=None
    )
    assert (await store.layouts.get(ME, instance.id)).tree == TREE

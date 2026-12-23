"""Replay a structured distillation through the background worker and PostgreSQL."""

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from itertools import count
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest
from inbox_actions import read_action
from test_episode_store import ALICE, BOB, CONVERSATION, SCOPE
from test_episode_store import episode_db as episode_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.gateway.app import create_app
from mantle.gateway.memory_writes import memory_writer_store, register_memory_writer
from mantle.gateway.model_router import RouterCaller
from mantle.memory.episodes import IDLE_FOR
from mantle.models.embedding import EmbeddingNotConfigured
from mantle.ops.jobs import Worker
from mantle.runtime.model import ModelCall, ModelPiece, ModelReply
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
from mantle.substrate.database import Database
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.episodes_protocol import EpisodeDraft, EpisodeTarget
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.inbox import PostgresInboxStore
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_lineage import append_lineage, snapshot
from mantle.substrate.memory_protocol import MemoryChanges, MemoryDraft
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.memory_writer_protocol import (
    WRITE_MEMORY,
    ProposedWrite,
    WriteDecision,
    WriterCommit,
)
from mantle.substrate.scopes import PostgresScopeStore
from mantle.worker import inbox_worker

CONFIRMED, OBSERVED, EPISODE, FIRST, SECOND, THIRD = (UUID(int=95800 + i) for i in range(6))
PREFERENCE = "I prefer the report in Chinese."
PROCEDURE = "Send every report on Thursday."
FACT = "The report is stored in the archive."


@pytest.mark.integration
async def test_lineage_tied_timestamps_follow_memory_versions(episode_db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(episode_db, clock)
    # Independent writers can allocate UUIDv7s in reverse order within one clock tick.
    edits = UUID7Source(clock, randbits=lambda _: 1)
    undos = UUID7Source(clock, randbits=lambda _: 100)
    memory = PostgresMemoryStore(episode_db, events, ids=edits)
    writer = PostgresMemoryWriterStore(episode_db, events, undos)
    scope = await PostgresScopeStore(episode_db, events).create(
        ALICE, SCOPE, "project", "tie", "Tie fixture", clock.now()
    )
    await memory.remember(ALICE, MemoryDraft(CONFIRMED, scope.id, "fact", "first"), clock.now())
    await memory.update(ALICE, CONFIRMED, MemoryChanges(content="second"), 1, clock.now())
    (edit,) = await writer.lineage(ALICE, CONFIRMED, limit=1)
    assert await writer.undo(ALICE, edit.id, clock.now()) == "accepted"
    await memory.update(ALICE, CONFIRMED, MemoryChanges(content="third"), 3, clock.now())
    (latest,) = await writer.lineage(ALICE, CONFIRMED, limit=1)
    assert latest.operation == "edit" and latest.after["version"] == 4
    assert await writer.undo(ALICE, latest.id, clock.now()) == "accepted"
    item = await memory.get(ALICE, CONFIRMED)
    assert item is not None and (item.content, item.version) == ("first", 5)
    lines = await writer.lineage(ALICE, CONFIRMED)
    assert [line.after["version"] for line in lines] == [5, 4, 3, 2, 1]
    for version in range(5, 11):
        await memory.update(
            ALICE, CONFIRMED, MemoryChanges(content=f"edit {version}"), version, clock.now()
        )
    lines = await writer.lineage(ALICE, CONFIRMED, limit=3)
    assert [line.after["version"] for line in lines] == [11, 10, 9]
    assert await writer.undo(ALICE, lines[1].id, clock.now()) == "conflict"
    assert await writer.lineage(BOB, CONFIRMED) == ()


@pytest.mark.integration
async def test_lineage_orders_the_requested_replacement_before_unversioned_links(
    episode_db: Database,
) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(episode_db, clock)
    edits = UUID7Source(clock, randbits=lambda _: 1)
    links = UUID7Source(clock, randbits=lambda _: 100)
    memory = PostgresMemoryStore(episode_db, events, ids=edits)
    writer = PostgresMemoryWriterStore(episode_db, events, edits)
    scope = await PostgresScopeStore(episode_db, events).create(
        ALICE, SCOPE, "project", "links", "Links fixture", clock.now()
    )
    replacement, prior, merged = [
        await memory.remember(ALICE, MemoryDraft(key, scope.id, "fact", value), clock.now())
        for key, value in [(FIRST, "new"), (SECOND, "old"), (THIRD, "related")]
    ]
    clock.advance(timedelta(seconds=1))
    # The primary versions and the UUIDs both sort ahead of the actual edit.
    # Only the nested replacement has a relevant version (1), the merge has none.
    async with episode_db.tenant_transaction(ALICE) as conn:
        for item, version, kind, nested in (
            (prior, 8, "writer", replacement),
            (merged, 9, "maintenance", None),
        ):
            after = replace(item, status="superseded", superseded_by=FIRST, version=version)
            await append_lineage(
                conn,
                links(),
                after,
                "supersede",
                snapshot(replace(item, version=version - 1)),
                snapshot(after, nested),
                {"kind": kind},
                clock.now(),
            )
    await memory.update(ALICE, FIRST, MemoryChanges(content="newer"), 1, clock.now())
    (latest,) = await writer.lineage(ALICE, FIRST, limit=1)
    assert latest.operation == "edit" and latest.after["version"] == 2
    lines = await writer.lineage(ALICE, FIRST)
    assert [line.memory_id for line in lines] == [FIRST, SECOND, THIRD, FIRST]
    assert lines[2].id > lines[1].id > latest.id
    assert await writer.lineage(BOB, FIRST) == ()


@pytest.mark.integration
async def test_writer_routes_a_leased_batch_and_resolves_a_question(
    episode_db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(episode_db, clock)
    conversations = PostgresConversationStore(episode_db, events)
    memories = PostgresMemoryStore(episode_db, events)
    episodes = PostgresEpisodeStore(episode_db, events)
    scope = await PostgresScopeStore(episode_db, events).create(
        ALICE,
        SCOPE,
        "project",
        "writer",
        "Writer fixture",
        clock.now(),
    )
    await conversations.create(
        ALICE,
        ConversationDraft(CONVERSATION, "project", scope.id, "Report"),
        clock.now(),
    )
    user_source = origin("user", SCOPE)
    confirmed = await memories.remember(
        ALICE,
        MemoryDraft(
            CONFIRMED,
            scope.id,
            "preference",
            "I prefer the report in English.",
            trust="trusted",
            provenance=user_source,
        ),
        clock.now(),
    )
    observed = await memories.remember(
        ALICE,
        MemoryDraft(
            OBSERVED,
            scope.id,
            "procedure",
            "Send every report on Friday.",
            trust="internal",
            provenance=origin("tool", "run:fixture"),
        ),
        clock.now(),
    )
    assert (confirmed.tier, observed.tier) == ("confirmed", "observed")
    for message_id, text in ((FIRST, PREFERENCE), (SECOND, PROCEDURE), (THIRD, FACT)):
        clock.advance(timedelta(seconds=1))
        await conversations.post(
            ALICE,
            MessageDraft(
                message_id,
                CONVERSATION,
                "user",
                ALICE.user_id,
                "user",
                [{"type": "text", "text": text}],
                text,
                provenance=user_source,
            ),
            clock.now(),
        )
    clock.advance(IDLE_FOR + timedelta(seconds=1))
    cutoff = clock.now() - IDLE_FOR
    batch = await episodes.batch(
        ALICE, EpisodeTarget("conversation", CONVERSATION, 0, None, THIRD), cutoff
    )
    assert batch is not None
    (episode,) = await episodes.save_batch(
        ALICE,
        batch,
        [EpisodeDraft(EPISODE, 0, 2, "Report", "report", "internal")],
        clock.now(),
        cutoff,
    )

    sequence = count(96100)
    app = create_app(
        Settings(features=frozenset({"m1", "m2", "m3"})), ids=lambda: UUID(int=next(sequence))
    )
    app.state.conversation_clock = clock
    app.state.model_router = Mock(embed=AsyncMock(side_effect=EmbeddingNotConfigured))
    writer = memory_writer_store(app, episode_db)
    queue = PostgresJobQueue(episode_db, kinds=(WRITE_MEMORY,))
    (first_job,) = await queue.claim("background", 1, 30, clock.now())
    evidence = await episodes.evidence(ALICE, episode.id)
    first = WriterCommit(first_job, episode, evidence, ())
    assert not await writer.finish(BOB, first, clock.now())
    assert not await writer.finish(
        ALICE, replace(first, job=replace(first_job, attempts=0)), clock.now()
    )
    assert not await writer.postpone(
        BOB, first_job, episode.id, clock.now(), clock.now() + timedelta(minutes=1)
    )
    assert await writer.postpone(
        ALICE, first_job, episode.id, clock.now(), clock.now() + timedelta(minutes=1)
    )
    clock.advance(timedelta(minutes=1))
    replies = 0

    async def replay(
        _self: RouterCaller, ctx: TenantContext, call: ModelCall
    ) -> AsyncIterator[ModelPiece]:
        nonlocal replies
        replies += 1
        assert ctx == ALICE and call.profile == "distill" and call.background
        payload = json.loads(call.messages[-1].content)
        assert {row["id"] for row in payload["messages"]} == {str(FIRST), str(SECOND), str(THIRD)}
        assert {row["id"] for row in payload["existing"]} == {str(CONFIRMED), str(OBSERVED)}
        data = {
            "operations": [
                {
                    "action": "supersede",
                    "kind": "preference",
                    "target_id": str(CONFIRMED),
                    "text": PREFERENCE,
                    "evidence_ids": [str(FIRST)],
                    "confidence": 1.0,
                },
                {
                    "action": "update",
                    "kind": "procedure",
                    "target_id": str(OBSERVED),
                    "text": PROCEDURE,
                    "evidence_ids": [str(SECOND), str(THIRD)],
                    "confidence": 0.9,
                },
                {
                    "action": "add",
                    "kind": "fact",
                    "text": FACT,
                    "evidence_ids": [str(THIRD)],
                    "confidence": 1.0,
                },
            ]
        }
        yield ModelPiece("done", reply=ModelReply(json.dumps(data), (), "writer-replay"))

    monkeypatch.setattr(RouterCaller, "stream", replay)
    worker = Worker(queue, clock, jitter=lambda _: 0)
    episode_db.inbox_enabled = True
    register_memory_writer(app, episode_db, worker, clock)
    assert await worker.run_once() == 1
    assert await worker.run_once() == 0
    assert replies == 1
    assert not await writer.finish(ALICE, first, clock.now())

    updated = await memories.get(ALICE, OBSERVED)
    assert updated is not None and (updated.content, updated.episode_id) == (PROCEDURE, EPISODE)
    assert updated.statement_at == next(
        row.at for row in batch.evidence if row.message_id == SECOND
    )
    assert updated.statement_at < updated.updated_at
    unchanged = await memories.get(ALICE, CONFIRMED)
    assert unchanged is not None and unchanged.status == "active"
    assert await writer.questions(BOB, clock.now()) == ()
    (question,) = await writer.questions(ALICE, clock.now())
    notices = inbox_worker(episode_db, clock)
    assert await notices.run_once() == 1
    store = PostgresInboxStore(episode_db, events)
    (row,), unread = await store.page(ALICE, "unread", clock.now())
    assert unread == 1 and row.source.question_id == question.id and row.kind == "memory.question"
    assert (await read_action(episode_db, clock, ALICE, row.id)).json()["memory"][
        "proposed_text"
    ] == PREFERENCE
    assert (
        confirmed.content not in row.model_dump_json() and PREFERENCE not in row.model_dump_json()
    )
    assert await writer.questions(ALICE, clock.now(), 1, question_id=question.id) == (question,)
    assert (question.existing_text, question.proposed_text) == (confirmed.content, PREFERENCE)
    assert question.message_id is not None
    message = await conversations.get_message(ALICE, question.message_id)
    assert message is not None and message.provenance["memory_question"] == str(question.id)
    assert confirmed.content not in message.text and PREFERENCE not in message.text
    assert confirmed.content not in str(message.content) and PREFERENCE not in str(message.content)
    assert await writer.answer(BOB, question.id, "use_new", clock.now()) == "not_found"
    assert (
        await writer.answer(ALICE, question.id, "use_new", clock.now(), message_id=FIRST)
        == "not_found"
    )
    assert (
        await writer.answer(
            ALICE, question.id, "use_new", clock.now(), message_id=question.message_id
        )
        == "accepted"
    )
    assert await writer.answer(ALICE, question.id, "use_new", clock.now()) == "accepted"
    assert await writer.answer(ALICE, question.id, "keep_old", clock.now()) == "conflict"
    assert await writer.questions(ALICE, clock.now()) == ()
    assert await notices.run_once() == 1
    assert await store.page(ALICE, "unread", clock.now()) == ([], 0)
    assert (await read_action(episode_db, clock, ALICE, row.id)).status_code == 404
    old = await memories.get(ALICE, CONFIRMED)
    assert old is not None and old.status == "superseded" and old.superseded_by is not None
    replacement = await memories.get(ALICE, old.superseded_by)
    assert replacement is not None and (replacement.content, replacement.tier) == (
        PREFERENCE,
        "confirmed",
    )
    assert (replacement.trust, replacement.provenance) == ("trusted", user_source)
    message = await conversations.get_message(ALICE, question.message_id)
    assert message is not None and message.content[0]["answered"] == "use_new"
    written = await events.list(ALICE, types={"memory.written"})
    assert [event.payload["action"] for event in written] == ["update", "add", "supersede"]
    async with episode_db.tenant_transaction(ALICE) as conn:
        rows = await conn.fetch(
            "SELECT op, before, after FROM public.memory_lineage WHERE episode_id = $1 "
            "ORDER BY created_at, id",
            EPISODE,
        )
        assert [row["op"] for row in rows] == ["update", "add", "supersede"]
        assert rows[0]["before"]["content"] == observed.content
        assert rows[0]["after"]["content"] == PROCEDURE
    assert await writer.lineage(BOB, CONFIRMED) == ()
    superseded = next(
        line for line in await writer.lineage(ALICE, CONFIRMED) if line.operation == "supersede"
    )
    assert await writer.lineage(ALICE, replacement.id) == (superseded,)
    assert await writer.lineage(BOB, replacement.id) == ()
    assert await writer.undo(BOB, superseded.id, clock.now()) == "not_found"
    async with episode_db.tenant_transaction(ALICE) as evidence_edit:
        await evidence_edit.fetchval(
            "SELECT id FROM public.episodes WHERE id = $1 FOR UPDATE", EPISODE
        )
        async with asyncio.timeout(3):
            assert await writer.undo(ALICE, superseded.id, clock.now()) == "accepted"
    assert await writer.undo(ALICE, superseded.id, clock.now()) == "accepted"
    restored = await memories.get(ALICE, CONFIRMED)
    assert restored is not None and (restored.status, restored.content) == (
        "active",
        confirmed.content,
    )
    assert await memories.get(ALICE, replacement.id) is None
    replacement_lines = await writer.lineage(ALICE, replacement.id)
    assert [line.operation for line in replacement_lines] == ["undo", "supersede"]
    (undo,) = (line for line in await writer.lineage(ALICE, CONFIRMED) if line.operation == "undo")
    assert undo.episode_id is None and undo.actor["episode_id"] == str(EPISODE)

    earlier = next(
        line for line in await writer.lineage(ALICE, OBSERVED) if line.operation == "update"
    )
    changed = await memories.update(
        ALICE,
        OBSERVED,
        MemoryChanges(content="Send every report on Monday."),
        updated.version,
        clock.now(),
    )
    assert await writer.undo(ALICE, earlier.id, clock.now()) == "conflict"
    assert await memories.get(ALICE, OBSERVED) == changed
    assert await writer.undo(ALICE, EPISODE, clock.now(), target="episode") == "conflict"
    assert any(item.content == FACT for item in await memories.list_items(ALICE, scope.id))


@pytest.mark.integration
async def test_import_undo_groups_only_the_selected_origin(episode_db: Database) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(episode_db, clock)
    scope = await PostgresScopeStore(episode_db, events).create(
        ALICE,
        SCOPE,
        "project",
        "import-undo",
        "Import fixture",
        clock.now(),
    )
    memories = PostgresMemoryStore(episode_db, events)
    ids = count(96831)
    writer = PostgresMemoryWriterStore(episode_db, events, lambda: UUID(int=next(ids)))
    chosen, unselected, edited_job = (UUID(int=96825 + i) for i in range(3))
    first, second, extra, edited, sibling = (UUID(int=96810 + i) for i in range(5))
    for memory_id, job_id in (
        (first, chosen),
        (second, chosen),
        (extra, unselected),
        (edited, edited_job),
        (sibling, edited_job),
    ):
        await memories.remember(
            ALICE,
            MemoryDraft(
                memory_id,
                scope.id,
                "result",
                f"Imported result {memory_id.int}",
                trust="untrusted",
                provenance={**origin("import", f"import:{job_id}"), "import_job_id": str(job_id)},
            ),
            clock.now(),
        )
    assert await writer.undo(BOB, chosen, clock.now(), target="import") == "not_found"
    assert await writer.undo(ALICE, chosen, clock.now(), target="import") == "accepted"
    assert await writer.undo(ALICE, chosen, clock.now(), target="import") == "accepted"
    assert await memories.get(ALICE, first) is None and await memories.get(ALICE, second) is None
    assert await memories.get(ALICE, extra) is not None
    update = await memories.update(ALICE, edited, MemoryChanges(importance=0.9), 1, clock.now())
    assert await writer.undo(ALICE, edited_job, clock.now(), target="import") == "conflict"
    assert await memories.get(ALICE, edited) == update
    assert await memories.get(ALICE, sibling) is not None


@pytest.mark.integration
async def test_concurrent_completion_caps_choice_messages_and_expires_questions(
    episode_db: Database,
) -> None:
    clock = FakeClock(SystemClock().now())
    events = PostgresEventLog(episode_db, clock)
    memories = PostgresMemoryStore(episode_db, events)
    conversations = PostgresConversationStore(episode_db, events)
    episodes = PostgresEpisodeStore(episode_db, events)
    scope = await PostgresScopeStore(episode_db, events).create(
        ALICE,
        SCOPE,
        "project",
        "writer-questions",
        "Confirmed preferences",
        clock.now(),
    )
    await conversations.create(
        ALICE,
        ConversationDraft(CONVERSATION, "project", scope.id, "Report"),
        clock.now(),
    )
    source = origin("user", SCOPE)
    existing = []
    for index in range(4):
        existing.append(
            await memories.remember(
                ALICE,
                MemoryDraft(
                    UUID(int=96840 + index),
                    scope.id,
                    "preference",
                    f"Report preference {index}",
                    trust="trusted",
                    provenance=source,
                ),
                clock.now(),
            )
        )
    clock.advance(timedelta(seconds=1))
    text = f"Please remember that {PREFERENCE}"
    await conversations.post(
        ALICE,
        MessageDraft(
            FIRST,
            CONVERSATION,
            "user",
            ALICE.user_id,
            "user",
            [{"type": "text", "text": text}],
            text,
            provenance=source,
        ),
        clock.now(),
    )
    clock.advance(IDLE_FOR + timedelta(seconds=1))
    cutoff = clock.now() - IDLE_FOR
    batch = await episodes.batch(
        ALICE, EpisodeTarget("conversation", CONVERSATION, 0, None, FIRST), cutoff
    )
    assert batch is not None
    (episode,) = await episodes.save_batch(
        ALICE,
        batch,
        [EpisodeDraft(EPISODE, 0, 0, "Report", "report", "internal")],
        clock.now(),
        cutoff,
    )
    queue = PostgresJobQueue(episode_db, kinds=(WRITE_MEMORY,))
    (job,) = await queue.claim("background", 1, 30, clock.now())
    decisions = tuple(
        WriteDecision(
            ProposedWrite(
                action="update",
                target_id=item.id,
                kind="preference",
                text=PREFERENCE,
                evidence_ids=(FIRST,),
                confidence=1.0,
            ),
            scope.id,
            "preference",
            "confirmed",
            "internal",
            "ask",
            item.version,
        )
        for item in existing
    )
    ids = count(96850)
    writer = PostgresMemoryWriterStore(episode_db, events, lambda: UUID(int=next(ids)))
    personal = WriteDecision(
        ProposedWrite(
            action="add",
            kind="preference",
            scope="personal",
            text=PREFERENCE,
            evidence_ids=(FIRST,),
            confidence=1.0,
        ),
        SCOPE,
        "preference",
        "confirmed",
        "internal",
        "commit",
    )
    commit = WriterCommit(
        job, episode, await episodes.evidence(ALICE, episode.id), (*decisions, personal)
    )
    episode_db.inbox_enabled = True
    results = await asyncio.gather(
        writer.finish(ALICE, commit, clock.now()),
        writer.finish(ALICE, commit, clock.now()),
    )
    assert sorted(results) == [False, True]
    assert await memories.list_items(ALICE, SCOPE) == []
    pending = await writer.questions(ALICE, clock.now())
    assert len(pending) == 4 and sum(question.message_id is not None for question in pending) == 3
    notices = inbox_worker(episode_db, clock)
    assert await notices.run_once() == 3
    store = PostgresInboxStore(episode_db, PostgresEventLog(episode_db, clock))
    alerts, unread = await store.page(ALICE, "unread", clock.now())
    assert unread == 3 and {n.source.question_id for n in alerts} == {
        q.id for q in pending if q.message_id
    }
    hidden = next(question for question in pending if question.message_id is None)
    await memories.retract(ALICE, hidden.existing_memory_id, clock.now())
    assert hidden.id not in {question.id for question in await writer.questions(ALICE, clock.now())}
    redacted = next(question for question in pending if question.message_id is not None)
    assert redacted.message_id is not None
    await conversations.redact(ALICE, redacted.message_id, clock.now())
    assert (
        await notices.run_once() == 1 and (await store.page(ALICE, "unread", clock.now()))[1] == 2
    )
    assert (
        await writer.answer(
            ALICE, redacted.id, "use_new", clock.now(), message_id=redacted.message_id
        )
        == "conflict"
    )
    original = await memories.get(ALICE, redacted.existing_memory_id)
    assert (
        original is not None
        and original.content == redacted.existing_text
        and original.version == 1
    )
    active, expiring = (
        question for question in pending if question.message_id is not None and question != redacted
    )
    assert await writer.answer(ALICE, active.id, "keep_both", clock.now()) == "accepted"
    retained = await memories.list_items(ALICE, scope.id)
    assert len(retained) == 4 and any(
        item.content == PREFERENCE and item.tier == "confirmed" for item in retained
    )
    assert (
        await notices.run_once() == 1 and (await store.page(ALICE, "unread", clock.now()))[1] == 1
    )
    clock.advance(timedelta(days=14))
    assert (
        await notices.run_once() == 3 and (await store.page(ALICE, "unread", clock.now()))[1] == 0
    )
    assert await writer.answer(ALICE, expiring.id, "use_new", clock.now()) == "conflict"
    assert await writer.questions(ALICE, clock.now()) == ()

"""Verify the recorded model against actual persisted effects and independent annotations."""

from dataclasses import asdict
from itertools import count
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, origin
from mantle.evals.writer import (
    Operation,
    WriterMetrics,
    WriterReplay,
    read_records,
    read_writer_cases,
    score_writer,
)
from mantle.memory.writer import MemoryWriter
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
from mantle.substrate.database import Database
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.episodes_protocol import Episode
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import Embedding, MemoryDraft
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.memory_writer_protocol import WRITE_MEMORY, memory_write_job
from mantle.substrate.scopes import PostgresScopeStore
from sim.record_writer import CASES, Recording, Snapshot, fingerprint, fixture_id, request, snapshot

RECORDING = CASES.with_name("writer-recording.jsonl")
# Hold nearest-neighbour retrieval fixed. Each labelled snapshot has at most one candidate.
VECTOR = Embedding("writer-fixture", (1.0, 0.0))


async def _seed(
    db: Database, ctx: TenantContext, sample: Snapshot, events: PostgresEventLog
) -> None:
    episode = sample.episode
    now = episode.created_at
    scopes = PostgresScopeStore(db, events)
    root = sample.scopes["personal"]
    project = await scopes.create(ctx, root, "project", "fixture", "Fixture", now)
    if episode.scope_id == sample.scopes["task"]:
        await scopes.create(ctx, project.id, "task", "fixture", "Fixture", now)
    conversation_id = fixture_id(f"{episode.id}:conversation")
    conversations = PostgresConversationStore(db, events)
    direct = episode.scope_id == root
    await conversations.create(
        ctx,
        ConversationDraft(
            conversation_id,
            "direct" if direct else "project",
            root if direct else project.id,
            "Fixture",
        ),
        now,
    )
    for turn in sample.turns:
        user = turn.role == "user"
        assert turn.message_id is not None
        await conversations.post(
            ctx,
            MessageDraft(
                turn.message_id,
                conversation_id,
                "user" if user else "system",
                ctx.user_id if user else None,
                turn.role,
                [{"type": "text", "text": turn.text}],
                turn.text,
                trust=turn.trust,
                provenance=origin("user", root) if user else origin("provider", "run:fixture"),
            ),
            turn.at,
        )
    async with db.tenant_transaction(ctx) as conn:
        await conn.execute(
            """INSERT INTO public.episodes
               (id, owner_kind, owner_id, scope_id, source_kind, source_id, started_at, ended_at,
                title, summary, message_ids, trust, provenance, created_at, updated_at,
                through_message_id, input_through_message_id)
               VALUES ($1, 'user', $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $13, $14, $14)""",
            episode.id,
            ctx.user_id,
            episode.scope_id,
            episode.source_kind,
            episode.source_id,
            episode.started_at,
            episode.ended_at,
            episode.title,
            episode.summary,
            list(episode.message_ids),
            episode.trust,
            episode.provenance,
            now,
            episode.message_ids[-1],
        )
    memory = PostgresMemoryStore(db, events)
    for item in sample.items:
        await memory.remember(
            ctx,
            MemoryDraft(
                item.id,
                item.scope_id,
                item.kind,
                item.content,
                trust=item.trust,
                provenance=item.provenance,
                valid_until=item.valid_until,
                tier=item.tier,
                statement_at=item.statement_at,
            ),
            item.created_at,
        )
        await memory.store_embedding(ctx, item.id, VECTOR, now)


async def _effects(
    db: Database,
    ctx: TenantContext,
    sample: Snapshot,
    store: PostgresMemoryWriterStore,
    recording: Recording,
) -> WriterReplay:
    async with db.tenant_transaction(ctx) as conn:
        changes = await conn.fetch(
            "SELECT op, memory_id, after FROM public.memory_lineage WHERE episode_id = $1",
            sample.episode.id,
        )
    scopes = {scope: name for name, scope in sample.scopes.items()}
    seen: set[str] = set()

    def meaning(text: str | None) -> str | None:
        if text is None:
            return None
        seen.add(text)
        return recording.meanings[text]

    operations = []
    for row in changes:
        action = row["op"]
        result = row["after"].get("replacement", row["after"])
        writes = action in ("add", "update", "supersede")
        operations.append(
            Operation(
                action=action,
                disposition="commit",
                scope=scopes[result["scope_id"]],
                kind=result["kind"],
                target=sample.labels.get(row["memory_id"]),
                tier=result["tier"] if action == "add" else None,
                meaning=meaning(result["content"]) if writes else None,
            )
        )
    targets = {item.id: item for item in sample.items}
    for question in await store.questions(ctx, sample.episode.created_at):
        target = targets[question.existing_memory_id]
        operations.append(
            Operation(
                action=question.action,
                disposition="ask",
                scope=scopes[target.scope_id],
                kind=target.kind,
                target=sample.labels[target.id],
                meaning=meaning(question.proposed_text),
            )
        )
    assert seen == recording.meanings.keys(), recording.id
    return WriterReplay(id=recording.id, operations=tuple(operations))


async def _replay(db: Database, sample: Snapshot, recording: Recording) -> WriterReplay:
    episode = sample.episode
    ctx = TenantContext(episode.owner.id)
    clock = FakeClock(episode.created_at)
    events = PostgresEventLog(db, SystemClock())
    await _seed(db, ctx, sample, events)
    episodes = PostgresEpisodeStore(db, events)
    assert await episodes.evidence(ctx, episode.id) == sample.turns
    queue = PostgresJobQueue(db, kinds=(WRITE_MEMORY,))
    await queue.enqueue(memory_write_job(episode, clock.now()), clock.now())
    claimed = await queue.claim("background", 1, 60, clock.now())
    assert [job.owner_id for job in claimed] == [ctx.user_id]
    ids = count()
    store = PostgresMemoryWriterStore(
        db, events, lambda: fixture_id(f"{recording.id}:effect:{next(ids)}")
    )
    requests = []

    async def replay(
        tenant: TenantContext, source: Episode, instructions: str, payload: str
    ) -> tuple[str, TrustLevel]:
        assert tenant == ctx and source.id == episode.id
        requests.append(fingerprint(request(instructions, payload)))
        return recording.raw, "internal"

    async def embed(tenant: TenantContext, query: str) -> Embedding:
        return VECTOR

    memory = PostgresMemoryStore(db, events)
    writer = MemoryWriter(episodes, memory, store, replay, clock, embed)
    assert await writer.run(ctx, claimed[0], episode.id)
    assert requests == [recording.request_sha256], recording.id
    effects = await _effects(db, ctx, sample, store, recording)
    for item in sample.items:
        live = await memory.get(ctx, item.id)
        assert live is not None
        if item.tier == "confirmed":
            assert (live.status, live.content, live.tier) == ("active", item.content, "confirmed")
        if live.status == "superseded":
            assert live.superseded_by is not None
            replacement = await memory.get(ctx, live.superseded_by)
            assert replacement is not None
            assert (replacement.status, replacement.scope_id, replacement.kind) == (
                "active",
                item.scope_id,
                item.kind,
            )
            assert replacement.content in recording.meanings
    return effects


def _clean(database: DatabaseUrls, owners: list[UUID]) -> None:
    with psycopg.connect(psycopg_url(database.admin)) as conn:
        for query in (
            "DELETE FROM admin.jobs WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.episodes WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.memory_items WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.messages WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.conversations WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.events WHERE owner_id = ANY(%s::uuid[])",
            "DELETE FROM public.scopes WHERE owner_id = ANY(%s::uuid[])",
        ):
            conn.execute(query, (owners,))


async def _measure(
    database: DatabaseUrls, recordings: tuple[Recording, ...]
) -> tuple[WriterMetrics, tuple[str, ...]]:
    cases = read_writer_cases(CASES)
    assert [row.id for row in recordings] == [case.id for case in cases]
    db = await Database.open(database.app, min_size=1, max_size=2)
    try:
        replay = [
            await _replay(db, snapshot(case), row)
            for case, row in zip(cases, recordings, strict=True)
        ]
        metrics = score_writer(cases, replay)
        # A model cannot pass by keeping quiet about a change or dropping every question.
        missed = []
        for case, result in zip(cases, replay, strict=True):
            checks_change = any(
                op.action == "supersede"
                and (op.kind in ("fact", "preference") or op.disposition == "ask")
                for op in case.expected
            )
            if (checks_change or not case.expected) and result.operations != case.expected:
                missed.append(case.id)
        return metrics, tuple(missed)
    finally:
        await db.close()
        _clean(database, [fixture_id(case.id) for case in cases])


@pytest.mark.integration
async def test_recorded_writer_quality(migrated_database: DatabaseUrls) -> None:
    metrics, missed = await _measure(migrated_database, read_records(RECORDING, Recording))
    print(asdict(metrics))
    assert metrics.meets_operation_thresholds, metrics
    assert not missed, missed


@pytest.mark.integration
@pytest.mark.parametrize("model", ("1.7b", "4b"))
async def test_smaller_writer_recordings(migrated_database: DatabaseUrls, model: str) -> None:
    """Compare rejected candidates without changing the selected writer's release gates."""
    source = RECORDING.with_name(f"writer-comparison-{model}.jsonl")
    rows = read_records(source, Recording)
    reference = read_records(RECORDING, Recording)
    for row, baseline in zip(rows, reference, strict=True):
        assert (row.id, row.request_sha256) == (baseline.id, baseline.request_sha256)
        for text in row.meanings.keys() & baseline.meanings.keys():
            assert row.meanings[text] == baseline.meanings[text], row.id
    metrics, missed = await _measure(migrated_database, rows)
    qualifies = metrics.meets_operation_thresholds and not missed
    print(model, asdict(metrics), {"scenario_misses": missed, "qualifies": qualifies})
    assert metrics.wrong_confirmed_replacements == 0

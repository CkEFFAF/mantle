"""What a group chat teaches: who said it, whose memory it becomes, and how it is undone (0016)."""

import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from test_episode_store import ALICE, BOB, SCOPE
from test_episode_store import episode_db as episode_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.core.trust import TrustLevel, origin
from mantle.memory.episodes import IDLE_FOR
from mantle.memory.nightly import decide
from mantle.memory.writer import MemoryWriter
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
from mantle.substrate.database import Database
from mantle.substrate.episodes import PostgresEpisodeStore
from mantle.substrate.episodes_protocol import Episode, EpisodeDraft, EpisodeTarget
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.jobs import PostgresJobQueue
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_protocol import Embedding, MemoryDraft
from mantle.substrate.memory_writer import PostgresMemoryWriterStore
from mantle.substrate.memory_writer_protocol import (
    WRITE_MEMORY,
    ProposedWrite,
    WriteDecision,
    WriterCommit,
)
from mantle.substrate.nightly import PostgresNightStore
from mantle.substrate.nightly_protocol import Night
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import HANDOFF_SOURCE, TaskDraft

CHAT, PARTNER, RUNNER = (UUID(int=97_000 + i) for i in range(3))
USER_TASK, WAKE_TASK, HANDOFF_TASK, ALL_TASK = (UUID(int=97_010 + i) for i in range(4))
SAID, WOKE, ANSWER, EVERYONE = (UUID(int=97_020 + i) for i in range(4))
EPISODE = UUID(int=97_030)
HABIT = "以后先跑小样本。"
REPORT = "【实验结果自动回报】edge/v3：运行完成。"


class Group:
    def __init__(self, db: Database) -> None:
        self.db, self.clock = db, FakeClock(SystemClock().now())
        self.ids = UUID7Source(self.clock)
        events = PostgresEventLog(db, self.clock)
        self.conversations = PostgresConversationStore(db, events)
        self.tasks = PostgresTaskStore(db, events)
        self.bots = PostgresBotStore(db, events)
        self.memory = PostgresMemoryStore(db, events)
        self.episodes = PostgresEpisodeStore(db, events)
        self.writer = PostgresMemoryWriterStore(db, events, self.ids)
        self.nights = PostgresNightStore(db, events, self.ids)
        self.scopes = PostgresScopeStore(db, events)

    async def open(self) -> None:
        self.scope = (
            await self.scopes.create(ALICE, SCOPE, "project", "lab", "Lab", self.clock.now())
        ).id
        for key, slug, name in ((PARTNER, "partner", "研究伙伴"), (RUNNER, "runner", "实验员")):
            await self.bots.create(
                ALICE,
                BotDraft(key, slug, name, "#345678", sample_template(), projects=(self.scope,)),
                self.clock.now(),
            )
        await self.conversations.create(
            ALICE,
            ConversationDraft(CHAT, "project", self.scope, "Lab", (PARTNER, RUNNER)),
            self.clock.now(),
        )

    async def task(self, key: UUID, bot: UUID, created_by: JsonObject, text: str = "work") -> None:
        await self.tasks.create(
            ALICE,
            TaskDraft(
                key, bot, "Work", created_by, text, scope_id=self.scope, conversation_id=CHAT
            ),
            self.clock.now(),
        )

    async def say(self, key: UUID, task: UUID | None, text: str, bot: UUID | None = None) -> None:
        self.clock.advance(timedelta(seconds=1))
        await self.conversations.post(
            ALICE,
            MessageDraft(
                key,
                CHAT,
                "bot" if bot else "user",
                bot or ALICE.user_id,
                "assistant" if bot else "user",
                [{"type": "text", "text": text}],
                text,
                task_id=task,
                provenance=origin("bot", f"bot:{bot}") if bot else {},
            ),
            self.clock.now(),
        )

    async def close(self, last: UUID) -> Episode:
        self.clock.advance(IDLE_FOR + timedelta(seconds=1))
        cutoff = self.clock.now() - IDLE_FOR
        batch = await self.episodes.batch(
            ALICE, EpisodeTarget("conversation", CHAT, 0, None, last), cutoff
        )
        assert batch is not None
        cut = EpisodeDraft(EPISODE, 0, len(batch.evidence) - 1, "Lab", "lab", "internal")
        (episode,) = await self.episodes.save_batch(ALICE, batch, [cut], self.clock.now(), cutoff)
        return episode


def _by(user: TenantContext, message: UUID, **extra: str) -> JsonObject:
    return {"kind": "user", "id": str(user.user_id), "message_id": str(message), **extra}


@pytest.fixture
async def group(episode_db: Database, migrated_database: DatabaseUrls) -> AsyncIterator[Group]:
    found = Group(episode_db)
    await found.open()
    try:
        yield found
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM public.memory_nights WHERE owner_id = %s",
                "DELETE FROM public.action_log WHERE owner_id = %s",
            ):
                conn.execute(statement, (ALICE.user_id,))


@pytest.mark.integration
async def test_a_group_chat_teaches_the_bot_and_the_project(group: Group) -> None:
    await group.task(USER_TASK, RUNNER, _by(ALICE, SAID))
    await group.say(SAID, USER_TASK, "请记住，" + HABIT)
    await group.task(WAKE_TASK, RUNNER, _by(ALICE, WOKE, source="research.run.report"))
    await group.say(WOKE, WAKE_TASK, REPORT)
    await group.task(
        HANDOFF_TASK,
        RUNNER,
        {"kind": "bot", "id": str(PARTNER), "source": HANDOFF_SOURCE, "trust": "internal"},
        "复现 v3，三个 seed",
    )
    await group.say(ANSWER, HANDOFF_TASK, "v3 复现结果是 26.4", RUNNER)
    # One message that started a task for each bot belongs to neither.
    await group.task(ALL_TASK, PARTNER, _by(ALICE, EVERYONE))
    await group.task(UUID(int=97_019), RUNNER, _by(ALICE, EVERYONE))
    await group.say(EVERYONE, ALL_TASK, "大家都写结论")

    episode = await group.close(EVERYONE)
    said, woke, answer, everyone = await group.episodes.evidence(ALICE, EPISODE)
    private = f"{SCOPE}/agent:runner"
    assert (said.role, said.speaker, said.bot_scope) == ("user", "实验员", private)
    assert (woke.role, woke.bot_scope) == ("system", None)
    assert (answer.speaker, answer.requested_by, answer.request, answer.trust) == (
        "实验员",
        "研究伙伴",
        "复现 v3，三个 seed",
        "internal",
    )
    assert (everyone.role, everyone.speaker, everyone.bot_scope) == ("user", None, None)

    # A note of unknown origin must not lower the trust of what the chat teaches.
    for key, text, source in (
        (UUID(int=97_040), "lab 用固定种子", origin("bot", f"bot:{RUNNER}")),
        (UUID(int=97_041), "lab 网页上说用随机种子", {}),
    ):
        await group.memory.remember(
            ALICE, MemoryDraft(key, private, "procedure", text, provenance=source), _at(group)
        )
    seen: list[dict[str, object]] = []

    async def distill(
        ctx: TenantContext, _: Episode, instructions: str, payload: str
    ) -> tuple[str, TrustLevel]:
        assert ctx == ALICE and '"scope":"bot"' in instructions
        data = json.loads(payload)
        seen.append(data)
        number = {row["id"]: row["message"] for row in data["messages"]}
        add = {"action": "add", "confidence": 0.9}
        edits = [
            {
                **add,
                "kind": "procedure",
                "scope": "bot",
                "messages": [number[str(SAID)]],
                "text": HABIT,
                "importance": 3,
            },
            {
                **add,
                "kind": "result",
                "messages": [number[str(ANSWER)]],
                "text": "实验员复现 v3 得 26.4",
            },
        ]
        return json.dumps({"edits": edits}), "internal"

    async def embed(_: TenantContext, __: str) -> Embedding | None:
        return None

    queue = PostgresJobQueue(group.db, kinds=(WRITE_MEMORY,))
    (job,) = await queue.claim("background", 1, 30, _at(group))
    # The same messages in another episode, such as the agent session they came from.
    twin = replace(episode, id=UUID(int=97_031))
    assert await group.writer.read_elsewhere(ALICE, twin) == frozenset()
    writer = MemoryWriter(group.episodes, group.memory, group.writer, distill, group.clock, embed)
    assert await writer.run(ALICE, job, episode.id)
    (prompt,) = seen
    assert REPORT not in json.dumps(prompt["messages"], ensure_ascii=False)
    assert [row["of"] for row in prompt["existing"]] == ["实验员"]  # type: ignore[attr-defined]
    own = [m for m in await group.memory.list_items(ALICE, private) if m.episode_id == EPISODE]
    assert [(m.content, m.kind, m.tier) for m in own] == [(HABIT, "procedure", "confirmed")]
    (shared,) = await group.memory.list_items(ALICE, group.scope)
    assert (shared.content, shared.tier) == ("实验员复现 v3 得 26.4", "observed")

    lines = await group.writer.written_in(ALICE, CHAT)
    assert {(line.memory_id, line.bot_id) for line in lines} == {
        (own[0].id, RUNNER),
        (shared.id, None),
    }
    assert {line.source for line in lines} == {str(EPISODE)}
    assert await group.writer.written_in(BOB, CHAT) == ()
    assert {(line.kind, line.tier, line.importance, line.status) for line in lines} == {
        ("procedure", "confirmed", 0.9, "active"),
        ("result", "observed", 0.5, "active"),
    }
    assert await group.writer.read_elsewhere(ALICE, twin) == set(episode.message_ids)
    assert await group.writer.read_elsewhere(ALICE, episode) == frozenset()
    assert await group.writer.read_elsewhere(BOB, twin) == frozenset()
    line = next(line for line in lines if line.memory_id == shared.id)
    assert await group.writer.undo(ALICE, line.id, _at(group)) == "accepted"
    after = {line.memory_id: line.undone for line in await group.writer.written_in(ALICE, CHAT)}
    assert after == {own[0].id: False, shared.id: True}


@pytest.mark.integration
async def test_a_bots_own_note_appears_in_the_chat_it_worked_in(group: Group) -> None:
    await group.task(USER_TASK, RUNNER, _by(ALICE, SAID))
    now = _at(group)
    run = await group.tasks.start_next(ALICE, RUNNER, UUID(int=97_050), now, user_limit=3)
    assert run is not None
    for key, ref in ((UUID(int=97_051), run.id), (UUID(int=97_052), UUID(int=97_053))):
        await group.memory.remember(
            ALICE,
            MemoryDraft(
                key,
                f"{SCOPE}/agent:runner",
                "procedure",
                "先看日志",
                provenance=origin("bot", f"run:{ref}", bot_id=RUNNER),
                authority_bot_id=RUNNER,
            ),
            now,
        )
    (line,) = await group.writer.written_in(ALICE, CHAT)
    assert (line.memory_id, line.by_bot_id, line.source) == (
        UUID(int=97_051),
        RUNNER,
        f"run:{run.id}",
    )


@pytest.mark.integration
@pytest.mark.parametrize("genuine", (False, True))
async def test_the_night_corrects_memories_confirmed_by_a_machine_message(
    group: Group, genuine: bool
) -> None:
    source = {} if genuine else {"source": "research.reminder"}
    await group.task(WAKE_TASK, RUNNER, _by(ALICE, WOKE, **source))
    await group.say(WOKE, WAKE_TASK, REPORT)
    await group.task(USER_TASK, RUNNER, _by(ALICE, ANSWER))
    await group.say(ANSWER, USER_TASK, "请记住，" + HABIT)
    episode = await group.close(ANSWER)
    evidence = await group.episodes.evidence(ALICE, EPISODE)
    # What releases before 0016 stored.
    proposal = ProposedWrite(
        action="add", kind="fact", text=REPORT, evidence_ids=(WOKE,), confidence=0.9
    )
    wrong = WriteDecision(proposal, group.scope, "fact", "confirmed", "internal", "commit")
    queue = PostgresJobQueue(group.db, kinds=(WRITE_MEMORY,))
    (job,) = await queue.claim("background", 1, 30, _at(group))
    commit = WriterCommit(job, episode, evidence, (wrong,))
    assert await group.writer.finish(ALICE, commit, _at(group))

    async def night() -> tuple[str, int]:
        day = _at(group).date()
        while not await group.nights.step(
            ALICE, Night(ALICE.user_id, day), _at(group), decide, None
        ):
            pass
        group.clock.advance(timedelta(days=1))
        (item,) = await group.memory.list_items(ALICE, group.scope)
        return item.tier, item.version

    if genuine:
        assert await night() == ("confirmed", 1)
        return
    assert await night() == ("observed", 2)
    (item,) = await group.memory.list_items(ALICE, group.scope)
    correction = (await group.writer.lineage(ALICE, item.id))[0]
    assert correction.operation == "demote"
    # The user has the last word: once undone it is not corrected again.
    assert await group.writer.undo(ALICE, correction.id, _at(group)) == "accepted"
    assert await night() == ("confirmed", 3)


def _at(group: Group) -> datetime:
    return group.clock.now()


@pytest.mark.integration
async def test_other_people_in_the_chat_are_named_and_teach_no_bot(group: Group) -> None:
    """Copies of what another account and its bot said (m20 §4.1) are never the user's words."""
    await group.task(USER_TASK, RUNNER, _by(ALICE, SAID))
    said: tuple[tuple[UUID, Literal["user", "bot"], UUID, str], ...] = (
        (SAID, "user", BOB.user_id, "bob"),
        (ANSWER, "bot", UUID(int=97_040), "助手"),
    )
    for key, kind, author, name in said:
        group.clock.advance(timedelta(seconds=1))
        await group.conversations.post(
            ALICE,
            MessageDraft(
                key,
                CHAT,
                kind,
                author,
                "user" if kind == "user" else "assistant",
                [{"type": "text", "text": HABIT}],
                HABIT,
                task_id=USER_TASK if kind == "user" else None,
                trust="untrusted",
                provenance={
                    **origin("peer", f"message:{key}"),
                    "room_message": str(key),
                    "author_name": name,
                    "author_of": "bob",
                },
            ),
            group.clock.now(),
        )
    await group.close(ANSWER)
    rows = await group.episodes.evidence(ALICE, EPISODE)
    assert [row.labels() for row in rows] == [{"speaker": "bob"}, {"speaker": "bob's bot"}]
    assert {(row.trust, row.bot_scope) for row in rows} == {("untrusted", None)}

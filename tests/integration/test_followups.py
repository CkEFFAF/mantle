"""The history of a followed-up task on PostgreSQL: its own topic only, its own tenant only."""

from datetime import timedelta
from uuid import UUID

import pytest
from test_episode_store import BOB
from test_episode_store import episode_db as episode_db
from test_group_memory import ALICE, CHAT, PARTNER, RUNNER, Group, _by
from test_group_memory import group as group

from mantle.runtime.followups import latest_of_topic, lineage, lineage_messages, topic_at
from mantle.substrate.context_source import PostgresContextSource
from mantle.substrate.tasks_protocol import CONTINUES

pytestmark = pytest.mark.integration
FIRST, OTHER, SHARED, FOLLOW = (UUID(int=97_110 + i) for i in range(4))
ASKED, ANSWERED, ASIDE, TOGETHER, AGAIN = (UUID(int=97_120 + i) for i in range(5))


async def test_history_follows_the_topic(group: Group) -> None:
    await group.task(FIRST, RUNNER, _by(ALICE, ASKED))
    await group.say(ASKED, FIRST, "跑 v3")
    started = group.clock.now()
    await group.say(ANSWERED, FIRST, "mR@50 = 26.4", RUNNER)
    await group.task(OTHER, PARTNER, _by(ALICE, ASIDE))
    await group.say(ASIDE, OTHER, "写摘要")
    # Sent to both bots, filed under the partner's task.
    await group.task(SHARED, RUNNER, _by(ALICE, TOGETHER, **{CONTINUES: str(FIRST)}))
    await group.say(TOGETHER, OTHER, "都看一下")
    await group.task(FOLLOW, RUNNER, _by(ALICE, AGAIN, **{CONTINUES: str(SHARED)}))
    await group.say(AGAIN, FOLLOW, "再跑一次")

    task = await group.tasks.get(ALICE, FOLLOW)
    assert task is not None
    line = await lineage(group.tasks, ALICE, task)
    assert [t.id for t in line] == [SHARED, FIRST]
    said = await lineage_messages(group.conversations, ALICE, line, limit=20, before=AGAIN)
    assert [m.id for m in said] == [ASKED, ANSWERED, TOGETHER]
    last = await lineage_messages(group.conversations, ALICE, line, limit=1)
    assert [m.id for m in last] == [ANSWERED]

    first = line[-1]
    assert (await latest_of_topic(group.tasks, ALICE, first)).id == FOLLOW
    found = await topic_at(group.tasks, ALICE, RUNNER, CHAT, started)
    assert found is not None and found.id == FOLLOW

    # Another tenant sees none of it, whatever ids it names.
    assert await lineage(group.tasks, BOB, task) == ()
    assert await lineage_messages(group.conversations, BOB, line, limit=20) == []
    assert not await group.conversations.messages(
        BOB, CHAT, task_id=FOLLOW, also_tasks=(FIRST, SHARED)
    )
    assert await topic_at(group.tasks, BOB, RUNNER, CHAT, started) is None


async def test_earlier_episodes_cover_the_whole_topic(group: Group) -> None:
    await group.task(FIRST, RUNNER, _by(ALICE, ASKED))
    await group.say(ASKED, FIRST, "跑 v3")
    await group.say(ANSWERED, FIRST, "mR@50 = 26.4", RUNNER)
    await group.task(FOLLOW, RUNNER, _by(ALICE, AGAIN, **{CONTINUES: str(FIRST)}))
    await group.say(AGAIN, FOLLOW, "再跑一次")
    await group.task(OTHER, PARTNER, _by(ALICE, ASIDE))
    episode = await group.close(AGAIN)
    source = PostgresContextSource(group.db)
    later = group.clock.now() + timedelta(seconds=1)
    # It spans both tasks, so neither alone may read it as its own past.
    assert not await source.earlier(ALICE, CHAT, later, task_id=FOLLOW)
    assert not await source.earlier(ALICE, CHAT, later, task_id=FOLLOW, also_tasks=(OTHER,))
    pieces = await source.earlier(ALICE, CHAT, later, task_id=FOLLOW, also_tasks=(FIRST,))
    assert [piece.id for piece in pieces] == [episode.id]
    assert not await source.earlier(BOB, CHAT, later, task_id=FOLLOW, also_tasks=(FIRST,))

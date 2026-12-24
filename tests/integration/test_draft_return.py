"""Sending a document draft back reaches the bot in the chat and task it came from (m32 §4.21)."""

import asyncio
from itertools import count
from types import SimpleNamespace

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import Response
from research_fixtures import NOW, uid
from test_research_candidates_store import BOT, NESTED
from test_research_candidates_store import candidate_db as candidate_db
from test_task_store import ALICE, BOB
from test_task_store import task_db as task_db

from mantle.auth.principal import _issue_principal
from mantle.core.errors import MantleError
from mantle.core.fakes import FakeClock
from mantle.core.principal import Principal, PrincipalKind
from mantle.gateway.routes.conversations import Found
from mantle.gateway.routes.research_candidates import SendBack, return_candidate
from mantle.research.candidates import Review, Summary
from mantle.substrate.conversations_protocol import ConversationDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.research_candidates import PostgresCandidateStore
from mantle.substrate.research_candidates_protocol import Candidate
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskDraft

pytestmark = pytest.mark.integration
CHAT, TASK, RUN, DRAFT = (uid(n) for n in (931, 932, 933, 934))
TEXT = "# 先验\n\n设备上没有 /SSG。"


async def test_a_returned_draft_becomes_the_owners_message_in_the_same_task(
    candidate_db: Database, migrated_database: DatabaseUrls
) -> None:
    db, clock, serial = candidate_db, FakeClock(NOW), count(940)
    log = PostgresEventLog(db, clock)
    stores = Found(db, clock, lambda: uid(next(serial)))
    tasks, drafts = PostgresTaskStore(db, log), PostgresCandidateStore(db, log)
    await stores.store.create(
        ALICE, ConversationDraft(CHAT, "project", NESTED, "科研群聊", (BOT,)), NOW
    )
    task = TaskDraft(TASK, BOT, "先验", {"kind": "user"}, scope_id=NESTED, conversation_id=CHAT)
    await tasks.create(ALICE, task, NOW)
    assert await tasks.start_next(ALICE, BOT, RUN, NOW, user_limit=9)
    assert await tasks.claim_run(ALICE, RUN, NOW, epoch=0)
    proposal = {"kind": "domain", "name": "先验", "summary": "数据集", "text": TEXT}
    draft = Candidate(DRAFT, NESTED, BOT, RUN, "research.doc.draft", proposal, NOW)
    await drafts.propose(ALICE, draft, lease_epoch=0, bot_version=1)
    wake = asyncio.Event()
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(supervision_wake=wake)))

    def owner(user) -> Principal:  # noqa: ANN001
        return _issue_principal(kind=PrincipalKind.SESSION, user_id=user, session_id=uid(930))

    async def give_back(principal: Principal) -> Summary:
        return await return_candidate(
            request,  # type: ignore[arg-type]
            DRAFT,
            SendBack(scope=NESTED, version=1, note=" 路径别写进去 "),
            principal,
            Review(drafts, clock),
            stores,
            Response(),
        )

    with pytest.raises(MantleError) as hidden:
        await give_back(owner(BOB.user_id))
    assert hidden.value.status_code == 404 and not wake.is_set()

    done = await give_back(owner(ALICE.user_id))
    assert done.status == "rejected" and wake.is_set()
    (message,) = await stores.store.messages(ALICE, CHAT)
    assert (message.author_kind, message.task_id, message.trust) == ("user", TASK, "trusted")
    assert (
        message.text.splitlines()[0] == "退回草稿「先验」"
        and message.text.count("路径别写进去") == 1
    )
    # A server model starts without its draft, so it gets the text again.
    assert message.content[1] == {"type": "code", "language": "markdown", "text": TEXT}
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        queued = "SELECT count(*) FROM admin.jobs WHERE payload->>'message_id'=%s"
        assert conn.execute(queued, (str(message.id),)).fetchone() == (1,)
    # A second click, or a decision made elsewhere, sends nothing.
    with pytest.raises(MantleError) as twice:
        await give_back(owner(ALICE.user_id))
    assert twice.value.status_code == 409
    assert len(await stores.store.messages(ALICE, CHAT)) == 1

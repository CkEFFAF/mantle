"""A bot given a part of the work keeps what it read while the others go on talking (0022)."""

import asyncio
import json
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from pydantic import SecretStr
from test_group_store import OWNER
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.device_pki import init_device_ca
from mantle.core.secrets import init_secrets
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.model_router import RouterCaller
from mantle.runtime.model import CallRef, LocalModelUnavailable, ModelCall, ModelPiece, ModelReply
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.bots_fakes import sample_template
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import ConversationDraft, MessageDraft
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import HANDOFF_SOURCE, TaskDraft

LEAD, MEMBER, CHAT, TASK = (UUID(int=79_300 + i) for i in range(4))
WITHHELD = "Earlier tool output was withheld."


@pytest.fixture
def clean(group_db: Database, migrated_database: DatabaseUrls) -> Iterator[Database]:
    yield group_db
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        for table in ("admin.jobs", "public.episodes", "public.summaries", "public.messages"):
            conn.execute(f"DELETE FROM {table} WHERE owner_id=%s", (OWNER,))  # noqa: S608
        conn.execute("DELETE FROM public.runs WHERE task_id=%s", (TASK,))
        conn.execute("DELETE FROM public.tasks WHERE id=%s", (TASK,))
        conn.execute("DELETE FROM public.conversations WHERE id=%s", (CHAT,))
        conn.execute("DELETE FROM public.bots WHERE id = ANY(%s)", ([LEAD, MEMBER],))


@pytest.mark.integration
async def test_others_talking_takes_nothing_back(
    migrated_database: DatabaseUrls,
    clean: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock, secrets = SystemClock(), tmp_path / "secrets"
    init_secrets(secrets)
    init_device_ca(secrets, clock)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=3,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m3", "m5"}),
            public_url="https://busy.example.test",
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    events, ctx, root = PostgresEventLog(clean, clock), TenantContext(OWNER), f"user:{OWNER}"
    bots, chats = PostgresBotStore(clean, events), PostgresConversationStore(clean, events)
    for key, slug in ((LEAD, "busy-lead"), (MEMBER, "busy-member")):
        draft = BotDraft(key, slug, slug, "#345678", sample_template())
        await bots.create(ctx, draft, clock.now())
    chat = ConversationDraft(CHAT, "group", root, "Busy", (LEAD, MEMBER))
    await chats.create(ctx, chat, clock.now())
    count = iter(range(79_320, 79_400))

    async def say(text: str) -> UUID:
        key = UUID(int=next(count))
        await chats.post(
            ctx,
            MessageDraft(
                key, CHAT, "bot", LEAD, "assistant", [{"type": "text", "text": text}], text
            ),
            clock.now(),
        )
        return key

    first = [await say(f"early word {n}") for n in range(6)]
    seen: list[ModelCall] = []

    async def stream(
        _client: RouterCaller, tenant: TenantContext, request: ModelCall
    ) -> AsyncIterator[ModelPiece]:
        if request.profile != "chat" or request.messages[-1].role == "system":
            raise LocalModelUnavailable
        seen.append(request)
        if len(seen) > 3:
            yield ModelPiece("done", reply=ModelReply("Done", (), "test"))
            return
        if len(seen) < 3:  # The others say more than the few messages a prompt shows.
            for n in range(7):
                await say(f"later word {len(seen)}-{n}")
        else:
            async with clean.tenant_transaction(ctx) as conn:
                await conn.execute(
                    "UPDATE public.messages SET status='redacted',text='' WHERE id=$1", first[2]
                )
        ask = CallRef(f"look-{len(seen)}", "memory.recall", json.dumps({"query": "anything"}))
        yield ModelPiece("done", reply=ModelReply("", (ask,), "test"))

    monkeypatch.setattr(RouterCaller, "stream", stream)
    async with app.router.lifespan_context(app):
        made: dict[str, object] = {
            "kind": "bot", "id": str(LEAD), "source": HANDOFF_SOURCE, "trust": "internal",
            "root": str(UUID(int=79_399)),
        }  # fmt: skip
        await PostgresTaskStore(clean, events).create(
            ctx,
            TaskDraft(
                TASK, MEMBER, "Write a part", made, "Write a part",  # type: ignore[arg-type]
                scope_id=root, conversation_id=CHAT,
            ),
            clock.now(),
        )  # fmt: skip
        app.state.supervision_run_wake.set()
        async with asyncio.timeout(25):
            while len(seen) < 4:
                await asyncio.sleep(0.05)
    shown = ["\n".join(m.content for m in call.messages) for call in seen]
    for text in shown[:3]:
        assert all(f"early word {n}" in text for n in range(6)) and WITHHELD not in text
    # What was really taken back is gone, and with it what might repeat it.
    assert "early word 2" not in shown[3] and WITHHELD in shown[3]

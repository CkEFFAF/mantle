"""The owner sees, reads and stops what a bot left running, and a yes turns the SDK on."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import mantle_sdk as mantle
import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from mantle_protocol import ResultPayload
from pydantic import JsonValue, SecretStr
from test_device_overview import DEVICE, OTHER, OWNER, PASSWORD, _seed
from test_device_store import registry_db as registry_db

from mantle.auth.sessions import CSRF_HEADER
from mantle.core.clock import SystemClock
from mantle.core.settings import PasswordKdfSettings, Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway.app import create_app
from mantle.gateway.background_work import RecordWatch, build_records, build_wakes, look_after
from mantle.research.runs import Runs
from mantle.runtime.background import BACKGROUND_SDK
from mantle.substrate.auth import PostgresAuthStore
from mantle.substrate.background import PostgresBackgroundStore, PostgresBackgroundWork
from mantle.substrate.background_protocol import BackgroundCommand, Ending
from mantle.substrate.conversations import PostgresConversationStore
from mantle.substrate.conversations_protocol import (
    ConversationDraft,
    MessageDraft,
    validate_content,
)
from mantle.substrate.database import Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_protocol import ApprovalDraft, Review
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import ExperimentDraft
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import TaskChanges, TaskDraft, TaskFilter, Transition

pytestmark = pytest.mark.integration
CLOCK = SystemClock()


@dataclass
class Links:
    features: frozenset[str] | None = None
    reply: dict[str, JsonValue] | None = None
    held: JsonValue = None
    calls: list[tuple[str, dict[str, JsonValue]]] = field(default_factory=list)

    def online(self, owner: UUID, device: UUID) -> frozenset[str] | None:
        return self.features if owner == OWNER.user_id else None

    async def invoke(
        self, owner: UUID, device: UUID, op: str, args: dict[str, JsonValue], **_: object
    ) -> ResultPayload:
        assert (owner, device) == (OWNER.user_id, DEVICE)
        self.calls.append((op, args))
        if op == "client.sdk":
            self.held = args.get("token", self.held)
            data = {"own": False, "stored": bool(self.held), "problem": None}
            return ResultPayload(ok=True, data=data)
        if self.reply is None:
            raise TimeoutError
        return ResultPayload(ok=True, data=self.reply)


@dataclass
class Site:
    app: FastAPI
    db: Database
    links: Links
    owner: AsyncClient
    guest: AsyncClient
    nobody: AsyncClient
    mine: dict[str, str]
    theirs: dict[str, str]
    bot: UUID
    chat: UUID
    scope: str
    version: int

    @property
    def tasks(self) -> PostgresTaskStore:
        return PostgresTaskStore(self.db, PostgresEventLog(self.db, CLOCK))


def _clean(urls: DatabaseUrls) -> None:
    with psycopg.connect(psycopg_url(urls.admin)) as conn:
        for query in (
            "DELETE FROM admin.jobs WHERE owner_id=ANY(%s)",
            "DELETE FROM public.background_commands WHERE owner_id=ANY(%s)",
            "DELETE FROM public.messages WHERE owner_id=ANY(%s)",
            "DELETE FROM public.runs WHERE owner_id=ANY(%s)",
            "DELETE FROM public.tasks WHERE owner_id=ANY(%s)",
            "DELETE FROM public.conversations WHERE owner_id=ANY(%s)",
            "DELETE FROM public.bots WHERE owner_id=ANY(%s)",
            "DELETE FROM public.scopes WHERE owner_id=ANY(%s)",
        ):
            conn.execute(query, ([OWNER.user_id, OTHER.user_id],))


@pytest.fixture
async def site(
    migrated_database: DatabaseUrls, registry_db: Database, tmp_path: Path
) -> AsyncIterator[Site]:
    origin, secrets = "https://mantle.example.test", tmp_path / "secrets"
    await _seed(registry_db, secrets, CLOCK)
    app = create_app(
        Settings(
            database_url=SecretStr(migrated_database.app),
            database_pool_min_size=1,
            database_pool_max_size=2,
            secrets_dir=secrets,
            features=frozenset({"m1", "m2", "m3", "m4", "m5", "m6"}),
            public_url=origin,
            password_kdf=PasswordKdfSettings(time_cost=1, memory_cost_kib=8),
        )
    )
    app.state.run_bots = False
    transport = ASGITransport(app=app, client=("192.0.2.118", 12345))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(base_url=origin, transport=transport) as owner,
        AsyncClient(base_url=origin, transport=transport) as guest,
        AsyncClient(base_url=origin, transport=transport) as nobody,
        asyncio.timeout(60),
    ):
        while (db := await app.state.databases.get()) is None:
            await asyncio.sleep(0.01)
        auth = PostgresAuthStore(db)

        async def login(client: AsyncClient, ctx: TenantContext) -> dict[str, str]:
            user = await auth.user_by_id(ctx.user_id)
            assert user is not None
            digest = await app.state.password_hasher.hash_new(
                PASSWORD, username=user.username, email=user.email
            )
            await auth.update_user(user.id, {"password_hash": digest})
            reply = await client.post(
                "/v1/auth/login", json={"login": user.username, "password": PASSWORD}
            )
            assert reply.status_code == 200
            return {CSRF_HEADER: reply.json()["csrf_token"], "Origin": origin}

        mine, theirs = await login(owner, OWNER), await login(guest, OTHER)
        made = await owner.post(
            "/v1/bots",
            json={"template": "research", "slug": f"r{uuid4().hex[:8]}", "name": "Runner"},
            headers={**mine, "Idempotency-Key": str(uuid4())},
        )
        assert made.status_code == 201, made.text
        bot, chat = made.json(), uuid4()
        await PostgresConversationStore(db, PostgresEventLog(db, CLOCK)).create(
            OWNER,
            ConversationDraft(chat, "direct", f"user:{OWNER.user_id}", None, (UUID(bot["id"]),)),
            CLOCK.now(),
        )
        links = app.state.device_links = Links()
        found = Site(
            app, db, links, owner, guest, nobody, mine, theirs,
            UUID(bot["id"]), chat, bot["scope_id"], bot["version"],
        )  # fmt: skip
        try:
            yield found
            for task in await found.tasks.list_tasks(OWNER, TaskFilter(active_only=True)):
                await found.tasks.transition(
                    OWNER, task.id, Transition("cancelled"), None, CLOCK.now()
                )
        finally:
            # In a thread: the app may hold a row, and needs this loop to let it go.
            await asyncio.to_thread(_clean, migrated_database)


async def _task(site: Site) -> UUID:
    key = uuid4()
    draft = TaskDraft(key, site.bot, "跑推理", {}, conversation_id=site.chat)
    task = await site.tasks.create(OWNER, draft, CLOCK.now())
    report: dict[str, Any] = {"steps": [{"title": "推理", "state": "doing"}]}
    changes = TaskChanges(progress={"report": report})
    await site.tasks.update(OWNER, key, changes, task.version, CLOCK.now())
    return key


async def test_the_queue_worker_is_no_experiment(site: Site) -> None:
    store, task, key = PostgresBackgroundStore(site.db), await _task(site), uuid4()
    command = "export X=1; exec mantle device sdk queue worker --device d --keep"
    row = BackgroundCommand(
        key, DEVICE, site.bot, task, site.chat, site.scope, "queue worker", command, "/work",
        CLOCK.now(), expected_s=600, epoch=46,
    )  # fmt: skip
    await store.start(OWNER, row)
    assert (await site.owner.get("/v1/background", params={"scope": site.scope})).json() == []
    [one] = (await site.owner.get(f"/v1/background?conversation_id={site.chat}")).json()
    assert (one["status"], one["epoch"], one["due_at"]) == ("running", None, None)


async def test_one_slot_for_two_concurrent_background_starts(site: Site) -> None:
    store = PostgresBackgroundStore(site.db)
    now = CLOCK.now()
    since = now - timedelta(hours=24)

    async def try_start() -> bool:
        async with site.db.unit_of_work(OWNER) as work:
            if await store.wakes(OWNER, site.bot, since, work=work):
                return False
            draft = TaskDraft(uuid4(), site.bot, "超时检查", {"source": "device.background"})
            await site.tasks.create(OWNER, draft, now, work=work)
            return True

    assert sum(await asyncio.gather(try_start(), try_start())) == 1
    assert await store.wakes(OWNER, site.bot, since) == 1
    assert await store.wakes(OTHER, site.bot, since) == 0
    assert await store.wakes(OWNER, site.bot, now) == 0


async def test_the_chat_shows_the_result_without_waking_a_bot_waiting_for_user(site: Site) -> None:
    task = await _task(site)
    store = PostgresBackgroundStore(site.db)
    now = CLOCK.now()
    assert await site.tasks.start_next(OWNER, site.bot, uuid4(), now, user_limit=5)
    await site.tasks.transition(OWNER, task, Transition("waiting", "user", "Which?"), None, now)
    row = BackgroundCommand(
        uuid4(), DEVICE, site.bot, task, site.chat, site.scope, "推理", "infer", "/work", now
    )
    await store.start(OWNER, row)
    await store.finish(OWNER, row.id, Ending("failed", 1), now)
    assert not await store.open(OWNER)
    [result] = (await site.owner.get(f"/v1/background?conversation_id={site.chat}")).json()
    assert result["status"] == "failed" and result["waking"] is False
    assert (await site.tasks.get(OWNER, task)).waiting_on == "user"
    await site.tasks.transition(OWNER, task, Transition("running"), None, now)
    await site.tasks.transition(OWNER, task, Transition("done"), None, now)
    assert [r.id for r in await store.open(OWNER)] == [row.id]


async def test_commands_are_listed_read_and_stopped_by_their_owner_only(site: Site) -> None:
    store, task, key = PostgresBackgroundStore(site.db), await _task(site), uuid4()
    row = BackgroundCommand(
        key, DEVICE, site.bot, task, site.chat, site.scope, "验证集推理", "python infer.py", "/work",
        CLOCK.now(), expected_s=600,
    )  # fmt: skip
    await store.start(OWNER, row)
    of_chat, at = f"/v1/background?conversation_id={site.chat}", f"/v1/background/{key}"
    seen = await site.owner.get(of_chat)
    assert seen.headers["Cache-Control"] == "no-store"
    [one] = seen.json()
    assert one["label"] == "验证集推理" and one["device"] and one["status"] == "running"
    assert one["due_at"] and one["waking"] is False and one["report"]["steps"][0]["title"] == "推理"
    assert (await site.owner.get("/v1/background", params={"scope": site.scope})).json() == [one]

    for wrong in ("/v1/background", of_chat + "&scope=x"):
        assert (await site.owner.get(wrong)).status_code == 422
    assert (await site.guest.get(of_chat)).json() == []
    for path, method in ((of_chat, "GET"), (at + "/log", "GET"), (at + "/stop", "POST")):
        assert (await site.nobody.request(method, path)).status_code == 401
    assert (await site.guest.get(at + "/log")).status_code == 404
    assert (await site.guest.post(at + "/stop", headers=site.theirs)).status_code == 404
    assert (await site.owner.post(at + "/stop")).status_code == 403

    silent = (await site.owner.get(at + "/log")).json()
    assert silent == {"text": "", "live": False, "status": "running"}
    assert (await site.owner.post(at + "/stop", headers=site.mine)).status_code == 503
    assert (await store.get(OWNER, key)).analysing is False  # type: ignore[union-attr]
    site.links.reply = {"state": "running", "log_tail": "step 3"}
    live = (await site.owner.get(at + "/log")).json()
    assert live == {"text": "step 3", "live": True, "status": "running"}
    site.links.reply = {"state": "ended", "exit_code": 137, "stopped": True, "log_tail": "end"}
    stopped = await site.owner.post(at + "/stop?analyse=true", headers=site.mine)
    assert stopped.status_code == 200
    body = stopped.json()
    assert (body["status"], body["stopped_by"], body["waking"]) == ("stopped", "user", True)
    assert body["analysing"] is True and body["trend"] is None
    assert [op for op, _ in site.links.calls] == [
        "background.look", "background.stop", "background.look", "background.stop",
    ]  # fmt: skip
    assert (await site.owner.post(at + "/stop", headers=site.mine)).status_code == 409
    site.links.reply = None
    assert (await site.owner.get(at + "/log")).json()["text"] == "end"

    other = uuid4()
    await store.start(OWNER, BackgroundCommand(
        other, DEVICE, site.bot, task, site.chat, site.scope, "b", "b", "/", CLOCK.now()))  # fmt: skip
    await store.finish(OWNER, other, Ending("done", 0), CLOCK.now())
    await store.tell(OWNER, [key, other], CLOCK.now())
    assert (await site.owner.get(of_chat)).json() == []
    listed = (await site.owner.get("/v1/background", params={"scope": site.scope})).json()
    assert {item["id"] for item in listed} == {str(key), str(other)}


async def _asked(site: Site) -> tuple[UUID, UUID, UUID]:
    """A task that waits for the owner to turn the SDK on, with its card in the chat."""
    now, task, run_id, approval, message = CLOCK.now(), await _task(site), *(uuid4() for _ in "123")
    run = await site.tasks.start_next(OWNER, site.bot, run_id, now, user_limit=5)
    assert run is not None
    access = PostgresDeviceAccessStore(site.db, CLOCK)
    action: dict[str, JsonValue] = {
        "scope": site.scope, "device": str(DEVICE), "operation": "client.sdk",
        "elevate": "client.sdk", "bot_version": site.version,
    }  # fmt: skip
    prompt = "May Runner use the experiment SDK on Lab?"
    await access.request(
        OWNER,
        ApprovalDraft(
            approval, None, site.bot, "tool.execute", site.scope, task, run_id,
            {"lease_epoch": run.lease_epoch}, Review(action, prompt, now + timedelta(hours=1)),
        ),
        now,
    )  # fmt: skip
    await site.tasks.checkpoint(OWNER, run_id, {"approval_id": str(approval)}, None)
    await site.tasks.transition(
        OWNER, task, Transition("waiting", "approval", "Approve"), None, now
    )
    options = [{"id": "once", "label": "Turn on"}, {"id": "deny", "label": "Deny"}]
    content, plain = validate_content(
        [{"type": "choice", "question_id": str(approval), "prompt": prompt, "options": options}]
    )
    await PostgresConversationStore(site.db, PostgresEventLog(site.db, CLOCK)).post(
        OWNER,
        MessageDraft(
            message, site.chat, "bot", site.bot, "assistant", content, plain,
            task_id=task, run_id=run_id, provenance={"approval": str(approval)},
        ),
        now,
    )  # fmt: skip
    await access.attach_message(OWNER, approval, message)
    return task, approval, message


@pytest.mark.parametrize("way", ["card", "list"])
async def test_a_yes_turns_the_sdk_on_and_the_task_goes_on(site: Site, way: str) -> None:
    task, approval, message = await _asked(site)

    async def answer(client: AsyncClient, headers: dict[str, str], choice: str) -> Any:
        if way == "card":
            body = {"option_id": choice}
            return await client.post(f"/v1/messages/{message}/choose", json=body, headers=headers)
        end = "approve" if choice == "once" else "deny"
        return await client.post(f"/v1/approvals/{approval}/{end}", headers=headers)

    async def status() -> str:
        found = await PostgresDeviceAccessStore(site.db, CLOCK).get(OWNER, approval)
        assert found is not None
        return found.status

    # A yes hands out access, so the password is asked again.
    plain = await answer(site.owner, site.mine, "once")
    assert plain.status_code == 401 and plain.json()["error"]["code"] == "step_up_required"
    for client, headers in ((site.owner, site.mine), (site.guest, site.theirs)):
        stepped = await client.post(
            "/v1/auth/step-up", json={"password": PASSWORD}, headers=headers
        )
        headers[CSRF_HEADER] = stepped.headers[CSRF_HEADER]
    assert (await answer(site.guest, site.theirs, "once")).status_code == 404
    # The request stays open while the device is away.
    assert (await answer(site.owner, site.mine, "once")).status_code == 409
    assert await status() == "pending" and not site.links.held
    site.links.features = frozenset({"client.sdk.v1"})
    # Said in words it is not enough.
    said = await site.owner.post(
        "/v1/approvals/reply",
        json={"approval_ids": [str(approval)], "text": "可以"},
        headers=site.mine,
    )
    assert said.status_code == 200 and said.json()["result"] == "clarify"
    assert await status() == "pending" and not site.links.held
    assert (await answer(site.owner, site.mine, "once")).status_code in (200, 202)
    assert await status() == "approved" and str(site.links.held).startswith("mtl_pat_")
    assert (await site.owner.get(f"/v1/devices/{DEVICE}/sdk")).json()["on"] is True
    found = await site.tasks.get(OWNER, task)
    assert found is not None and found.status == "running"


async def test_a_no_changes_nothing_and_the_task_goes_on_without_it(site: Site) -> None:
    task, _, message = await _asked(site)
    site.links.features = frozenset({"client.sdk.v1"})
    refused = await site.owner.post(
        f"/v1/messages/{message}/choose", json={"option_id": "deny"}, headers=site.mine
    )
    assert refused.status_code == 202 and not site.links.held
    found = await site.tasks.get(OWNER, task)
    assert found is not None and found.status == "running"
    [run] = await site.tasks.runs(OWNER, task)
    assert "approval_id" not in run.checkpoint and "did not allow" in str(run.checkpoint)


@dataclass
class Script(Links):
    """The device a training ran on, with what its script wrote."""

    text: bytes = b""

    async def invoke(
        self, owner: UUID, device: UUID, op: str, args: dict[str, JsonValue], **_: object
    ) -> ResultPayload:
        self.calls.append((op, args))
        at = args.get("offset")
        assert op == "background.records" and isinstance(at, int)
        return ResultPayload(
            ok=True,
            data={"text": self.text[at:].decode(), "next": len(self.text), "more": False},
        )


async def test_what_a_script_logs_is_there_when_its_bot_is_woken(
    site: Site, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file, run = tmp_path / "run.jsonl", uuid4()
    project = f"user:{OWNER.user_id}/domain:research/project:sdk"
    for name, value in (("FILE", file), ("ID", run)):
        monkeypatch.setenv("MANTLE_RUN_" + name, str(value))
    monkeypatch.setenv("MANTLE_SCOPE", project)
    with mantle.init(project="sdk", config={"epochs": 2}, goal={"metric": "acc"}) as mine:
        for epoch in range(2):
            mine.log({"acc": 0.5 + epoch / 10, "epoch": epoch}, step=epoch)
        mine.checkpoint("best.pt", step=1, kind="best_val")
        mine.log_table("classes", [{"name": "on", "r": 0.5}])
        mine.alert("注意")

    experiments, store = PostgresExperimentStore(site.db), PostgresBackgroundStore(site.db)
    await experiments.create(OWNER, ExperimentDraft(run, "sdk", "训练"), CLOCK.now())
    log = PostgresEventLog(site.db, CLOCK)
    runs = Runs(PostgresRunInfoStore(site.db, log), PostgresResearchStore(site.db, log), CLOCK.now)
    by: dict[str, JsonValue] = {"kind": "bot", "id": str(site.bot), "via": "background"}
    await runs.register(OWNER, run, variant_id=None, snapshot={"command": "t"}, launched_by=by)
    task = await _task(site)
    async with site.db.tenant_transaction(OWNER) as conn:  # Its turn is over.
        await conn.execute("UPDATE public.tasks SET status='done' WHERE id=$1", task)
    key = uuid4()
    await store.start(
        OWNER,
        BackgroundCommand(
            key, DEVICE, site.bot, task, site.chat, project, "训练", "t", "/w",
            CLOCK.now() - timedelta(hours=1), run_id=run, records_open=True,
        ),
    )  # fmt: skip
    links = Script(features=frozenset({BACKGROUND_SDK}), text=file.read_bytes())
    wakes, heard = build_wakes(site.db, CLOCK, uuid4), asyncio.Event()
    watch = RecordWatch(links, build_records(site.db, links, CLOCK, uuid4), CLOCK, heard)  # type: ignore[arg-type]
    try:
        await store.finish(OWNER, key, Ending("done", 0), CLOCK.now())
        assert OWNER.user_id in await PostgresBackgroundWork(site.db).owners()
        # The first round only fetches the numbers; the second one wakes the bot with them.
        assert await look_after(OWNER, site.db, wakes, None, None, watch) == 0
        await asyncio.wait_for(heard.wait(), 20)
        assert await look_after(OWNER, site.db, wakes, None, None, watch) == 1
        row = await store.get(OWNER, key)
        assert row and row.points == 4 and row.told_at and not row.records_open and row.alerts == 1
        found = {k.key: k.max_value for k in await experiments.keys(OWNER, run)}
        assert found == {"acc": 0.6, "epoch": 1.0}
        info = await runs.store.get(OWNER, run)
        assert info.end_reason == "finished" and len(info.snapshot["checkpoints"]) == 1  # type: ignore[arg-type]
        kinds = [e.kind for e in await PostgresEventStore(site.db).events(OWNER, run_id=run)]
        assert kinds.count("exp.run.finished") == 1 and "exp.run.best" in kinds
        messages = await PostgresConversationStore(site.db, log).messages(OWNER, site.chat, limit=5)
        texts = [m.text for m in messages]
        assert any("提醒：注意" in t for t in texts)
        assert any("代码登记了 4 个指标数据" in t for t in texts)
        assert OWNER.user_id not in await PostgresBackgroundWork(site.db).owners()
    finally:
        await watch.close()
        await experiments.delete(OWNER, run)

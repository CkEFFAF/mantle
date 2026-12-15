"""M5 sidebar storage contract, live browser session boundary and update channel."""

import asyncio
import json
from pathlib import Path
from statistics import quantiles
from time import perf_counter
from uuid import UUID

import psycopg
import pytest
from conftest import psycopg_url
from httpx2 import AsyncClient
from test_realtime_socket import PASSWORD, USERS, _gateway, _login_users, _next
from test_realtime_socket import users as users
from test_task_store import ALICE, BOB, World
from test_task_store import task_db as task_db
from test_task_store import world as world

from mantle.auth.sessions import CSRF_HEADER
from mantle.substrate.bots_protocol import BotNotFound
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.panels import PostgresPanelStore
from mantle.substrate.panels_fakes import InMemoryPanelStore
from mantle.substrate.panels_protocol import (
    PanelLayout,
    PanelTask,
    PanelUpdate,
    Sidebar,
    StaleLayout,
)


@pytest.fixture
async def panels(world: World, request):
    bot_id = await world.bot(ALICE, "scout")
    bot = await world.bots.get(ALICE, bot_id)
    task_id = await world.task(ALICE, bot_id, "Collect reports")
    if isinstance(world.events, InMemoryEventLog):
        store = InMemoryPanelStore(world.events)
        layout = PanelLayout.stored(bot.sidebar)
        task = PanelTask(
            id=task_id,
            bot_id=bot_id,
            title="Collect reports",
            status="queued",
            version=1,
            waiting_on=None,
            waiting_reason=None,
            conversation_id=None,
            progress={},
            device=None,
            model=None,
        )
        store.snapshots[ALICE.user_id, bot_id] = Sidebar(
            bot_id=bot_id, layout=layout, revision_id=layout.revision, tasks=(task,)
        )
    else:
        store = PostgresPanelStore(request.getfixturevalue("task_db"), world.events)
    return store, bot


async def test_sidebar_is_owner_only_and_layout_saves_are_fenced(world, panels):
    store, bot = panels
    now = world.clock.now()
    with pytest.raises(BotNotFound):
        await store.read(BOB, bot.id, now, files=True)
    initial = await store.read(ALICE, bot.id, now, files=True)
    assert [t.title for t in initial.tasks] == ["Collect reports"]
    assert initial.usage is None
    order = tuple(
        p.model_copy(update={"config": p.config.model_copy(update={"visible": p.panel != "tasks"})})
        for p in reversed(initial.layout.panels)
    )
    change = PanelUpdate(panels=order, revision_id=initial.revision_id)
    with pytest.raises(BotNotFound):
        await store.configure(BOB, bot.id, change)
    results = await asyncio.gather(
        *(store.configure(ALICE, bot.id, change) for _ in range(2)), return_exceptions=True
    )
    assert sum(isinstance(r, StaleLayout) for r in results) == 1
    current = await store.read(ALICE, bot.id, now, files=True)
    assert current.layout.panels == order and current.revision_id != initial.revision_id
    assert current.tasks == ()
    assert (await world.bots.get(ALICE, bot.id)).version == bot.version
    assert len(await world.events.list(ALICE, types={"bot.updated"})) == 1
    assert not await world.events.list(BOB, types={"bot.updated"})


@pytest.mark.integration
async def test_sidebar_http_permissions_updates_and_latency(migrated_database, users, tmp_path):
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, automation=True, documents=True) as server,
    ):
        base, app = server
        app.state.run_bots = False
        owner, other = await _login_users(migrated_database, server, http)
        bot = await owner.post(
            "/v1/bots",
            {"template": "research", "slug": "scout", "name": "Scout"},
            key=UUID(int=71309),
        )
        bot_id = bot["id"]
        url = f"{base}/v1/bots/{bot_id}/sidebar"
        mine = {"Cookie": owner.cookie, CSRF_HEADER: owner.csrf}
        theirs = {"Cookie": other.cookie, CSRF_HEADER: other.csrf}
        assert (await http.get(url)).status_code == 401
        assert (await http.get(url, headers=theirs)).status_code == 404
        started = perf_counter()
        first = await http.get(url, headers=mine)
        elapsed = (perf_counter() - started) * 1000
        assert first.status_code == 200, first.text
        assert "no-store" in first.headers["cache-control"]
        data = first.json()
        assert data["bot_id"] == bot_id and not data["triggers"]
        order = data["layout"]["panels"][::-1]
        for p in order:
            p["config"]["visible"] = True
        body = {"revision_id": data["revision_id"], "panels": order}
        assert (await http.put(url, json=body, headers={"Cookie": owner.cookie})).status_code == 403
        assert (await http.put(url, json=body, headers=theirs)).status_code == 404
        for invalid in (
            order[:2],
            order[:-1] + order[:1],
            [{**p, "config": {"visible": False}} for p in order],
        ):
            assert (
                await http.put(url, headers=mine, json={**body, "panels": invalid})
            ).status_code == 422
        channel = f"sidebar:{bot_id}"
        subscribe = json.dumps({"op": "subscribe", "channels": [{"name": channel}]})
        async with other.socket() as ws:
            await ws.send(subscribe)
            assert (await _next(ws, "error"))["code"] == "not_found"
        async with owner.socket() as ws:
            await ws.send(subscribe)
            await _next(ws, "subscribed")
            saved = await http.put(url, headers=mine, json=body)
            assert saved.status_code == 200, saved.text
            event = await _next(ws, "bot.updated")
            assert event["ch"] == channel and "panels" not in str(event)
            assert (await http.put(url, headers=mine, json=body)).status_code == 409
            await owner.post(
                "/v1/tasks",
                {"title": "Report", "bot_id": bot_id, "description": "private-marker"},
                key=UUID(int=71310),
            )
            assert (await _next(ws, "task.created"))["ch"] == channel
        updated = (await http.get(url, headers=mine)).json()
        assert updated["layout"]["panels"] == order
        assert updated["tasks"][0]["title"] == "Report" and "private-marker" not in str(updated)
        assert updated["usage"]["requests"] == 0
        assert (await http.get(f"{base}/v1/bots/{bot_id}", headers=mine)).json()["sidebar"] == [
            p["panel"] for p in order
        ]
        times = []
        for _ in range(20):
            start = perf_counter()
            assert (await http.get(url, headers=mine)).status_code == 200
            times.append((perf_counter() - start) * 1000)
        refresh = quantiles(times, n=20, method="inclusive")[-1]
        print(f"Sidebar first {elapsed:.1f} ms, refresh p95 {refresh:.1f} ms")
        budgets = json.loads(Path("bench/budgets.json").read_text())
        assert elapsed < budgets["bot_sidebar_p95_ms"]
        assert refresh < budgets["bot_sidebar_refresh_p95_ms"]


@pytest.fixture
def panel_subjects(migrated_database, users):
    owner = next(iter(USERS))
    try:
        yield owner
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for statement in (
                "DELETE FROM public.triggers WHERE owner_id=%s",
                "DELETE FROM public.usage_records WHERE owner_id=%s",
                "DELETE FROM public.usage_limits WHERE owner_id=%s",
                "DELETE FROM public.approvals WHERE owner_id=%s",
                "DELETE FROM public.devices WHERE owner_id=%s",
            ):
                conn.execute(statement, (owner,))


def _add_subjects(conn, owner, bot, chat):
    device = UUID(int=71501)
    conn.execute(
        """
        INSERT INTO public.devices (
            id,owner_kind,owner_id,name,labels,projects,inventory,inventory_hash,
            excluded,public_key,cert_serial,cert_expires_at,enrolled_at,
            last_inventory_at,protocol_version,client_version
        ) VALUES (%s,'user',%s,'Laptop','{}','{}','{}',%s,'{}',%s,'71501',
                    now()+interval '1 day',now(),now(),4,'0.1.0')
    """,
        (device, owner, b"h" * 32, b"k" * 32),
    )
    conn.execute(
        "UPDATE public.bots SET allowed_devices=ARRAY[%s] WHERE id=%s AND owner_id=%s",
        (device, bot, owner),
    )
    for n, seconds in enumerate((60, -10)):
        conn.execute(
            """
            INSERT INTO public.approvals (
                id,owner_kind,owner_id,bot_id,device_id,op,op_class,path,detail,created_at,expires_at
            ) VALUES (%s,'user',%s,%s,%s,'files.read','files.read','/report',
                      '{"private-marker":true}',now()-interval '1 minute',now()+%s*interval '1 second')
        """,
            (UUID(int=71510 + n), owner, bot, device, seconds),
        )
    conn.execute(
        """
        INSERT INTO public.usage_records (
            ts,owner_kind,owner_id,account_id,account_kind,model,bot_id,input_tokens,cached_tokens,
            output_tokens,reasoning_tokens,outcome
        ) SELECT now()-age,'user',%s,%s,'user','lab',%s,5,0,3,0,'ok'
          FROM unnest(ARRAY[interval '1 hour',interval '25 hours']) age
    """,
        (owner, UUID(int=71520), bot),
    )
    conn.execute(
        """
        INSERT INTO public.usage_limits (
            id,owner_kind,owner_id,label,target,period,amount,unit,action,created_at,updated_at
        ) VALUES (%s,'user',%s,'Samples',%s,'day',100,'tokens','warn',now(),now())
    """,
        (UUID(int=71521), owner, json.dumps({"bot": bot})),
    )
    original = UUID(int=71522)
    conn.execute(
        """
        INSERT INTO public.messages(id,owner_kind,owner_id,conversation_id,author_kind,author_id,
                                    role,content,status,created_at)
        VALUES (%s,'user',%s,%s,'user',%s,'user','[]','complete',now())
    """,
        (original, owner, chat, owner),
    )
    conn.execute(
        """
        INSERT INTO public.messages(id,owner_kind,owner_id,conversation_id,author_kind,author_id,
                                    role,content,status,created_at,reply_to,provenance)
        VALUES (%s,'user',%s,%s,'bot',%s,'assistant',%s,'complete',now(),%s,'{"routing":"ask"}')
    """,
        (
            UUID(int=71523),
            owner,
            chat,
            bot,
            json.dumps(
                [
                    {
                        "type": "choice",
                        "prompt": "New task?",
                        "options": [{"id": "new", "label": "Start"}],
                    }
                ]
            ),
            original,
        ),
    )


@pytest.mark.integration
async def test_all_sidebar_projections_keep_scopes_and_private_fields_separate(
    migrated_database, panel_subjects, tmp_path
):
    async with (
        AsyncClient(trust_env=False) as http,
        _gateway(migrated_database, tmp_path, automation=True, documents=True) as server,
    ):
        base, app = server
        app.state.run_bots = False
        owner, other = await _login_users(migrated_database, server, http)
        bot = await owner.post(
            "/v1/bots", {"template": "research", "slug": "lab", "name": "Lab"}, key=UUID(int=71530)
        )
        bid = bot["id"]
        chat = await owner.post("/v1/conversations", {"bot_ids": [bid]})
        url = f"{base}/v1/bots/{bid}/sidebar"
        headers = {"Cookie": owner.cookie, CSRF_HEADER: owner.csrf}
        initial = (await http.get(url, headers=headers)).json()
        panels = initial["layout"]["panels"]
        for item in panels:
            item["config"]["visible"] = True
            if item["panel"] == "records":
                item["config"]["record_type"] = "note"
        assert (
            await http.put(
                url, headers=headers, json={"revision_id": initial["revision_id"], "panels": panels}
            )
        ).status_code == 200
        step = await http.post(
            base + "/v1/auth/step-up", json={"password": PASSWORD}, headers=headers
        )
        assert step.status_code == 204
        owner.csrf = headers[CSRF_HEADER] = step.headers[CSRF_HEADER]
        owner.cookie = headers["Cookie"] = "; ".join(
            row.split(";", 1)[0] for row in step.headers.get_list("set-cookie")
        )
        hook = await owner.post(
            "/v1/triggers",
            {
                "bot_id": bid,
                "kind": "webhook",
                "name": "Changes",
                "task_template": {"title": "private-marker"},
            },
            key=UUID(int=71531),
        )
        for kind, scope in (
            ("note", bot["scope_id"]),
            ("todo", bot["scope_id"]),
            ("note", f"user:{panel_subjects}"),
        ):
            await owner.post(
                "/v1/records", {"scope": scope, "type": kind, "body": {"text": "Observe"}}
            )
        doc = await owner.post(
            "/v1/documents",
            {"scope_id": bot["scope_id"], "format": "markdown", "name": "Results"},
            key=UUID(int=71532),
        )
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            _add_subjects(conn, panel_subjects, bid, chat["id"])
        result = await http.get(url, headers=headers)
        assert result.status_code == 200, result.text
        data = result.json()
        assert [r["id"] for r in data["triggers"]] == [hook["id"]]
        assert hook["webhook_secret"] not in result.text and "private-marker" not in result.text
        assert [r["kind"] for r in data["records"]] == ["note"]
        assert [r["kind"] for r in data["custom"]] == ["todo"]
        assert [r["id"] for r in data["files"]] == [doc["id"]]
        assert [r["name"] for r in data["devices"]] == ["Laptop"]
        assert [r["op"] for r in data["approvals"]] == ["files.read"]
        assert [r["prompt"] for r in data["questions"]] == ["New task?"]
        assert data["usage"]["requests"] == 1 and data["usage"]["tokens"] == 8
        assert data["usage"]["limits"][0]["unit"] == "tokens"
        detail = f"{base}/v1/approvals?approval_id={UUID(int=71510)}&limit=1"
        assert (await http.get(detail, headers=headers)).json()[0]["id"] == str(UUID(int=71510))
        assert (await http.get(detail + "&status=denied", headers=headers)).json() == []
        assert (await http.get(detail, headers={"Cookie": other.cookie})).json() == []
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute(
                "UPDATE public.messages SET status='redacted' WHERE id=%s", (UUID(int=71522),)
            )
        assert (await http.get(url, headers=headers)).json()["questions"] == []

        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            _fill_history(conn, panel_subjects, bid)
        samples = []
        for _ in range(20):
            start = perf_counter()
            response = await http.get(url, headers=headers)
            samples.append((perf_counter() - start) * 1000)
            assert response.status_code == 200, response.text
        cards = response.json()["tasks"]
        assert len(cards) == 42
        assert [card["model"] for card in cards if card["model"]] == ["case-model"]
        refresh = quantiles(samples, n=20, method="inclusive")[-1]
        print(f"42 cards and 20000 unrelated usage rows: p95 {refresh:.1f} ms")
        assert (
            refresh
            < json.loads(Path("bench/budgets.json").read_text())["bot_sidebar_refresh_p95_ms"]
        )


def _fill_history(conn, owner, bot):
    conn.execute(
        """
        INSERT INTO public.tasks(id,owner_kind,owner_id,bot_id,title,status,waiting_on,waiting_reason,
                                 created_by,created_at,updated_at)
        SELECT md5(state||n::text)::uuid,'user',%s,%s,state||n::text,state,
               CASE WHEN state='waiting' THEN 'user' END,CASE WHEN state='waiting' THEN 'select' END,
               '{}',now()-interval '2 hours',now()
        FROM unnest(ARRAY['waiting','running','paused','queued','done','cancelled','failed']) state,
             generate_series(1,6) n
    """,
        (owner, bot),
    )
    conn.execute(
        """
        INSERT INTO public.runs(id,owner_kind,owner_id,task_id,bot_id,attempt,status,started_at,ended_at)
        SELECT md5(title||'run')::uuid,'user',owner_id,id,bot_id,1,
               CASE WHEN status='queued' THEN 'lost' ELSE status END,now()-interval '2 hours',
               CASE WHEN status NOT IN ('waiting','running') THEN now() END
        FROM public.tasks WHERE owner_id=%s AND bot_id=%s
    """,
        (owner, bot),
    )
    conn.execute(
        """
        INSERT INTO public.usage_records(ts,owner_kind,owner_id,account_id,account_kind,model,bot_id,
                                         input_tokens,cached_tokens,output_tokens,reasoning_tokens,outcome,run_id)
        SELECT now()-interval '1 hour','user',%s,%s,'user',
               CASE WHEN n=0 THEN 'case-model' ELSE 'other' END,%s,1,0,2,0,'ok',
               CASE WHEN n=0 THEN md5('done1run')::uuid ELSE md5(n::text)::uuid END
        FROM generate_series(0,20000) n
    """,
        (owner, UUID(int=71520), bot),
    )

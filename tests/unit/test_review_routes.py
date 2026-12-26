"""Only the owner's browser convenes a council, starts it and adopts from it (0018)."""

from datetime import timedelta
from types import SimpleNamespace
from uuid import UUID

import pytest

from mantle.core.principal import Principal
from mantle.gateway.routes import conversations, reviews
from mantle.review.service import Reviews, Subject
from mantle.substrate.bots_fakes import InMemoryBotStore, InMemoryTemplateStore
from mantle.substrate.bots_protocol import BotDraft
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.reviews_fakes import InMemoryReviewStore
from mantle.substrate.reviews_protocol import Council, ReviewConflict, ReviewNotFound, SubjectKind
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE

DRAFT, BOT, WRITER, REDO = (UUID(int=n) for n in (8001, 8002, 8003, 8004))
TEXT = "共 1,335 个场景。\n划分沿用官方的。"


class Desk(reviews.Room):
    """A draft on the table instead of the research store; ``sent`` is the author's mail."""

    status = "pending"
    sent: list[str] = []
    text = TEXT

    async def subject(
        self, principal: Principal, kind: SubjectKind, scope: str, subject_id: UUID
    ) -> Subject:
        if (principal.user_id, scope, subject_id) != (ME.user_id, SCOPE, DRAFT):
            raise ReviewNotFound
        if Desk.status != "pending":
            raise ReviewConflict
        return Subject(kind, DRAFT, 1, SCOPE, "先验", Desk.text, "整理先验", WRITER)

    async def send_back(self, principal: Principal, council: Council, note: str):  # type: ignore[no-untyped-def]
        if Desk.status != "pending":
            raise ReviewConflict

        async def send(work: object) -> UUID:
            Desk.sent.append(note)
            return REDO

        return send


class Player:
    async def figure(self, ctx: object, kind: str, key: UUID) -> None:
        return None

    place = figure


class Work:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *error: object) -> None:
        return None


@pytest.fixture
async def desk(api):
    Desk.status, Desk.sent, Desk.text = "pending", [], TEXT
    bots = InMemoryBotStore(InMemoryEventLog(api.lab.clock))
    template = await InMemoryTemplateStore().template("general")
    for key, slug in ((BOT, "checker"), (WRITER, "writer")):
        draft = BotDraft(key, slug, slug, "#334455", template, projects=(SCOPE,))
        await bots.create(ME, draft, api.lab.clock.now())
    store = InMemoryReviewStore({ME.user_id: {BOT, WRITER}})
    stores = SimpleNamespace(
        clock=api.lab.clock,
        ids=api.lab.next_id,
        database=SimpleNamespace(unit_of_work=lambda ctx: Work()),
    )
    api.app.include_router(reviews.router)
    made = Desk(Reviews(store, bots, api.lab.clock, api.lab.next_id), None, stores, Player())  # type: ignore[arg-type]
    api.app.dependency_overrides[reviews.room] = lambda: made
    api.app.state.supervision_wake = SimpleNamespace(set=lambda: None)
    return store


CONVENE = {"kind": "research_draft", "scope": SCOPE, "subject_id": str(DRAFT), "version": 1}
WHERE = {"kind": "research_draft", "scope": SCOPE, "subject_id": str(DRAFT)}
SEAT = {"lens": "数字", "looks_at": "能否复算", "bot_id": str(BOT)}
ROOT = "http://test/v1/reviews"


async def test_tick_adopt_and_send_back(api, desk):
    api.browser()
    empty = await api.client.get(ROOT, params=WHERE)
    assert empty.json() == {"council": None, "redo": None, "lenses": []}
    assert "no-store" in empty.headers["cache-control"]
    made = await api.client.post(ROOT, json=CONVENE | {"note": "看数字"})
    assert made.status_code == 201, made.text
    council = made.json()
    assert (council["status"], council["current"], council["seats"]) == ("planning", True, [])
    assert TEXT not in made.text
    path = f"{ROOT}/{council['id']}"
    assert (await api.client.post(ROOT, json=CONVENE)).status_code == 409
    begun = await api.client.post(path + "/start", json={"version": 1, "seats": [SEAT]})
    assert begun.status_code == 200, begun.text
    (seat,) = begun.json()["seats"]
    assert (seat["status"], seat["opinions"]) == ("queued", [])
    (task_id,) = desk.tasks
    opinion = {
        "quote": "1,335",
        "start": 2,
        "end": 7,
        "problem": "没有出处",
        "suggestion": "写明统计脚本",
        "importance": 3,
    }
    desk.finish(task_id, "done", api.lab.clock.now(), {"opinions": [opinion]})
    assert await desk.settle(ME, task_id, api.lab.clock.now())
    done = (await api.client.get(ROOT, params=WHERE)).json()["council"]
    assert done["status"] == "done"
    assert done["seats"][0]["opinions"] == [opinion | {"index": 0, "place": 0}]
    pick = {"seat_id": seat["id"], "index": 0}
    body = {"version": done["version"], "picks": [pick], "own": ["补一张表"]}
    for wrong in (
        {"picks": [], "own": []},
        {"picks": [pick | {"index": 1}]},
        {"picks": [pick] * 2},
    ):
        assert (await api.client.post(path + "/adopt", json=body | wrong)).status_code == 422
    assert Desk.sent == []
    adopted = await api.client.post(path + "/adopt", json=body)
    assert adopted.status_code == 200, adopted.text
    assert (adopted.json()["status"], adopted.json()["adopted"]) == ("adopted", 2)
    assert Desk.sent == ["1. 原文「1,335」\n问题：没有出处\n改法：写明统计脚本\n\n2. 补一张表"]
    assert (await api.client.post(path + "/adopt", json=body)).status_code == 409


async def test_the_owner_reads_what_the_bots_read(api, desk):
    api.browser()
    seen = await api.client.get(ROOT + "/content", params=WHERE)
    assert seen.status_code == 200 and "no-store" in seen.headers["cache-control"]
    assert seen.json() == {
        "title": "先验",
        "version": 1,
        "text": TEXT,
        "author": str(WRITER),
        "figure": None,
        "place": None,
    }
    Desk.status = "accepted"
    assert (await api.client.get(ROOT + "/content", params=WHERE)).status_code == 409
    wrong = await api.client.get(ROOT + "/content", params=WHERE | {"kind": "chapter"})
    assert wrong.status_code == 422


async def test_what_changed_meanwhile_is_not_read_for_nothing(api, desk):
    api.browser()
    council = (await api.client.post(ROOT, json=CONVENE)).json()
    Desk.status = "accepted"
    path = f"{ROOT}/{council['id']}/start"
    assert (await api.client.post(path, json={"version": 1, "seats": [SEAT]})).status_code == 409
    assert desk.tasks == {}


async def test_opinions_on_an_older_version_cannot_be_sent(api, desk):
    api.browser()
    council = (await api.client.post(ROOT, json=CONVENE)).json()
    path = f"{ROOT}/{council['id']}"
    begun = (await api.client.post(path + "/start", json={"version": 1, "seats": [SEAT]})).json()
    Desk.status = "rejected"
    seen = (await api.client.get(path)).json()
    assert seen["current"] is False and seen["status"] == "reviewing"
    body = {"version": begun["version"], "own": ["改"]}
    assert (await api.client.post(path + "/adopt", json=body)).status_code == 409
    assert Desk.sent == [] and (await api.client.get(path)).json()["status"] == "reviewing"
    assert (await api.client.post(path + "/stop", json={"version": 2})).json()[
        "status"
    ] == "stopped"
    assert (await api.client.post(ROOT, json=CONVENE)).status_code == 409


async def test_replan_retry_and_kept_viewpoints(api, desk):
    api.browser()
    council = (await api.client.post(ROOT, json=CONVENE)).json()
    path = f"{ROOT}/{council['id']}"
    assert (await api.client.post(path + "/replan", json={"version": 1})).status_code == 409
    await desk.planned(ME, UUID(council["id"]), 1, [], api.lab.clock.now())
    assert (await api.client.get(path)).json()["plan_failed"] is True
    again = await api.client.post(path + "/replan", json={"version": 2, "note": "看划分"})
    assert (again.json()["status"], again.json()["note"]) == ("planning", "看划分")
    begun = (await api.client.post(path + "/start", json={"version": 3, "seats": [SEAT]})).json()
    retry = f"{path}/seats/{begun['seats'][0]['id']}/retry"
    assert (await api.client.post(retry)).status_code == 409
    (task_id,) = desk.tasks
    desk.finish(task_id, "failed", api.lab.clock.now())
    assert (await api.client.post(retry)).json()["seats"][0]["status"] == "queued"
    kept = {"lens": " 数字 ", "looks_at": "能否复算"}
    assert (await api.client.post(ROOT + "/lenses", json=kept)).status_code == 204
    (lens,) = (await api.client.get(ROOT, params=WHERE)).json()["lenses"]
    assert (lens["lens"], lens["looks_at"]) == ("数字", "能否复算")
    assert (await api.client.delete(f"{ROOT}/lenses/{lens['id']}")).status_code == 204
    assert (await api.client.delete(f"{ROOT}/lenses/{lens['id']}")).status_code == 404


async def test_who_may_not(api, desk):
    api.browser()
    council = (await api.client.post(ROOT, json=CONVENE)).json()
    path = f"{ROOT}/{council['id']}"
    start = {"version": 1, "seats": [SEAT]}
    for body in (
        {"version": 1, "seats": []},
        {"version": 1, "seats": [SEAT] * 9},
        {"version": 1, "seats": [SEAT | {"lens": " "}]},
        {"version": True, "seats": [SEAT]},
        start | {"extra": "sentinel"},
    ):
        denied = await api.client.post(path + "/start", json=body)
        assert denied.status_code == 422 and "sentinel" not in denied.text
    stranger = {"version": 1, "seats": [SEAT | {"bot_id": str(DRAFT)}]}
    assert (await api.client.post(path + "/start", json=stranger)).status_code == 404
    assert (await api.client.post(ROOT, json=CONVENE | {"kind": "other"})).status_code == 422
    where = f"kind=research_draft&scope={SCOPE}&subject_id={DRAFT}"
    calls = [
        ("GET", f"{ROOT}/content?{where}", None),
        ("POST", ROOT, CONVENE),
        ("GET", path, None),
        ("POST", path + "/replan", {"version": 1}),
        ("POST", path + "/start", start),
        ("POST", f"{path}/seats/{BOT}/retry", None),
        ("POST", path + "/stop", {"version": 1}),
        ("POST", path + "/adopt", {"version": 1, "own": ["改"]}),
        ("POST", path + "/resend", None),
        ("DELETE", f"{ROOT}/lenses/{BOT}", None),
    ]
    api.browser(OTHER)
    for method, url, body in calls:
        reply = await api.client.request(method, url, json=body)
        assert reply.status_code == 404, (method, url, reply.text)
        assert "先验" not in reply.text
    assert (await api.client.get(ROOT, params=WHERE)).json()["council"] is None
    calls += [("GET", f"{ROOT}?kind=research_draft&scope=x&subject_id={DRAFT}", None)]
    calls += [("POST", ROOT + "/lenses", {"lens": "数字", "looks_at": "复算"})]
    api.token("experiments.read", "experiments.write")
    for method, url, body in calls:
        assert (await api.client.request(method, url, json=body)).status_code == 401
    api.app.dependency_overrides.pop(reviews.room)
    from mantle.gateway import authentication

    api.app.dependency_overrides.pop(authentication.resolve_principal)
    api.app.dependency_overrides[conversations.found] = lambda: None
    for method, url, body in calls:
        assert (await api.client.request(method, url, json=body)).status_code == 401
    assert (await desk.get(ME, UUID(council["id"]))).council.status == "planning"


async def test_the_new_version_shows_what_became_of_each_opinion(api, desk):
    api.browser()
    path = f"{ROOT}/{(await api.client.post(ROOT, json=CONVENE)).json()['id']}"
    begun = (await api.client.post(path + "/start", json={"version": 1, "seats": [SEAT]})).json()
    (task_id,) = desk.tasks
    rows = [
        {"quote": q, "start": TEXT.index(q), "end": TEXT.index(q) + len(q)}
        | {"problem": "问题", "suggestion": "改" + q, "importance": 2}
        for q in ("共 1,335 个场景。", "划分沿用官方的。")
    ]
    desk.finish(task_id, "done", api.lab.clock.now(), {"opinions": rows})
    await desk.settle(ME, task_id, api.lab.clock.now())
    seat = begun["seats"][0]["id"]
    body = {
        "version": 3,
        "picks": [{"seat_id": seat, "index": 0}, {"seat_id": seat, "index": 1, "text": "写清楚"}],
        "own": ["补一张表"],
    }
    sent = (await api.client.post(path + "/adopt", json=body)).json()
    assert (sent["redo"], sent["changes_only"]) == ("making", False)
    assert (await api.client.get(ROOT, params=WHERE)).json()["redo"] is None
    follow = CONVENE | {"changes_only": True}
    assert (await api.client.post(ROOT, json=follow)).status_code == 404
    desk.arrive(ME, REDO, DRAFT)
    assert (await api.client.post(ROOT, json=follow)).status_code == 422  # Nothing changed.
    Desk.text = "共 1,336 个场景。\n划分沿用官方的。\n\n\n中间。\n\n结尾。"
    page = (await api.client.get(ROOT, params=WHERE)).json()
    assert page["council"]["redo"] == "done"
    redo = page["redo"]
    assert (redo["council_id"], redo["suggested"], redo["changes"]) == (sent["id"], False, 2)
    assert [(r["asked"], r["state"], r["before"], r["after"]) for r in redo["adopted"]] == [
        ("改共 1,335 个场景。", "changed", "共 1,335 个场景。", "共 1,336 个场景。"),
        ("写清楚", "near", "", "中间。\n\n结尾。"),
        ("补一张表", "own", "", ""),
    ]
    assert redo["others"] == [] and redo["more"] == 0
    api.lab.clock.advance(timedelta(seconds=1))
    again = await api.client.post(ROOT, json=follow)
    assert again.status_code == 201, again.text
    council = again.json()
    assert (council["status"], council["changes_only"]) == ("ready", True)
    assert [(s["lens"], s["bot_id"]) for s in council["seats"]] == [("数字", str(BOT))]
    Desk.status = "accepted"
    assert (await api.client.get(ROOT, params=WHERE)).json()["redo"] is None


async def test_only_a_failed_change_to_learning_content_is_asked_for_again(api, desk):
    api.browser()
    path = f"{ROOT}/{(await api.client.post(ROOT, json=CONVENE)).json()['id']}"
    assert (await api.client.post(path + "/resend")).status_code == 409
    await api.client.post(path + "/start", json={"version": 1, "seats": [SEAT]})
    await api.client.post(path + "/adopt", json={"version": 2, "own": ["改"]})
    desk.arrive(ME, REDO, None)
    assert (await api.client.get(path)).json()["redo"] == "failed"
    # A draft goes back through its chat, where the owner sees the task fail.
    assert (await api.client.post(path + "/resend")).status_code == 409

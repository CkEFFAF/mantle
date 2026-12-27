"""Runs report back to the chat that submitted them (m32 §4.18)."""

from types import SimpleNamespace
from uuid import UUID

import pytest

from mantle.gateway.routes import daily_tasks, research_queue, research_records
from mantle.substrate.research_automation_protocol import Automation
from mantle.substrate.research_protocol import ResearchNotFound
from mantle.substrate.research_queue_protocol import QueueItem
from tests.unit.test_research_routes import Gateway
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, SCOPE

CHAT, BOT, RUN = UUID(int=11), UUID(int=12), UUID(int=13)


async def test_submit_remembers_the_chat_to_report_to(api: Gateway) -> None:
    v = await api.lab.variant()
    api.token("experiments.read", "experiments.write")
    body = {"scope": SCOPE, "variant_id": str(v.id), "command": "python train.py", "workdir": "/w"}
    plain = await api.client.post("queue/items", json=body)
    assert plain.json()["submitted_by"] == {"kind": "sdk"}
    chat = {"conversation_id": str(CHAT), "bot_id": str(BOT)}
    replied = await api.client.post("queue/items", json={**body, "reply_to": chat})
    assert replied.status_code == 201
    assert replied.json()["submitted_by"] == {"kind": "sdk", **chat}
    bad = await api.client.post("queue/items", json={**body, "reply_to": {"conversation_id": "x"}})
    assert bad.status_code == 422


def _patch(
    monkeypatch: pytest.MonkeyPatch, end_reason: str = "finished", level: str = "standard"
) -> list[dict]:
    sent: list[dict] = []
    idea = SimpleNamespace(id=UUID(int=1), slug="edge", scope_id=SCOPE)
    variant = SimpleNamespace(id=UUID(int=2), idea_id=idea.id, slug="v3")

    class Archive:
        def __init__(self, *_: object) -> None: ...
        async def get_variant(self, ctx, vid):  # noqa: ANN001
            return variant

        async def get_idea(self, ctx, iid):  # noqa: ANN001
            return idea

    class RunInfos:
        def __init__(self, *_: object) -> None: ...
        async def get(self, ctx, rid):  # noqa: ANN001
            return SimpleNamespace(end_reason=end_reason, end_note="loss 发散")

    class Recs:
        async def check_discussion(self, ctx, record, bot, chat):  # noqa: ANN001
            if ctx != ME or record is not idea or bot != BOT or chat != CHAT:
                raise ResearchNotFound

        async def digest(self, ctx, iid, vid):  # noqa: ANN001
            return f"digest {iid} {vid}"

    class Level:
        def __init__(self, *_: object) -> None: ...
        async def get(self, ctx):  # noqa: ANN001
            return Automation(level)  # type: ignore[arg-type]

    async def database(_request: object) -> object:
        return object()

    async def records(_request: object) -> Recs:
        return Recs()

    async def hand(request, ctx, **kw):  # noqa: ANN001
        sent.append(kw)
        return UUID(int=20), UUID(int=21)

    monkeypatch.setattr(research_queue, "identity_database", database)
    monkeypatch.setattr(research_queue, "PostgresResearchStore", Archive)
    monkeypatch.setattr(research_queue, "PostgresAutomationStore", Level)
    monkeypatch.setattr(research_queue, "PostgresRunInfoStore", RunInfos)
    monkeypatch.setattr(research_queue, "PostgresEventLog", lambda *a: None)
    monkeypatch.setattr(research_records, "records", records)
    monkeypatch.setattr(daily_tasks, "hand_to_bot", hand)
    return sent


def _item(**origin: str) -> QueueItem:
    return QueueItem(
        UUID(int=30), SCOPE, UUID(int=2), "python train.py", "/w", run_id=RUN, submitted_by=origin
    )


async def test_finished_run_is_handed_back_to_the_bot(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _patch(monkeypatch, "stopped_by_rule")
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(research_clock=None)))
    item = _item(kind="sdk", conversation_id=str(CHAT), bot_id=str(BOT))
    await research_queue.report_back(request, ME, item, None, exit_code=0)  # type: ignore[arg-type]
    (call,) = sent
    assert (call["bot_id"], call["conversation_id"]) == (BOT, CHAT)
    assert call["text"].startswith("【实验结果自动回报】edge / v3：止损停止：loss 发散")
    assert f"record show {UUID(int=1)} --variant {UUID(int=2)}" in call["text"]
    assert call["brief"] == f"digest {UUID(int=1)} {UUID(int=2)}"
    assert call["source"] == "research.run.report" and call["since"] == item.submitted_at
    assert "record notes" in call["text"] and "按项目手册决定下一步" in call["text"]


async def test_the_high_level_says_what_counts_at_once(monkeypatch: pytest.MonkeyPatch) -> None:
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(research_clock=None)))
    item = _item(kind="sdk", conversation_id=str(CHAT), bot_id=str(BOT))
    for level, said in (("standard", False), ("high", True)):
        [call] = await _reported(monkeypatch, request, item, level)
        assert ("直接写进记录" in call["text"]) is said


async def _reported(monkeypatch, request, item, level):  # noqa: ANN001, ANN202
    sent = _patch(monkeypatch, level=level)
    await research_queue.report_back(request, ME, item, None, exit_code=0)
    return sent


async def test_start_failure_and_missing_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = _patch(monkeypatch)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(research_clock=None)))
    item = _item(conversation_id=str(CHAT), bot_id=str(BOT))
    await research_queue.report_back(request, ME, item, "没能启动：CUDA OOM")  # type: ignore[arg-type]
    assert "没能启动：CUDA OOM" in sent[-1]["text"]
    await research_queue.report_back(request, ME, _item(kind="user"), None, exit_code=1)  # type: ignore[arg-type]
    assert len(sent) == 1


async def test_only_current_project_members_receive_sanitized_reports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent = _patch(monkeypatch)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(research_clock=None)))
    for chat, bot in ((UUID(int=900), BOT), (CHAT, UUID(int=901))):
        invalid = _item(conversation_id=str(chat), bot_id=str(bot))
        await research_queue.report_back(request, ME, invalid, "failed")  # type: ignore[arg-type]
    assert not sent
    valid = _item(conversation_id=str(CHAT), bot_id=str(BOT))
    await research_queue.report_back(
        request, ME, valid, "Authorization: Bearer invalid-fixture-value"
    )  # type: ignore[arg-type]
    assert len(sent) == 1
    assert "invalid-fixture-value" not in repr(sent)

"""Project manuals reach bots and are recorded as read (m32 §0.4, §4.14)."""

import json
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import Mock
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk.__main__ as entry
import mantle_sdk._cli as cli
import pytest

from mantle.context.protocol import CompileRequest, KnowledgeBoundary
from mantle.context.service import ContextCompiler, TokenEstimator
from mantle.gateway.research_context import (
    FULL_TEXT_CHARS,
    ResearchSources,
    onboarding_piece,
    research_pieces,
)
from mantle.research.records import card_lines
from mantle.substrate.bots_protocol import Bot, BotChanges
from mantle.substrate.conversations_protocol import Conversation
from mantle.substrate.research_code_protocol import CodeCard, CodeCardNotFound
from mantle.substrate.research_protocol import InvalidResearch, ResearchNotFound
from mantle.substrate.research_rules_protocol import OnboardingDoc, ResearchDoc
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, SCOPE, Lab

NOW = datetime(2026, 12, 20, tzinfo=UTC)
RULE = "任何结论至少 3 个 seed，报均值 ± 标准差。"


async def _manual(lab: Lab, text: str | None = RULE) -> tuple[UUID, ResearchDoc]:
    bot, entry_id = lab.next_id(), lab.next_id()
    await lab.add_member(ME, bot, SCOPE)
    lab.rule_store.entries.add((ME.user_id, entry_id))
    lab.rule_store.texts[ME.user_id, entry_id] = ("实验手册", text, "trusted")
    doc = await lab.rules.register_doc(ME, SCOPE, entry_id, "manual", bot_onboarding=True)
    return bot, doc


async def test_onboarding_is_marked_read_and_flags_new_revisions() -> None:
    lab = Lab()
    bot, doc = await _manual(lab)
    first = await lab.rules.onboarding(ME, bot, SCOPE)
    ((item, changed),) = first
    assert item.text == RULE and item.title == "实验手册" and changed
    assert not (await lab.rules.knowledge(ME, bot, SCOPE))[0]["stale"]
    ((_, changed),) = await lab.rules.onboarding(ME, bot, SCOPE)
    assert not changed
    lab.rule_store._docs[ME.user_id, doc.id] = replace(doc, revision=2)
    ((_, changed),) = await lab.rules.onboarding(ME, bot, SCOPE)
    assert changed
    # Only project members, only the owner.
    with pytest.raises(ResearchNotFound):
        await lab.rules.onboarding(ME, lab.next_id(), SCOPE)
    with pytest.raises((ResearchNotFound, InvalidResearch)):
        await lab.rules.onboarding(OTHER, bot, SCOPE)


async def test_onboarding_route_needs_a_research_token_and_hides_other_tenants(api) -> None:
    gateway = api
    bot, doc = await _manual(gateway.lab)
    params = {"scope": SCOPE, "bot_id": str(bot)}
    client = gateway.client
    gateway.token("experiments.write")
    assert (await client.get("onboarding", params=params)).status_code == 403
    gateway.token("experiments.read")
    response = await client.get("onboarding", params=params)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    (row,) = response.json()
    assert row["doc_id"] == str(doc.id) and row["text"] == RULE and row["changed"]
    assert (await client.get("onboarding", params=params)).json()[0]["changed"] is False
    missing = await client.get("onboarding", params=params | {"bot_id": str(UUID(int=99))})
    assert missing.status_code == 404 and RULE not in missing.text
    gateway.browser(OTHER)
    hidden = await client.get("onboarding", params=params)
    assert hidden.status_code in (403, 404) and RULE not in hidden.text


async def test_project_scoped_onboarding_grant_and_revoke(api) -> None:
    bot, _ = await _manual(api.lab)
    params = {"scope": SCOPE, "bot_id": str(bot)}
    client = api.client
    api.token("experiments.read", scope=SCOPE + "-another")
    assert (await client.get("onboarding", params=params)).status_code == 403
    api.token("experiments.read", scope=SCOPE)
    assert (await client.get("onboarding", params=params)).status_code == 200
    await api.lab.bots.update(ME, bot, BotChanges(status="paused"), 1, api.lab.clock.now())
    unavailable = await client.get("onboarding", params=params)
    assert unavailable.status_code == 404 and RULE not in unavailable.text


def test_sdk_prints_the_manual_for_the_agent(monkeypatch, capsys) -> None:
    scope = f"user:{UUID(int=5)}/domain:research/project:lab"
    bot = str(UUID(int=7))
    rows = [
        {
            "doc_id": str(UUID(int=8)),
            "code": "M-01",
            "kind": "manual",
            "title": "实验手册",
            "revision": 3,
            "changed": True,
            "text": RULE,
            "summary": "",
        }
    ]
    send = Mock(return_value=(200, rows))
    monkeypatch.setattr(cli, "connect", lambda s: sdk.connect(scope=s, transport=send))
    monkeypatch.setenv("MANTLE_SCOPE", scope)
    monkeypatch.delenv("MANTLE_BOT_ID", raising=False)
    assert entry.main(["docs", "onboarding"]) == 1 and not send.called
    capsys.readouterr()
    monkeypatch.setenv("MANTLE_BOT_ID", bot)
    assert entry.main(["docs", "onboarding"]) == 0
    out = capsys.readouterr().out
    assert "M-01 实验手册（有更新） · 第 3 版" in out and RULE in out
    assert send.call_args.args[1].startswith("/v1/research/onboarding?")
    assert entry.main(["docs", "onboarding", "--json"]) == 0
    assert json.loads(capsys.readouterr().out) == rows
    send.return_value = (200, [rows[0] | {"revision": "3"}])
    assert entry.main(["docs", "onboarding"]) == 1


PROJECT = f"user:{ME.user_id}/domain:research/project:lab"
BOT = UUID(int=21)
CHAT = UUID(int=22)


def _bot(**kw: object) -> Bot:
    bot = Bot(
        BOT,
        "lab-bot",
        "Lab",
        "#123456",
        "assistant@1",
        "",
        f"user:{ME.user_id}/agent:lab",
        [PROJECT],
        [],
        [],
        {"preset": "custom", "rules": []},
        {},
        {},
        [],
        1,
        "allow",  # type: ignore[arg-type]
        "active",
        1,
        NOW,
        NOW,
    )
    return replace(bot, **kw)  # type: ignore[arg-type]


def _chat(**kw: object) -> Conversation:
    chat = Conversation(CHAT, "project", PROJECT, None, [BOT], [], None, None, 1, NOW, NOW)
    return replace(chat, **kw)  # type: ignore[arg-type]


class _Rules:
    def __init__(self, docs: list[OnboardingDoc]) -> None:
        self.docs = docs

    async def onboarding(self, ctx, scope):  # noqa: ANN001, ANN201
        return self.docs if scope == PROJECT else []


class _Empty:
    async def lookup(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
        return []

    async def items(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
        return []

    async def repos(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
        return [type("Repo", (), {"id": UUID(int=30), "name": "sgg"})()]

    async def get(self, ctx, repo_id):  # noqa: ANN001, ANN201
        if repo_id != UUID(int=30):
            raise CodeCardNotFound
        return CodeCard(repo_id, summary="场景图生成基线", card={"frameworks": ["PyTorch"]})


def _doc(revision: int = 1, text: str | None = RULE, summary: str = "") -> OnboardingDoc:
    doc = ResearchDoc(UUID(int=40), PROJECT, UUID(int=41), "M-01", "manual", True, 0, revision)
    return OnboardingDoc(replace(doc, summary=summary), "实验手册", text, "trusted")


async def test_native_bots_get_the_manual_and_state_only_in_their_research_chat() -> None:
    empty = _Empty()
    sources = ResearchSources(_Rules([_doc()]), empty, empty, empty, empty)  # type: ignore[arg-type]
    pieces = await research_pieces(sources, ME, _bot(), _chat(), NOW)
    manual, recent = pieces
    assert RULE in manual.text and manual.source == f"research.doc:{UUID(int=40)}:1"
    assert manual.trust == "trusted" and manual.kind == "plugin"
    assert "场景图生成基线" in recent.text and recent.trust == "untrusted"
    for bot, chat in (
        (_bot(), _chat(kind="direct")),
        (_bot(), _chat(archived_at=NOW)),
        (_bot(), _chat(bot_ids=[])),
        (_bot(projects=[]), _chat()),
        (_bot(status="paused"), _chat()),
        (_bot(), _chat(scope_id=f"user:{ME.user_id}/project:lab")),
    ):
        assert await research_pieces(sources, ME, bot, chat, NOW) == ()
    assert await research_pieces(sources, ME, _bot(), None, NOW) == ()


def test_long_manuals_fall_back_to_the_summary_or_are_cut() -> None:
    long = "规" * (FULL_TEXT_CHARS + 1)
    assert "（摘要" in onboarding_piece(_doc(text=long, summary="三个 seed"), PROJECT, NOW).text
    cut = onboarding_piece(_doc(text=long), PROJECT, NOW).text
    assert "已截断" in cut and len(cut) < FULL_TEXT_CHARS + 200
    assert "没有可读的正文" in onboarding_piece(_doc(text=None), PROJECT, NOW).text


def test_bad_code_card_elements_do_not_abort_research_context() -> None:
    card = CodeCard(
        UUID(int=30),
        card={
            "frameworks": ["PyTorch", 10],
            "datasets": {"name": "malformed collection"},
            "models": [
                None,
                {
                    "name": "Pipeline",
                    "submodules": [["branch", "Encoder"], "unexpected", ["extra"]],
                    "forward_args": [None, "frame"],
                },
            ],
            "losses": [{"name": ["wrong"]}],
        },
        excerpts={"file.py": {"code": "separate excerpt"}},
    )
    lines = "\n".join(card_lines("repo", card))
    assert "PyTorch" in lines and "Pipeline：branch=Encoder；输入 (frame)" in lines
    assert "malformed collection" not in lines and "separate excerpt" not in lines


def test_compiler_keeps_the_manual_in_the_stable_block() -> None:
    piece = onboarding_piece(_doc(), PROJECT, NOW)
    request = CompileRequest(
        boundary=KnowledgeBoundary(ME.user_id, f"user:{ME.user_id}/agent:lab", (PROJECT,), None),
        now=NOW,
        instructions="You are Lab.",
        query="下一步做什么？",
        window_tokens=32000,
        output_tokens=1024,
        onboarding=(piece,),
    )
    result = ContextCompiler(TokenEstimator()).compile(request)
    (item,) = [i for i in result.included if i.id == piece.id]
    assert item.block == "stable" and any(RULE in m.text for m in result.messages)

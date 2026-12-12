"""Check writer decisions against fixed evidence and memory versions."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock
from uuid import UUID

import pytest

from mantle.core.fakes import FakeClock
from mantle.core.tenancy import TenantContext
from mantle.core.trust import origin
from mantle.memory.writer import (
    InvalidWriterOutput,
    MemoryWriter,
    ProposedWrite,
    WriteDecision,
    _transcript,
    decide_writes,
    parse_proposals,
)
from mantle.substrate.episodes_protocol import Episode, EpisodeEvidence, EpisodeStore
from mantle.substrate.jobs_protocol import Job
from mantle.substrate.memory_protocol import MAX_RECALL_TEXT, MemoryItem, MemoryStore, ScoredMemory
from mantle.substrate.memory_writer_protocol import WRITE_MEMORY, MemoryWriterStore
from mantle.substrate.protocol import Owner

USER, OTHER, EPISODE, MESSAGE, ITEM = (UUID(int=96_000 + i) for i in range(5))
PERSONAL = f"user:{USER}"
PROJECT = f"{PERSONAL}/project:writer-fixture"
AT = datetime(2026, 11, 3, tzinfo=UTC)
STATEMENT = "我的实验报告使用中文。"
SOURCE = EpisodeEvidence(MESSAGE, "user", f"请记住，{STATEMENT}", AT, "trusted")
SUMMARY = Episode(
    EPISODE,
    Owner.user(USER),
    PROJECT,
    "run",
    UUID(int=96_005),
    AT,
    AT,
    "Report language",
    "The user described their report language",
    (MESSAGE,),
    "internal",
    origin("provider", f"episode:{EPISODE}"),
    "active",
    None,
    AT,
    AT,
)
CURRENT = MemoryItem(
    ITEM,
    Owner.user(USER),
    PROJECT,
    "preference",
    "My reports use English",
    None,
    0.5,
    1,
    "trusted",
    origin("user", PERSONAL),
    "active",
    None,
    None,
    None,
    None,
    0,
    0,
    7,
    AT - timedelta(days=2),
    AT - timedelta(days=1),
    tier="confirmed",
)


def _proposal(**overrides: object) -> ProposedWrite:
    entry: dict[str, object] = {
        "action": "add",
        "text": STATEMENT,
        "kind": "preference",
        "scope": "personal",
        "evidence_ids": (MESSAGE,),
        "confidence": 0.9,
    }
    return ProposedWrite.model_validate(entry | overrides)


def _decide(
    *proposals: ProposedWrite,
    source: EpisodeEvidence = SOURCE,
    target: MemoryItem = CURRENT,
    episode: Episode = SUMMARY,
) -> tuple[WriteDecision, ...]:
    return decide_writes(
        proposals,
        episode=episode,
        evidence=(source,),
        existing={target.id: target},
        user_id=USER,
        model_trust="internal",
    )


def test_structured_response_rejects_unknown_fields_missing_targets_and_invalid_dates() -> None:
    base = _proposal().model_dump(mode="json")
    assert parse_proposals(json.dumps({"operations": [base]})) == (_proposal(),)
    assert parse_proposals('{"operations":[]}') == ()
    for change in (
        {"action": "update"},
        {"confidence": 1.5},
        {"evidence_ids": [str(MESSAGE), str(MESSAGE)]},
        {"tier": "confirmed"},
        {"valid_until": "2026-11-10T00:00:00"},
    ):
        with pytest.raises(InvalidWriterOutput):
            parse_proposals(json.dumps({"operations": [base | change]}))


def test_only_a_verbatim_user_preference_can_be_added_to_personal_memory() -> None:
    personal_episode = replace(SUMMARY, scope_id=PERSONAL)
    (direct,) = _decide(_proposal(), episode=personal_episode)
    assert (direct.scope_id, direct.tier, direct.disposition) == (PERSONAL, "confirmed", "commit")
    (inferred,) = _decide(_proposal(text="The user usually prefers Chinese reports"))
    assert (inferred.scope_id, inferred.tier) == (PROJECT, "observed")
    assert not _decide(
        _proposal(text="The user usually prefers Chinese reports"), episode=personal_episode
    )
    assert not _decide(_proposal(evidence_ids=(OTHER,)))


@pytest.mark.parametrize("kind", ("fact", "decision", "procedure"))
def test_untrusted_content_stays_tentative_and_cannot_replace_the_current_memory(kind: str) -> None:
    external = replace(SOURCE, role="assistant", trust="untrusted")
    add = _proposal(kind=kind, text="A tool reported a successful calibration")
    replace_old = _proposal(action="supersede", target_id=ITEM)
    reinforce = _proposal(action="reinforce", target_id=ITEM, text=None)
    added, reinforced = _decide(add, replace_old, reinforce, source=external)
    assert (added.scope_id, added.kind, added.tier) == (PROJECT, "result", "tentative")
    assert added.proposal.text == f"Reported in message {MESSAGE}: {add.text}"
    assert (reinforced.proposal.action, reinforced.tier, reinforced.target_version) == (
        "reinforce",
        "confirmed",
        7,
    )


def test_newer_evidence_requires_a_question_for_confirmed_conflicts() -> None:
    proposal = _proposal(action="supersede", target_id=ITEM)
    (confirmed,) = _decide(proposal)
    assert (confirmed.scope_id, confirmed.disposition, confirmed.target_version) == (
        PROJECT,
        "ask",
        7,
    )
    (observed,) = _decide(proposal, target=replace(CURRENT, tier="observed"))
    assert observed.disposition == "commit"
    assert not _decide(proposal, source=replace(SOURCE, at=AT - timedelta(days=2)))
    queued = replace(
        CURRENT, statement_at=AT - timedelta(minutes=10), updated_at=AT + timedelta(minutes=20)
    )
    (correction,) = _decide(proposal, target=queued)
    assert correction.disposition == "ask"
    assert not _decide(proposal, target=replace(queued, statement_at=AT))


def test_updates_are_limited_to_current_candidates_and_the_episode_scope() -> None:
    proposal = _proposal(action="update", target_id=ITEM)
    assert not _decide(proposal, target=replace(CURRENT, owner=Owner.user(OTHER)))
    assert not _decide(proposal, target=replace(CURRENT, scope_id=f"{PERSONAL}/project:other"))
    assert not _decide(proposal, target=replace(CURRENT, scope_id=PERSONAL))
    assert not _decide(proposal, target=replace(CURRENT, status="archived"))
    assert len(_decide(proposal, proposal)) == 1
    (unchanged,) = _decide(_proposal(action="supersede", target_id=ITEM, text=CURRENT.content))
    assert (unchanged.proposal.action, unchanged.disposition) == ("reinforce", "commit")


def test_same_statement_is_not_copied_to_another_scope_or_added_twice() -> None:
    repeat = _proposal(text=f" {STATEMENT} ")
    local = _proposal(scope="project")
    results = _decide(_proposal(), repeat, local)
    assert [result.scope_id for result in results] == [PROJECT]


def test_writer_keeps_case_sensitive_claims_distinct() -> None:
    statement = "The output is Stored.csv."
    source = replace(SOURCE, text=statement)
    original = _proposal(kind="fact", text=statement)
    changed_case = _proposal(kind="fact", text="The output is stored.csv.")
    first, second = _decide(original, changed_case, source=source)
    assert (first.tier, second.tier) == ("confirmed", "observed")


def test_repeated_external_claim_with_different_citations_has_one_result() -> None:
    episode = replace(SUMMARY, message_ids=(MESSAGE, OTHER))
    report = replace(SOURCE, role="tool", trust="untrusted")
    repeated = replace(report, message_id=OTHER)
    add = _proposal(kind="fact", scope="project")
    decisions = decide_writes(
        (add, add.model_copy(update={"evidence_ids": (OTHER,)})),
        episode=episode,
        evidence=(report, repeated),
        existing={},
        user_id=USER,
        model_trust="internal",
    )
    assert [
        (decision.kind, decision.tier, decision.proposal.evidence_ids) for decision in decisions
    ] == [("result", "tentative", (MESSAGE,))]


def test_direct_user_statement_takes_precedence_over_a_repeated_inference() -> None:
    episode = replace(SUMMARY, message_ids=(MESSAGE, OTHER))
    inference = replace(SOURCE, message_id=OTHER, role="assistant", trust="internal")
    statement = _proposal(scope="project")
    decisions = decide_writes(
        (statement.model_copy(update={"evidence_ids": (OTHER,)}), statement),
        episode=episode,
        evidence=(SOURCE, inference),
        existing={},
        user_id=USER,
        model_trust="internal",
    )
    assert [(decision.tier, decision.proposal.evidence_ids) for decision in decisions] == [
        ("confirmed", (MESSAGE,))
    ]


def test_repeated_statements_at_the_same_tier_use_the_latest_evidence() -> None:
    episode = replace(SUMMARY, message_ids=(MESSAGE, OTHER))
    later = replace(SOURCE, message_id=OTHER, at=AT + timedelta(seconds=1))
    proposal = _proposal()
    decisions = decide_writes(
        (proposal, proposal.model_copy(update={"evidence_ids": (OTHER,)})),
        episode=episode,
        evidence=(SOURCE, later),
        existing={},
        user_id=USER,
        model_trust="internal",
    )
    assert [(decision.tier, decision.proposal.evidence_ids) for decision in decisions] == [
        ("confirmed", (OTHER,))
    ]


def test_writer_keeps_an_attributed_excerpt_of_its_latest_long_message() -> None:
    long = replace(SOURCE, text="开头" + "<&" * 30_000 + "末尾", role="tool", trust="untrusted")
    rows, retained = _transcript((long,))
    (row,) = rows
    assert row["id"] == str(MESSAGE) and retained == (long,)
    assert row["text"].startswith(f'<external source="message:{MESSAGE}">开头')
    assert row["text"].endswith("末尾</external>")
    assert "[message truncated]" in row["text"]
    assert len(json.dumps(rows, ensure_ascii=False).encode()) <= 24_002


async def test_writer_limits_recall_and_sends_only_same_scope_comparisons() -> None:
    episode = replace(SUMMARY, summary="要" * (MAX_RECALL_TEXT + 1))
    episodes = AsyncMock(spec=EpisodeStore)
    episodes.get.return_value = episode
    episodes.evidence.return_value = (SOURCE,)
    memory = AsyncMock(spec=MemoryStore)
    current = replace(CURRENT, valid_until=AT + timedelta(days=7))
    foreign = replace(current, id=OTHER, scope_id=f"{PERSONAL}/project:other", content="private")
    memory.recall.return_value = [ScoredMemory(item, 1.0, {}) for item in (current, foreign)]
    store = AsyncMock(spec=MemoryWriterStore)
    distill = AsyncMock(return_value=('{"operations":[]}', "internal"))
    writer = MemoryWriter(
        episodes, memory, store, distill, FakeClock(AT), AsyncMock(return_value=None)
    )
    job = Job(
        1,
        "background",
        WRITE_MEMORY,
        USER,
        {"episode_id": str(EPISODE)},
        0,
        AT,
        1,
        10,
        f"{WRITE_MEMORY}:{EPISODE}",
        AT + timedelta(minutes=1),
        None,
        AT,
        None,
    )
    await writer.run(TenantContext(USER), job, EPISODE)
    recall = memory.recall.await_args.args[1]
    assert recall.scopes == (PROJECT,) and len(recall.text) == MAX_RECALL_TEXT
    assert recall.vector_first and recall.descendants is False and recall.touch is False
    payload = json.loads(distill.await_args.args[3])
    assert payload["scope"] == "project" and payload["ended_at"] == AT.isoformat()
    assert payload["messages"][0]["at"] == AT.isoformat()
    assert payload["messages"][0]["trust"] == "trusted"
    (comparison,) = payload["existing"]
    assert comparison["id"] == str(current.id)
    assert comparison["statement_at"] == current.updated_at.isoformat()
    assert comparison["valid_until"] == current.valid_until.isoformat()
    assert comparison["trust"] == current.trust
    memory.recall.return_value = [ScoredMemory(foreign, 1.0, {})]
    await writer.run(TenantContext(USER), job, EPISODE)
    instructions, payload_with_no_matches = distill.await_args.args[2:]
    assert "The only allowed action is add" in instructions
    assert json.loads(payload_with_no_matches)["existing"] == []


def test_expiration_depends_on_type_and_confirmation() -> None:
    expire = _proposal(action="expire", target_id=ITEM, text=None, kind="todo")
    (todo,) = _decide(expire, target=replace(CURRENT, kind="todo"))
    assert todo.disposition == "commit"
    expire_fact = _proposal(action="expire", target_id=ITEM, text=None, kind="fact")
    assert not _decide(expire_fact, target=replace(CURRENT, kind="fact"))
    (dated_fact,) = _decide(expire_fact, target=replace(CURRENT, kind="fact", valid_until=AT))
    assert dated_fact.disposition == "commit"
    (preference,) = _decide(_proposal(action="expire", target_id=ITEM, text=None))
    assert preference.disposition == "ask"

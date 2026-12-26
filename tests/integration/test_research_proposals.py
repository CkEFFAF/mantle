"""Tenant and object guards for all research proposals; no operation is executed."""

from dataclasses import replace

import asyncpg
import pytest
from research_fixtures import IDEA, LATER, ME, NOW, RUN, SCOPE, SECOND, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db
from test_research_boards_store import BASE, BOARD, OTHER
from test_research_boards_store import board_db as board_db

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.database import Database
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_boards import PostgresBoardStore
from mantle.substrate.research_candidates_protocol import (
    WRITE_TOOLS,
    CandidateNotFound,
    InvalidCandidate,
)
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_findings_protocol import Claim, Finding
from mantle.substrate.research_findings_protocol import TestEval as Evaluation
from mantle.substrate.research_proposals import validate_proposal
from mantle.substrate.research_protocol import Idea, Variant
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_protocol import QueueItem

pytestmark = pytest.mark.integration

THEIR_SCOPE = f"user:{THEM.user_id}/project:research"
FIND = Finding(uid(950), SCOPE, "F-01", "result", "Tail metric")
CLAIM = Claim(uid(951), SCOPE, "C-01", "record", "paper", "", "Claim")
ITEM = QueueItem(uid(952), SCOPE, VARIANT, "not executed", "/fixture")
ITEM2 = replace(ITEM, id=uid(953))
FOREIGN_IDEA = Idea(uid(954), OTHER, "elsewhere", "A different project")
FOREIGN = Variant(uid(955), FOREIGN_IDEA.id, "v1", "Foreign")
EVAL = Evaluation(uid(956), VARIANT, RUN, {"rule": "last"})


def _tools() -> dict[str, JsonObject]:
    return {
        "research.idea.create": {"slug": "tail-new", "title": "Extend tail metrics"},
        "research.idea.update": {"idea_id": str(IDEA), "version": 1, "origin": "## 现象"},
        "research.variant.update": {
            "variant_id": str(VARIANT),
            "version": 1,
            "title": "Base",
            "analysis": "站立涨，左右没动",
            "decision": {"do": "retest", "why": "单种子"},
        },
        "research.variant.derive": {
            "idea_id": str(IDEA),
            "parent_id": str(VARIANT),
            "slug": "v2",
            "title": "Next",
            "change_summary": "Adjust",
        },
        "research.finding.add": {
            "kind": "result",
            "title": "Recall",
            "body": "Review",
            "evidence": [{"kind": "variant", "id": str(VARIANT)}, {"kind": "run", "id": str(RUN)}],
        },
        "research.finding.update": {
            "finding_id": str(FIND.id),
            "version": 1,
            "status": "verified",
            "evidence": [{"kind": "run", "id": str(RUN)}],
        },
        "research.claim.update": {
            "claim_id": str(CLAIM.id),
            "version": 1,
            "status": "consistent",
            "note": "Review",
        },
        "research.queue.submit": {"variant_id": str(VARIANT), "reason": "Next"},
        "research.queue.reorder": {"revision": 2, "item_ids": [str(ITEM2.id), str(ITEM.id)]},
        "research.run.stop": {"run_id": str(RUN), "reason": "Check"},
        "research.baseline.register": {
            "method": "Example",
            "source": "reproduced",
            "eval_set": "val",
            "run_id": str(RUN),
            "metrics": {"m": 2000, "loss": 0.3},
        },
        "research.test_eval.request": {
            "variant_id": str(VARIANT),
            "run_id": str(RUN),
            "reason": "Review",
        },
        "research.board.design": {
            "board_id": str(BOARD.id),
            "version": 1,
            "definition": {
                "widgets": [
                    {"type": "tile", "metric": "m", "run": {"run": str(RUN)}},
                    {
                        "type": "line",
                        "metric": "m",
                        "runs": [{"variant": "tail/v1"}, {"baseline": "B-01"}],
                    },
                    {
                        "type": "bars",
                        "metric_prefix": "m",
                        "keys": ["1", "2"],
                        "runs": [{"run": str(SECOND)}],
                    },
                    {"type": "table", "metrics": ["m"], "rows": [{"variant": "tail/v1"}]},
                ]
            },
        },
        "research.snapshot.create": {
            "kind": "table",
            "spec": {
                "rows": [
                    {"kind": "run", "id": str(RUN), "label": "R"},
                    {"kind": "baseline", "id": str(BASE), "label": "B"},
                    {"kind": "variant", "id": str(VARIANT), "label": "V"},
                ],
                "metrics": [{"key": "m", "label": "Accuracy"}],
            },
        },
        "research.doc.draft": {
            "kind": "domain",
            "name": "3DSSG",
            "summary": "数据集划分",
            "text": "# 3DSSG",
        },
    }


@pytest.fixture
async def db(board_db: Database) -> Database:
    for owner, scope in ((ME, SCOPE), (ME, OTHER), (THEM, THEIR_SCOPE)):
        async with board_db.tenant_transaction(owner) as conn:
            await conn.execute(
                "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) VALUES ($1,'user',$2,'project')",
                scope,
                owner.user_id,
            )
    archive = PostgresResearchStore(board_db)
    await archive.save_idea(ME, FOREIGN_IDEA, NOW)
    await archive.save_variant(ME, FOREIGN, NOW)
    findings = PostgresFindingStore(board_db)
    await findings.save_finding(ME, FIND, NOW)
    await findings.save_claim(ME, CLAIM, NOW)
    await PostgresBoardStore(board_db).save_board(ME, BOARD, NOW)
    for item in (ITEM, ITEM2):
        await PostgresQueueStore(board_db).submit(ME, item, NOW)
    return board_db


async def _validate(
    db: Database, name: str, args: JsonObject, *, ctx: TenantContext = ME, scope: str = SCOPE
) -> None:
    async with db.tenant_transaction(ctx) as conn:
        await validate_proposal(conn, ctx, scope, "research." + name, args)


async def test_every_tool_only_validate_without_applying_operations(db: Database) -> None:
    tools = _tools()
    assert set(tools) == WRITE_TOOLS
    async with db.tenant_transaction(ME) as conn:
        for tool, args in tools.items():
            await validate_proposal(conn, ME, SCOPE, tool, args)
        # A Bot's suggestion is not a test-evaluation request or a queue command.
        assert not await conn.fetchval(
            "SELECT 1 FROM public.research_test_evals WHERE owner_id=$1", ME.user_id
        )
        assert not await conn.fetchval(
            "SELECT 1 FROM public.research_stop_requests WHERE owner_id=$1", ME.user_id
        )
        assert not await conn.fetchval(
            "SELECT 1 FROM public.research_candidates WHERE owner_id=$1", ME.user_id
        )
    assert (await PostgresQueueStore(db).queue(ME, SCOPE)).revision == 2
    assert (await PostgresBoardStore(db).get_board(ME, BOARD.id)).version == 1
    assert (await PostgresFindingStore(db).get_finding(ME, FIND.id)).version == 1


async def test_every_referenced_object_requires_owner_and_identical_project(db: Database) -> None:
    for tool, args in _tools().items():
        short = tool.removeprefix("research.")
        with pytest.raises(CandidateNotFound):
            await _validate(db, short, args, ctx=THEM)
        if short not in ("idea.create", "doc.draft"):  # These refer to nothing that exists.
            for owner, scope in ((ME, OTHER), (THEM, THEIR_SCOPE)):
                with pytest.raises(CandidateNotFound):
                    await _validate(db, short, args, ctx=owner, scope=scope)
    bad_targets: list[tuple[str, JsonObject]] = [
        ("variant.derive", {"parent_id": str(FOREIGN.id)}),
        ("variant.derive", {"idea_id": str(FOREIGN_IDEA.id)}),
        ("finding.update", {"evidence": [{"kind": "variant", "id": str(FOREIGN.id)}]}),
        (
            "finding.add",
            {
                "evidence": [
                    {"kind": "run", "id": str(RUN)},
                    {"kind": "variant", "id": str(FOREIGN.id)},
                ]
            },
        ),
        ("test_eval.request", {"variant_id": str(FOREIGN.id)}),
        ("queue.reorder", {"item_ids": [str(ITEM.id), str(uid(999))]}),
    ]
    for name, changes in bad_targets:
        with pytest.raises(CandidateNotFound):
            await _validate(db, name, {**_tools()["research." + name], **changes})


async def test_a_draft_can_only_revise_a_document_of_its_project(db: Database) -> None:
    entry, doc = uid(960), uid(961)
    async with db.tenant_transaction(ME) as conn:
        await conn.execute(
            """INSERT INTO public.library_items(id,owner_kind,owner_id,scope_id,name,kind,
                tags,provenance,trust,version,created_at,updated_at)
            VALUES ($1,'user',$2,$3,'脉络.md','folder','{}','{"source":"test"}','untrusted',1,$4,$4)""",
            entry,
            ME.user_id,
            SCOPE,
            NOW,
        )
        await conn.execute(
            """INSERT INTO public.research_docs(owner_kind,owner_id,id,scope_id,entry_id,code,kind,
                revised_at,created_at) VALUES ('user',$1,$2,$3,$4,'D-02','domain',$5,$5)""",
            ME.user_id,
            doc,
            SCOPE,
            entry,
            NOW,
        )
    draft = _tools()["research.doc.draft"]
    await _validate(db, "doc.draft", {**draft, "updates": "D-02"})
    for args, scope in (({"updates": "D-03"}, SCOPE), ({"updates": "D-02"}, OTHER)):
        with pytest.raises(CandidateNotFound):
            await _validate(db, "doc.draft", {**draft, **args}, scope=scope)
    async with db.tenant_transaction(ME) as conn:
        await conn.execute(
            "UPDATE public.library_items SET deleted_at=$2,trash_root=id WHERE id=$1", entry, NOW
        )
    with pytest.raises(CandidateNotFound):
        await _validate(db, "doc.draft", {**draft, "updates": "D-02"})


async def test_stale_versions_duplicate_slugs_and_ended_runs_cannot_be_proposed(
    db: Database,
) -> None:
    for tool in (
        "claim.update",
        "finding.update",
        "idea.update",
        "variant.update",
        "board.design",
        "queue.reorder",
        "idea.create",
        "variant.derive",
    ):
        args = _tools()["research." + tool]
        if "slug" in args:
            args["slug"] = "tail" if tool == "idea.create" else "v1"
        else:
            args["version" if "version" in args else "revision"] = 9
        with pytest.raises(InvalidCandidate):
            await _validate(db, tool, args)
    async with db.tenant_transaction(ME) as conn:
        await conn.execute(
            "UPDATE public.experiments SET status='finished', finished_at=$3 WHERE owner_id=$1 AND id=$2",
            ME.user_id,
            RUN,
            LATER,
        )
    with pytest.raises(InvalidCandidate):
        await _validate(db, "run.stop", _tools()["research.run.stop"])


async def test_first_variants_new_boards_and_texts_need_less(db: Database) -> None:
    derive = {k: v for k, v in _tools()["research.variant.derive"].items() if k != "parent_id"}
    await _validate(db, "variant.derive", derive)
    with pytest.raises(CandidateNotFound):
        await _validate(db, "variant.derive", {**derive, "idea_id": str(FOREIGN_IDEA.id)})
    texts: JsonObject = {"finding_id": str(FIND.id), "version": 1, "body": "Rewritten"}
    await _validate(db, "finding.update", texts)
    with pytest.raises(InvalidCandidate):
        await _validate(db, "finding.update", {**texts, "version": 2})
    query: JsonObject = {"widgets": [{"type": "query", "title": "All", "metrics": ["m"]}]}
    await _validate(db, "board.design", {"name": "对比", "definition": query})
    with pytest.raises(InvalidCandidate):
        await _validate(db, "board.design", {"name": " ", "definition": query})


async def test_names_nested_references_and_metric_keys_are_checked(db: Database) -> None:
    board = _tools()["research.board.design"]
    invalid_refs: list[JsonObject] = [
        {"variant": "elsewhere/v1"},
        {"baseline": "B-99"},
        {"run": str(uid(999))},
    ]
    for ref in invalid_refs:
        board["definition"] = {
            "widgets": [{"type": "table", "metrics": ["m"], "rows": [{"run": str(RUN)}, ref]}]
        }
        with pytest.raises(CandidateNotFound):
            await _validate(db, "board.design", board)
    board["definition"] = {
        "widgets": [
            {"type": "tile", "metric": "m", "run": {"variant": "tail/v1", "baseline": "B-01"}}
        ]
    }
    with pytest.raises(InvalidCandidate):
        await _validate(db, "board.design", board)
    for kind in ("run", "variant", "baseline"):
        args: JsonObject = {
            "kind": "table",
            "spec": {
                "rows": [{"kind": kind, "label": "row", "id": str(FOREIGN.id)}],
                "metrics": [{"key": "m", "label": "M"}],
            },
        }
        with pytest.raises(CandidateNotFound):
            await _validate(db, "snapshot.create", args)
    for keys in (["1", "1"], ["m!"], [str(i) for i in range(9)]):
        with pytest.raises(InvalidCandidate):
            await _validate(
                db,
                "snapshot.create",
                {
                    "kind": "figure",
                    "spec": {
                        "rows": [{"kind": "run", "label": "row", "id": str(RUN)}],
                        "metrics": [{"key": k, "label": "Metric"} for k in keys],
                    },
                },
            )


async def test_reproduced_values_require_actual_metrics_and_completed_live_evaluation(
    db: Database,
) -> None:
    base = _tools()["research.baseline.register"]
    invalid_metrics: list[JsonObject] = [{"m": 1}, {"unknown": 42}]
    for metrics in invalid_metrics:
        with pytest.raises(InvalidCandidate):
            await _validate(db, "baseline.register", {**base, "metrics": metrics})
    findings = PostgresFindingStore(db)
    evaluation = await findings.request_test_eval(ME, EVAL, NOW)
    with pytest.raises(InvalidCandidate):
        await _validate(db, "test_eval.request", _tools()["research.test_eval.request"])
    base.update(eval_set="test", test_eval_id=str(EVAL.id), metrics={"f1": 0.7})
    with pytest.raises(InvalidCandidate):
        await _validate(db, "baseline.register", base)
    done = await findings.save_test_eval(
        ME,
        replace(evaluation, state="done", decided_at=NOW, executed_at=LATER, metrics={"f1": 0.7}),
        expected=1,
    )
    await _validate(db, "baseline.register", base)
    with pytest.raises(CandidateNotFound):
        await _validate(db, "baseline.register", {**base, "run_id": str(SECOND)})
    with pytest.raises(InvalidCandidate):
        await _validate(db, "baseline.register", {**base, "metrics": {"f1": 0.8}})
    await findings.request_test_eval(
        ME, replace(EVAL, id=uid(965), supersede_reason="new checkpoint"), LATER, supersede=done.id
    )
    with pytest.raises(InvalidCandidate):
        await _validate(db, "baseline.register", base)


async def test_locks_hold_until_the_caller_finishes_the_candidate_transaction(db: Database) -> None:
    async with db.tenant_transaction(ME) as conn:
        await validate_proposal(
            conn, ME, SCOPE, "research.finding.update", _tools()["research.finding.update"]
        )
        with pytest.raises(asyncpg.LockNotAvailableError):
            async with db.tenant_transaction(ME) as concurrent:
                await concurrent.fetchrow(
                    "SELECT id FROM public.research_findings WHERE owner_id=$1 AND id=$2 FOR UPDATE NOWAIT",
                    ME.user_id,
                    FIND.id,
                )


async def test_invalid_arguments_raise_only_generic_candidate_errors(db: Database) -> None:
    # Defense in depth if an internal callback ever bypasses its schema validator.
    malformed: list[tuple[str, JsonObject]] = [
        ("idea.create", {"slug": "private-input\x00"}),
        ("idea.create", {"slug": "private-input\ud800"}),
        ("run.stop", {"run_id": "private-input"}),
        ("finding.add", {"evidence": [{"kind": "run", "id": "private-input"}]}),
        ("queue.reorder", {"revision": 2, "item_ids": [{}, []]}),
        (
            "board.design",
            {
                "board_id": str(BOARD.id),
                "version": 1,
                "definition": {
                    "widgets": [
                        {"type": "line", "runs": [{"variant": "private-input\x00"}], "metric": "m"}
                    ]
                },
            },
        ),
        ("snapshot.create", {"spec": {"rows": [{"kind": "run", "id": "private-input"}]}}),
        (
            "baseline.register",
            {
                "source": "reproduced",
                "run_id": str(RUN),
                "eval_set": "val",
                "metrics": {"private-input\x00": 1},
            },
        ),
    ]
    for name, args in malformed:
        with pytest.raises(InvalidCandidate) as error:
            await _validate(db, name, args)
        assert "private-input" not in str(error.value)
    for tool in WRITE_TOOLS:
        with pytest.raises(InvalidCandidate):
            await _validate(db, tool.removeprefix("research."), {})

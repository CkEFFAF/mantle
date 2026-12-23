"""Report replay, bounded source projection, draft isolation and transactional invalidations."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import timedelta
from itertools import count
from unittest.mock import AsyncMock

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import LATER, ME, NOW, RUN, SCOPE, SECOND, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import group_db as group_db

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.experiments_protocol import MetricPoint
from mantle.substrate.research_boards import PostgresBoardStore
from mantle.substrate.research_boards_protocol import Snapshot
from mantle.substrate.research_events import PostgresEventStore
from mantle.substrate.research_events_protocol import Event
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_findings_protocol import Baseline, Claim, Finding
from mantle.substrate.research_queue import PostgresQueueStore
from mantle.substrate.research_queue_protocol import QueueItem
from mantle.substrate.research_reports import PostgresReportStore, PostgresReportWork
from mantle.substrate.research_reports_fakes import InMemoryReportStore
from mantle.substrate.research_reports_protocol import (
    DraftRef,
    InvalidReport,
    Report,
    ReportMaterial,
    ReportNotFound,
    ReportStore,
)
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo

DOC = uid(191)
SNAP = Snapshot(uid(192), SCOPE, "T-01", "table", {"rows": []}, (), "d" * 64)
FIND = Finding(uid(193), SCOPE, "F-03", "problem", "Tail loss")
CLAIM = Claim(uid(194), SCOPE, "C-02", "record", "paper", "", "Baseline")
REPORT = Report(uid(195), SCOPE, NOW, LATER, 2, "Private weekly summary", (FIND.id,), LATER)
OTHER = SCOPE + "-other"
TABLE_REF = DraftRef("snapshot", SNAP.id)
FINDING_REF = DraftRef("finding", FIND.id)
TARGETS = {
    ("table", SNAP.code): TABLE_REF,
    ("finding", FIND.code): FINDING_REF,
    ("claim", CLAIM.code): DraftRef("claim", CLAIM.id),
    ("variant", "tail/v1"): DraftRef("variant", VARIANT),
}


@pytest.fixture
async def report_db(
    research_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    owner = ME.user_id
    try:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            conn.execute("UPDATE auth.users SET time_zone='Asia/Shanghai' WHERE id=%s", (owner,))
            for scope in (SCOPE, OTHER):
                conn.execute(
                    "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) VALUES (%s,'user',%s,'project')",
                    (scope, owner),
                )
            conn.execute(
                """INSERT INTO public.blobs(owner_kind,owner_id,sha256,size,media_type,storage_key,refcount,created_at)
                 VALUES ('user',%s,%s,1,'text/plain','synthetic',1,%s)""",
                (owner, "a" * 64, NOW),
            )
            conn.execute(
                """INSERT INTO public.library_items(owner_kind,owner_id,id,scope_id,name,kind,current_version_id,
                          tags,trust,provenance,version,created_at,updated_at)
                 VALUES ('user',%s,%s,%s,'Draft','file',%s,'{}','internal','{}',1,%s,%s)""",
                (owner, DOC, SCOPE, uid(196), NOW, NOW),
            )
            conn.execute(
                """INSERT INTO public.file_versions(owner_kind,owner_id,item_id,id,blob_sha256,author,message,created_at)
                 VALUES ('user',%s,%s,%s,%s,'{}','synthetic',%s)""",
                (owner, DOC, uid(196), "a" * 64, NOW),
            )
            conn.execute(
                """INSERT INTO public.documents(owner_kind,owner_id,id,library_item_id,format,ydoc_state,state_vector,
                         seq,compacted,snapshot_seq,snapshot_version_id,updated_at)
                 VALUES ('user',%s,%s,%s,'markdown',%s,%s,0,0,0,%s,%s)""",
                (owner, DOC, DOC, b"ab", b"c", uid(196), NOW),
            )
        await PostgresBoardStore(research_db).save_snapshot(ME, SNAP, NOW)
        store = PostgresFindingStore(research_db)
        await store.save_finding(ME, FIND, NOW)
        await store.save_claim(ME, CLAIM, NOW)
        yield research_db
    finally:
        with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
            for stmt in (
                "DELETE FROM public.research_reports WHERE owner_id=%s",
                "DELETE FROM public.research_links WHERE owner_id=%s",
                "DELETE FROM public.research_snapshots WHERE owner_id=%s",
                "DELETE FROM public.library_items WHERE owner_id=%s",
                "DELETE FROM public.blobs WHERE owner_id=%s",
            ):
                conn.execute(stmt, (owner,))


def _store(db: Database) -> PostgresReportStore:
    counter = count(300)
    return PostgresReportStore(
        db, PostgresEventLog(db, FakeClock(SystemClock().now())), lambda: uid(next(counter))
    )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> ReportStore:
    if request.param == "postgres":
        return _store(request.getfixturevalue("report_db"))
    fake = InMemoryReportStore()
    fake.zones[ME.user_id] = "Asia/Shanghai"
    fake.documents.add((ME.user_id, SCOPE, DOC))
    for (kind, code), ref in TARGETS.items():
        fake.targets[(ME.user_id, SCOPE, kind, code)] = ref
    fake.materials[(ME.user_id, SCOPE, NOW, LATER)] = ReportMaterial(
        findings=({"id": str(FIND.id)},)
    )
    return fake


async def test_replay_and_strictly_newer_manual_refresh_preserve_identity(
    store: ReportStore,
) -> None:
    first, second = await asyncio.gather(
        store.save_report(ME, REPORT), store.save_report(ME, replace(REPORT, id=uid(199)))
    )
    assert first == second
    refresh = replace(
        REPORT,
        id=uid(200),
        created_at=LATER + timedelta(minutes=1),
        body="Adjusted",
        sources=(CLAIM.id,),
    )
    assert await store.save_report(ME, refresh) == first
    saved = await store.save_report(ME, refresh, replace_existing=True)
    assert saved == replace(refresh, id=first.id)
    assert await store.save_report(ME, REPORT, replace_existing=True) == saved
    assert await store.reports(ME, SCOPE, NOW) == [saved]
    assert await store.reports(ME, SCOPE, LATER) == []
    assert await store.reports(ME, OTHER) == []
    with pytest.raises(InvalidReport):
        await store.save_report(ME, replace(REPORT, body=""))
    with pytest.raises(InvalidReport):
        await store.material(ME, SCOPE, NOW, NOW)


async def test_owner_and_project_isolated_for_each_method(store: ReportStore) -> None:
    assert await store.timezone(ME) == "Asia/Shanghai"
    assert await store.timezone(THEM) == "UTC"
    await store.save_report(ME, REPORT)
    assert await store.reports(THEM, SCOPE) == []
    with pytest.raises(ReportNotFound):
        await store.save_report(THEM, REPORT)
    assert (await store.material(ME, SCOPE, NOW, LATER)).findings[0]["id"] == str(FIND.id)
    await store.set_refs(ME, SCOPE, DOC, (TABLE_REF,), NOW)
    for ctx, scope in ((THEM, SCOPE), (ME, OTHER)):
        assert await store.material(ctx, scope, NOW, LATER) == ReportMaterial()
        assert await store.resolve_ref(ctx, scope, "finding", FIND.code) is None
        with pytest.raises(ReportNotFound):
            await store.set_refs(ctx, scope, DOC, (TABLE_REF,), NOW)
        with pytest.raises(ReportNotFound):
            await store.draft_refs(ctx, scope, DOC)
        assert await store.embedded_snapshots(ctx, scope) == []
        assert not await store.mark_stale(ctx, scope, SNAP.id, NOW)
    assert await store.draft_refs(ME, SCOPE, DOC) == (TABLE_REF,)


async def test_draft_replacement_is_atomic_and_stale_once(store: ReportStore) -> None:
    for (kind, code), ref in TARGETS.items():
        assert await store.resolve_ref(ME, SCOPE, kind, code) == ref
    assert await store.resolve_ref(ME, SCOPE, "figure", SNAP.code) is None
    assert not await store.mark_stale(ME, SCOPE, SNAP.id, NOW)
    await store.set_refs(ME, SCOPE, DOC, (TABLE_REF, FINDING_REF, TABLE_REF), NOW)
    with pytest.raises(ReportNotFound):
        await store.set_refs(ME, SCOPE, DOC, (DraftRef("finding", CLAIM.id),), NOW)
    assert await store.draft_refs(ME, SCOPE, DOC) == (FINDING_REF, TABLE_REF)
    assert await store.embedded_snapshots(ME, SCOPE) == [SNAP.id]
    assert sorted(
        await asyncio.gather(*(store.mark_stale(ME, SCOPE, SNAP.id, NOW) for _ in range(2)))
    ) == [False, True]
    assert await store.embedded_snapshots(ME, SCOPE) == []
    await store.set_refs(ME, SCOPE, DOC, (), LATER)
    assert await store.draft_refs(ME, SCOPE, DOC) == ()


@pytest.mark.integration
async def test_report_inputs_have_closed_open_interval_and_exclude_private_fields(
    report_db: Database,
) -> None:
    store = _store(report_db)
    events = PostgresEventStore(report_db)
    for i, at in enumerate((NOW - timedelta(seconds=1), NOW, LATER)):
        await events.add(
            ME,
            Event(
                uid(220 + i),
                SCOPE,
                "exp.run.stage",
                "sdk",
                RUN,
                seq=i + 1,
                payload={"note": "private"},
            ),
            at,
        )
    await PostgresFindingStore(report_db).save_baseline(
        ME,
        Baseline(
            uid(225),
            SCOPE,
            "B-01",
            "Base",
            "reported",
            "fold",
            "val",
            metrics={"m": 3},
            citation="Paper",
        ),
        NOW,
    )
    await PostgresQueueStore(report_db).submit(
        ME, QueueItem(uid(226), SCOPE, VARIANT, "private", "/private"), NOW
    )
    runs = PostgresRunInfoStore(report_db)
    await runs.save(ME, RunInfo(RUN, VARIANT), NOW)
    await runs.save(ME, RunInfo(SECOND, VARIANT, end_reason="failed"), NOW)
    await PostgresExperimentStore(report_db).log(
        ME, RUN, [MetricPoint("m", 2, 3.0, NOW), MetricPoint("m", 4, 5.0, LATER)], NOW
    )
    async with report_db.tenant_transaction(ME) as conn:
        await conn.execute(
            "UPDATE public.experiments SET status='failed',finished_at=$2 WHERE id=$1", SECOND, NOW
        )
        await conn.execute(
            """INSERT INTO public.research_links(owner_kind,owner_id,id,src_kind,src_id,dst_kind,dst_id,rel,origin,created_at)
                             VALUES ('user',$1,$2,'finding',$3,'run',$4,'evidence','field',$5)""",
            ME.user_id,
            uid(227),
            FIND.id,
            SECOND,
            NOW,
        )
    data = await store.material(ME, SCOPE, NOW, LATER)
    assert data.events == ({"id": str(uid(221)), "run_id": str(RUN), "kind": "exp.run.stage"},)
    assert data.findings == data.open_findings
    assert data.claims[0]["code"] == CLAIM.code and data.baselines[0]["method"] == "Base"
    assert data.ended[0]["end_reason"] == "failed" and data.ended[0]["findings"] == [FIND.code]
    assert data.running[0]["step"] == 2 and data.running[0]["variant"] == "tail/v1"
    assert data.queued[0]["variant_id"] == str(VARIANT)
    assert "private" not in repr(data)


@pytest.mark.integration
async def test_active_project_discovery_and_deleted_document_filter(report_db: Database) -> None:
    work = PostgresReportWork(report_db)
    own = [p for p in await work.projects() if p[0] == ME.user_id]
    assert own == [(ME.user_id, SCOPE, "Asia/Shanghai")]
    assert not any(p[0] == ME.user_id for p in await work.projects(after=(ME.user_id, SCOPE)))
    store = _store(report_db)
    await store.set_refs(ME, SCOPE, DOC, (TABLE_REF,), NOW)
    async with report_db.tenant_transaction(ME) as conn:
        assert not await conn.fetch("SELECT * FROM admin.research_report_projects(NULL,NULL,100)")
        await conn.execute(
            "UPDATE public.library_items SET deleted_at=$2,trash_root=id WHERE id=$1", DOC, LATER
        )
        await conn.execute("UPDATE public.scopes SET status='archived' WHERE id=$1", SCOPE)
    assert not any(p[0] == ME.user_id for p in await work.projects())
    assert not await store.embedded_snapshots(ME, SCOPE)
    with pytest.raises(ReportNotFound):
        await store.set_refs(ME, SCOPE, DOC, (), LATER)


@pytest.mark.integration
async def test_outbox_is_atomic_and_identifier_only(report_db: Database) -> None:
    log = AsyncMock(spec=PostgresEventLog)
    log.append.side_effect = RuntimeError("outbox unavailable")
    broken = PostgresReportStore(report_db, log, lambda: uid(230))
    store = _store(report_db)
    await store.set_refs(ME, SCOPE, DOC, (TABLE_REF,), NOW)
    with pytest.raises(RuntimeError):
        await broken.save_report(ME, REPORT)
    with pytest.raises(RuntimeError):
        await broken.mark_stale(ME, SCOPE, SNAP.id, NOW)
    assert await store.reports(ME, SCOPE) == []
    assert await store.embedded_snapshots(ME, SCOPE) == [SNAP.id]
    for _ in range(2):
        await store.save_report(ME, REPORT)
        await store.mark_stale(ME, SCOPE, SNAP.id, NOW)
    events = PostgresEventLog(report_db, FakeClock(SystemClock().now()))
    assert [(e.type, e.payload) for e in await events.list(ME, scope_id=SCOPE)] == [
        ("research.report.ready", {"id": str(REPORT.id)}),
        ("research.snapshot.stale", {"id": str(SNAP.id)}),
    ]


@pytest.mark.integration
async def test_latest_snapshot_lookup_does_not_rewrite_pinned_embeds(report_db: Database) -> None:
    store = _store(report_db)
    await store.set_refs(ME, SCOPE, DOC, (TABLE_REF,), NOW)
    next_snapshot = replace(SNAP, id=uid(260), input_hash="b" * 64)
    await PostgresBoardStore(report_db).save_snapshot(ME, next_snapshot, LATER, previous_id=SNAP.id)
    assert await store.resolve_ref(ME, SCOPE, "table", SNAP.code) == DraftRef(
        "snapshot", next_snapshot.id
    )
    # A report and draft must keep the exact revision the user reviewed.
    assert await store.draft_refs(ME, SCOPE, DOC) == (TABLE_REF,)
    assert await store.embedded_snapshots(ME, SCOPE) == [SNAP.id]
    foreign = replace(FIND, id=uid(261), scope_id=OTHER)
    await PostgresFindingStore(report_db).save_finding(ME, foreign, NOW)
    assert await store.resolve_ref(ME, SCOPE, "finding", FIND.code) == FINDING_REF
    with pytest.raises(ReportNotFound):
        await store.set_refs(ME, SCOPE, DOC, (DraftRef("finding", foreign.id),), LATER)
    assert await store.draft_refs(ME, SCOPE, DOC) == (TABLE_REF,)

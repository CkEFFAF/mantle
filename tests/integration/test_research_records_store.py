"""Experiment record ownership, compare-and-swap and deployment from 0078."""

import asyncio
import json
from dataclasses import replace
from datetime import timedelta

import asyncpg
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls
from isolated_postgres import isolated_database
from test_group_store import group_db as group_db
from test_research_store import ME, NOW, SCOPE, THEM, uid
from test_research_store import archive_db as archive_db

from mantle.substrate.database import Database
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_fakes import InMemoryResearchStore
from mantle.substrate.research_protocol import Idea, Variant
from mantle.substrate.research_records import PostgresExpRecordStore
from mantle.substrate.research_records_fakes import InMemoryExpRecordStore
from mantle.substrate.research_records_protocol import (
    ExpRecord,
    ExpRecordConflict,
    ExpRecordNotFound,
    ExpRecordStore,
    InvalidExpRecord,
    Scoring,
)

IDEA, VARIANT, ANOTHER, FOREIGN = (uid(i) for i in range(601, 605))
OTHER = SCOPE + "-other"
CLOSED = SCOPE + "-closed"
THEIRS = f"user:{THEM.user_id}/project:study"
PROJECT = ExpRecord(SCOPE, "project", None, {"params": ["seed"]})
OVERRIDE = ExpRecord(SCOPE, "idea", IDEA, {"eval_set": "val"})
CHILD = ExpRecord(
    SCOPE,
    "variant",
    VARIANT,
    {"metrics": [{"key": "val/loss"}]},
    True,
    notes={"rationale": "first"},
)
LATER = NOW + timedelta(seconds=1)


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def backend(request: pytest.FixtureRequest) -> Database | None:
    if request.param == "postgres":
        return request.getfixturevalue("archive_db")
    return None


async def _seed(db: Database | None) -> ExpRecordStore:
    if db is not None:
        for ctx, scopes in ((ME, [SCOPE, OTHER, CLOSED]), (THEM, [THEIRS])):
            async with db.tenant_transaction(ctx) as conn:
                for scope in scopes:
                    await conn.execute(
                        """INSERT INTO public.scopes(id,owner_kind,owner_id,kind,status)
                           VALUES ($1,'user',$2,'project',$3)""",
                        scope,
                        ctx.user_id,
                        "archived" if scope == CLOSED else "active",
                    )
    archive = PostgresResearchStore(db) if db else InMemoryResearchStore()
    await archive.save_idea(ME, Idea(IDEA, SCOPE, "sample", "Sample"), NOW)
    await archive.save_idea(ME, Idea(ANOTHER, OTHER, "other", "Other"), NOW)
    await archive.save_idea(THEM, Idea(FOREIGN, THEIRS, "other", "Other"), NOW)
    await archive.save_variant(ME, Variant(VARIANT, IDEA, "model", "Model"), NOW)
    if db is None:
        return InMemoryExpRecordStore(archive, {SCOPE, OTHER, THEIRS})
    return PostgresExpRecordStore(db)


@pytest.fixture
async def records(backend: Database | None) -> ExpRecordStore:
    return await _seed(backend)


async def test_versions_notes_and_batch_read(records: ExpRecordStore) -> None:
    assert await records.get(ME, SCOPE, "project", None) is None
    project = await records.save(ME, PROJECT, NOW)
    idea = await records.save(ME, OVERRIDE, NOW)
    variant = await records.save(ME, CHILD, NOW)
    assert await records.get(ME, SCOPE, "project", None) == project
    assert await records.get(ME, SCOPE, "idea", IDEA) == idea
    assert await records.get(ME, SCOPE, "variant", VARIANT) == variant
    with pytest.raises(ExpRecordConflict) as duplicate:
        await records.save(ME, CHILD, LATER)
    assert duplicate.value.current == 1
    changed = replace(CHILD, spec={"params": ["lr"]}, notes={"analysis": "updated"})
    saved = await records.save(ME, changed, LATER, expected=1)
    assert saved == replace(changed, updated_at=LATER, version=2)
    assert await records.get(ME, SCOPE, "variant", VARIANT) == saved
    with pytest.raises(ExpRecordConflict) as stale:
        await records.save(ME, CHILD, LATER, expected=1)
    assert stale.value.current == 2
    assert await records.many(ME, SCOPE, [IDEA, VARIANT, VARIANT, ANOTHER]) == [idea, saved]
    assert await records.many(ME, SCOPE, []) == []


async def test_owner_and_project_are_checked_for_each_subject(records: ExpRecordStore) -> None:
    for record in (PROJECT, OVERRIDE, CHILD):
        await records.save(ME, record, NOW)
        with pytest.raises(ExpRecordNotFound):
            await records.get(THEM, SCOPE, record.subject, record.subject_id)
        for expected in (None, 1):
            with pytest.raises(ExpRecordNotFound):
                await records.save(THEM, record, LATER, expected=expected)
    assert not await records.many(THEM, SCOPE, [IDEA, VARIANT])
    assert not await records.many(ME, OTHER, [IDEA, VARIANT])
    for wrong in (
        replace(PROJECT, scope_id=CLOSED),
        replace(PROJECT, scope_id=SCOPE + "-missing"),
        replace(OVERRIDE, scope_id=OTHER),
        replace(CHILD, scope_id=OTHER),
        replace(OVERRIDE, subject_id=FOREIGN),
        replace(OVERRIDE, subject_id=VARIANT),
        replace(CHILD, subject_id=IDEA),
    ):
        with pytest.raises(ExpRecordNotFound):
            await records.get(ME, wrong.scope_id, wrong.subject, wrong.subject_id)
        for expected in (None, 1):
            with pytest.raises(ExpRecordNotFound):
                await records.save(ME, wrong, NOW, expected=expected)
    assert await records.get(ME, SCOPE, "variant", VARIANT) == replace(CHILD, updated_at=NOW)


async def test_invalid_subject_and_oversize_notes_are_not_persisted(
    records: ExpRecordStore,
) -> None:
    for invalid in (
        replace(PROJECT, subject_id=IDEA),
        replace(CHILD, subject_id=None),
        replace(CHILD, notes={"analysis": "字" * 4000, "rationale": "字" * 2000}),
    ):
        with pytest.raises(InvalidExpRecord):
            await records.save(ME, invalid, NOW)
    assert await records.get(ME, SCOPE, "project", None) is None
    assert await records.get(ME, SCOPE, "variant", VARIANT) is None


async def test_only_one_concurrent_writer_at_each_version(records: ExpRecordStore) -> None:
    for expected, version in ((None, 1), (1, 2)):
        results = await asyncio.gather(
            *(records.save(ME, CHILD, NOW, expected=expected) for _ in range(2)),
            return_exceptions=True,
        )
        assert [r.version for r in results if isinstance(r, ExpRecord)] == [version]
        assert [r.current for r in results if isinstance(r, ExpRecordConflict)] == [version]


@pytest.mark.integration
async def test_sql_rejects_inconsistent_keys_and_cascades(archive_db: Database) -> None:
    records = await _seed(archive_db)
    for record in (PROJECT, OVERRIDE, CHILD):
        await records.save(ME, record, NOW)
    for scope, idea in ((OTHER, IDEA), (OTHER, ANOTHER), (THEIRS, FOREIGN)):
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            async with archive_db.tenant_transaction(ME) as conn:
                await conn.execute(
                    """UPDATE public.research_records SET scope_id=$1,idea_id=$2
                       WHERE subject='variant' AND owner_id=$3""",
                    scope,
                    idea,
                    ME.user_id,
                )
    with pytest.raises(asyncpg.CheckViolationError):
        async with archive_db.tenant_transaction(ME) as conn:
            await conn.execute(
                """UPDATE public.research_records SET subject_key=$1
                   WHERE subject='variant' AND owner_id=$2""",
                str(IDEA),
                ME.user_id,
            )
    async with archive_db.tenant_transaction(ME) as conn:
        await conn.execute("DELETE FROM public.research_variants WHERE id=$1", VARIANT)
        assert await conn.fetchval("SELECT count(*) FROM public.research_records") == 2
        await conn.execute("DELETE FROM public.research_ideas WHERE id=$1", IDEA)
        assert await conn.fetchval("SELECT count(*) FROM public.research_records") == 1
        await conn.execute("DELETE FROM public.scopes WHERE id=$1", SCOPE)
        assert await conn.fetchval("SELECT count(*) FROM public.research_records") == 0


@pytest.mark.integration
def test_upgrade_rejects_orphans_then_backfills_all_owners_and_downgrades(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0078")
        with psycopg.connect(db.admin) as conn:
            for ctx, scope in ((ME, SCOPE), (THEM, THEIRS)):
                owner = ctx.user_id
                conn.execute(
                    """INSERT INTO public.scopes(id,owner_kind,owner_id,kind)
                       VALUES(%s,'user',%s,'project')""",
                    (scope, owner),
                )
                conn.execute(
                    """INSERT INTO public.research_ideas
                       (owner_kind,owner_id,id,scope_id,slug,title,status,created_at,updated_at)
                       VALUES('user',%s,%s,%s,'sample','Sample','idea',%s,%s)""",
                    (owner, IDEA, scope, NOW, NOW),
                )
                conn.execute(
                    """INSERT INTO public.research_variants
                       (owner_kind,owner_id,id,idea_id,slug,title,status,created_at,updated_at)
                       VALUES('user',%s,%s,%s,'v1','V1','idea',%s,%s)""",
                    (owner, VARIANT, IDEA, NOW, NOW),
                )
                for subject, key in (
                    ("project", "project"),
                    ("idea", str(IDEA)),
                    ("variant", str(VARIANT)),
                ):
                    conn.execute(
                        """INSERT INTO public.research_records
                           (owner_kind,owner_id,scope_id,subject,subject_key,notes,version,updated_at)
                           VALUES('user',%s,%s,%s,%s,'{"analysis":"kept"}',4,%s)""",
                        (owner, scope, subject, key, NOW),
                    )
            conn.execute(
                """INSERT INTO public.research_records
                   (owner_kind,owner_id,scope_id,subject,subject_key,updated_at)
                   VALUES('user',%s,%s,'variant',%s,%s)""",
                (ME.user_id, SCOPE, str(FOREIGN), NOW),
            )
        with pytest.raises(RuntimeError, match="Cannot bind orphan experiment records"):
            command.upgrade(config, "0079")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("SELECT version_num FROM public.alembic_version").fetchone() == (
                "0078",
            )
            assert conn.execute("SELECT count(*) FROM public.research_records").fetchone() == (7,)
            # Repair by providing the missing variant; no record has to be discarded.
            conn.execute(
                """INSERT INTO public.research_variants
                   (owner_kind,owner_id,id,idea_id,slug,title,status,created_at,updated_at)
                   VALUES('user',%s,%s,%s,'v2','V2','idea',%s,%s)""",
                (ME.user_id, FOREIGN, IDEA, NOW, NOW),
            )
        command.upgrade(config, "0079")
        with psycopg.connect(db.admin) as conn:
            for ctx in (ME, THEM):
                rows = conn.execute(
                    """SELECT subject,idea_id,variant_id,notes,version,updated_at
                       FROM public.research_records WHERE owner_id=%s AND version=4
                       ORDER BY subject""",
                    (ctx.user_id,),
                ).fetchall()
                assert rows == [
                    (subject, idea, variant, {"analysis": "kept"}, 4, NOW)
                    for subject, idea, variant in (
                        ("idea", IDEA, None),
                        ("project", None, None),
                        ("variant", IDEA, VARIANT),
                    )
                ]
            assert conn.execute(
                "SELECT idea_id, variant_id FROM public.research_records WHERE version=1"
            ).fetchone() == (IDEA, FOREIGN)
        command.downgrade(config, "0078")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("SELECT count(*) FROM public.research_records").fetchone() == (7,)
            assert conn.execute(
                """SELECT count(*) FROM public.research_records
                   WHERE subject_key=%s AND version=4 AND notes->>'analysis'='kept'""",
                (str(VARIANT),),
            ).fetchone() == (2,)


async def test_one_ranking_per_owner(backend: Database | None) -> None:
    store = await _seed(backend)
    assert await store.scoring(ME) is None
    first = {"order": ["zero-shot", "obj"], "mean": 1.5}
    assert await store.save_scoring(ME, first, NOW) == Scoring(first, 1)
    assert await store.scoring(THEM) is None
    for expected in (None, 7):
        with pytest.raises(ExpRecordConflict) as stale:
            await store.save_scoring(ME, {"order": ["obj"]}, NOW, expected=expected)
        assert stale.value.current == 1
    with pytest.raises(ExpRecordConflict):
        await store.save_scoring(THEM, first, NOW, expected=1)
    for bad in ({}, {"order": []}, {**first, "gate": {"key": "x", "min": 1}}):
        with pytest.raises(InvalidExpRecord):
            await store.save_scoring(ME, bad, NOW, expected=1)
    assert await store.save_scoring(ME, {"order": ["obj"]}, LATER, expected=1) == Scoring(
        {"order": ["obj"]}, 2
    )
    assert await store.scoring(ME) == Scoring({"order": ["obj"]}, 2)
    shares = {"order": ["zero-shot", "obj"], "weights": [70, 30]}
    for weights in ([70], [70, 20], [100, 0], [True, 99], "70", None):
        with pytest.raises(InvalidExpRecord):
            await store.save_scoring(ME, {**shares, "weights": weights}, LATER, expected=2)
    assert await store.save_scoring(ME, shares, LATER, expected=2) == Scoring(shares, 3)
    # As much as the check lets through also fits into the table.
    full = {**shares, "levels": {f"{i:03}" + "长" * 20: "normal" for i in range(98)}}
    assert await store.save_scoring(ME, full, LATER, expected=3) == Scoring(full, 4)


async def test_metric_names_of_every_project(backend: Database | None) -> None:
    store = await _seed(backend)
    assert await store.metric_names(ME) == []
    logged = {ME: ["val/obj_at_1", "val/obj_at_1", "train/loss"], THEM: ["val/secret"]}
    if backend is None:
        assert isinstance(store, InMemoryExpRecordStore)
        store.logged = {ctx.user_id: keys for ctx, keys in logged.items()}
    else:
        for ctx, keys in logged.items():
            async with backend.tenant_transaction(ctx) as conn:
                for key in keys:
                    run = await conn.fetchval(
                        """INSERT INTO public.experiments
                             (id,owner_kind,owner_id,project,name,status,created_at,updated_at,last_seen_at)
                           VALUES (pg_catalog.gen_random_uuid(),'user',$1,'p','n','running',$2,$2,$2)
                           RETURNING id""",
                        ctx.user_id,
                        NOW,
                    )
                    await conn.execute(
                        """INSERT INTO public.experiment_metrics
                             (owner_kind,owner_id,experiment_id,key,step,value,at)
                           VALUES ('user',$1,$2,$3,1,0.5,$4)""",
                        ctx.user_id,
                        run,
                        key,
                        NOW,
                    )
    assert await store.metric_names(ME) == ["train/loss", "val/obj_at_1"]
    assert await store.metric_names(THEM) == ["val/secret"]


@pytest.mark.integration
def test_ranking_moves_up_from_projects_and_back(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    ranks = {"order": ["zero-shot", "obj"], "mean": 1.5}
    gate = {"key": "val/tail", "min": 40}
    specs = {
        SCOPE + "-a": {"primary": "x", "score": {**ranks, "gate": gate}},
        SCOPE + "-b": {"score": ranks},
        SCOPE + "-c": {"score": {"order": ["obj"]}},
        SCOPE + "-d": {"primary": "y"},
    }
    a, b, _, d = specs
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0123")

        def read(query: str) -> dict[str, object]:
            with psycopg.connect(db.admin) as conn:
                return dict(conn.execute(query).fetchall())  # type: ignore[call-overload]

        records = "SELECT scope_id, spec FROM public.research_records"
        with psycopg.connect(db.admin) as conn:
            for n, (scope, spec) in enumerate(specs.items()):
                conn.execute(
                    "INSERT INTO public.scopes(id,owner_kind,owner_id,kind) VALUES(%s,'user',%s,'project')",
                    (scope, ME.user_id),
                )
                conn.execute(
                    """INSERT INTO public.research_records
                       (owner_kind,owner_id,scope_id,subject,subject_key,spec,updated_at)
                       VALUES('user',%s,%s,'project','project',%s,%s)""",
                    (ME.user_id, scope, json.dumps(spec), NOW - timedelta(hours=n)),
                )
        command.upgrade(config, "0124")
        assert read(records) == specs | {a: {"primary": "x", "score": {"gate": gate}}, b: {}}
        assert read("SELECT owner_id, score FROM public.research_scoring") == {ME.user_id: ranks}
        command.downgrade(config, "0123")
        assert read(records) == specs | {d: {"primary": "y", "score": ranks}}

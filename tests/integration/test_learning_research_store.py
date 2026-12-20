"""Learning-only imports: the same ownership and snapshot contract in memory and on PostgreSQL."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from conftest import ROOT, DatabaseUrls, psycopg_url
from isolated_postgres import isolated_database
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.core.tenancy import TenantContext
from mantle.learning.sources import digest
from mantle.substrate.database import Database
from mantle.substrate.learning import PostgresLearningStore
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningConflict,
    LearningNotFound,
    LearningStore,
    Source,
    Space,
)
from mantle.substrate.learning_research import PostgresLearningResearchStore
from mantle.substrate.learning_research_fakes import InMemoryLearningResearchStore
from mantle.substrate.learning_research_protocol import LearningResearchStore, Material, Origin


def uid(i: int) -> UUID:
    return UUID(int=0x01900000_0000_7000_8000_000000000000 + 82_000 + i)


ME, THEM = TenantContext(OWNER), TenantContext(STRANGER)
NOW = datetime(2026, 12, 20, 2, tzinfo=UTC)
PROJECT = f"user:{OWNER}/project:vision"
OTHER = f"user:{OWNER}/project:other"
SPACE = uid(1)
ENTRY = uid(2)
FINDING = Material("finding", uid(3), "已核实的发现", 2, False)
DOC = Material("doc", uid(4), "项目入门", 3, True, uid(5))
TEXT = "研究库的文字。\n  快照。"
BODY = "发现的原文"


@pytest.fixture
async def research_db(
    group_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    url = psycopg_url(migrated_database.admin)
    try:
        with psycopg.connect(url) as conn:
            for scope in (PROJECT, OTHER):
                conn.execute(
                    "INSERT INTO public.scopes(owner_kind,owner_id,id,kind) VALUES('user',%s,%s,'project')",
                    (OWNER, scope),
                )
            for number, code, status in ((3, "F-01", "verified"), (6, "F-02", "open")):
                conn.execute(
                    """
                    INSERT INTO public.research_findings(owner_kind,owner_id,id,scope_id,code,kind,
                        status,title,body,version,created_at,updated_at)
                    VALUES ('user',%s,%s,%s,%s,'result',%s,%s,%s,2,%s,%s)
                    """,
                    (OWNER, uid(number), PROJECT, code, status, FINDING.title, BODY, NOW, NOW),
                )
            conn.execute(
                """
                INSERT INTO public.library_items(owner_kind,owner_id,id,scope_id,name,kind,current_version_id,
                    tags,trust,provenance,version,created_at,updated_at)
                VALUES('user',%s,%s,%s,%s,'file',%s,'{}','untrusted','{}',1,%s,%s)
            """,
                (OWNER, ENTRY, PROJECT, DOC.title, DOC.snapshot_version_id, NOW, NOW),
            )
            for version, content in ((uid(5), TEXT), (uid(7), "快照更新")):
                conn.execute(
                    """
                    INSERT INTO public.blobs(owner_kind,owner_id,sha256,size,media_type,storage_key,
                        refcount,created_at,extracted_text)
                    VALUES('user',%s,%s,10,'text/plain',%s,1,%s,%s)
                    """,
                    (OWNER, digest(content), digest(content), NOW, content),
                )
                conn.execute(
                    """
                    INSERT INTO public.file_versions(owner_kind,owner_id,item_id,id,blob_sha256,
                        author,message,created_at)
                    VALUES('user',%s,%s,%s,%s,'{}','',%s)
                    """,
                    (OWNER, ENTRY, version, digest(content), NOW),
                )
            for number, code, scope, onboarding in (
                (4, "D-01", PROJECT, True),
                (8, "D-02", PROJECT, False),
                (9, "D-03", OTHER, True),
            ):
                conn.execute(
                    """
                    INSERT INTO public.research_docs(owner_kind,owner_id,id,scope_id,entry_id,code,
                        kind,bot_onboarding,revision,summary,revised_at,created_at)
                    VALUES('user',%s,%s,%s,%s,%s,'domain',%s,3,'摘要不能冒充正文',%s,%s)
                    """,
                    (OWNER, uid(number), scope, ENTRY, code, onboarding, NOW, NOW),
                )
        yield group_db
    finally:
        with psycopg.connect(url) as conn:
            conn.execute("DELETE FROM public.learn_sources WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.learn_spaces WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.research_findings WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.library_items WHERE owner_id=%s", (OWNER,))
            conn.execute("DELETE FROM public.blobs WHERE owner_id=%s", (OWNER,))


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def stores(
    request: pytest.FixtureRequest,
) -> tuple[LearningResearchStore, LearningStore, str | None]:
    web: LearningStore
    store: LearningResearchStore
    url = None
    if request.param == "postgres":
        db = request.getfixturevalue("research_db")
        store = PostgresLearningResearchStore(db)
        web = PostgresLearningStore(db)
        url = psycopg_url(request.getfixturevalue("migrated_database").admin)
    else:
        web = InMemoryLearningStore()
        store = InMemoryLearningResearchStore(web)
        store.projects.update({(OWNER, PROJECT), (OWNER, OTHER)})
        store.items[OWNER, PROJECT, "doc", DOC.key] = DOC, TEXT
        store.items[OWNER, PROJECT, "finding", FINDING.key] = FINDING, BODY
    return store, web, url


async def test_project_metadata_and_import_isolation(
    stores: tuple[LearningResearchStore, LearningStore, str | None],
) -> None:
    store, web, _ = stores
    await web.save_space(ME, Space(SPACE, "学习"), NOW)
    assert await store.materials(ME, PROJECT) == [DOC, FINDING]
    assert await store.materials(ME, OTHER) == []
    for attempt in (
        store.materials(THEM, PROJECT),
        store.origins(THEM, SPACE),
        store.import_source(THEM, PROJECT, "finding", FINDING.key, 2, SPACE, uid(10), NOW),
        store.import_source(ME, OTHER, "finding", FINDING.key, 2, SPACE, uid(10), NOW),
        store.import_source(ME, PROJECT, "finding", uid(6), 2, SPACE, uid(10), NOW),
        store.import_source(ME, PROJECT, "finding", FINDING.key, 2, uid(42), uid(10), NOW),
        store.import_source(
            ME, PROJECT, "doc", uid(8), 3, SPACE, uid(10), NOW, snapshot_version_id=uid(5)
        ),
        store.import_source(
            ME, OTHER, "doc", uid(9), 3, SPACE, uid(10), NOW, snapshot_version_id=uid(5)
        ),
    ):
        with pytest.raises(LearningNotFound):
            await attempt
    with pytest.raises(LearningConflict):
        await store.import_source(ME, PROJECT, "finding", FINDING.key, 1, SPACE, uid(10), NOW)
    with pytest.raises(LearningConflict):
        await store.import_source(ME, PROJECT, "doc", DOC.key, 3, SPACE, uid(11), NOW)
    assert await web.sources(ME) == [] and await store.origins(ME, SPACE) == []
    results = await asyncio.gather(
        *[
            store.import_source(ME, PROJECT, "finding", FINDING.key, 2, SPACE, uid(i), NOW)
            for i in (11, 12)
        ],
        return_exceptions=True,
    )
    assert sum(isinstance(r, LearningConflict) for r in results) == 1
    (saved,) = [r for r in results if isinstance(r, Source)]
    assert saved == Source(
        saved.id, FINDING.title, "research", BODY, digest(BODY), SPACE, created_at=NOW
    )
    assert await web.nodes(ME) == [] and await web.links(ME) == []
    assert await store.origins(ME, SPACE) == [
        Origin(saved.id, PROJECT, "finding", FINDING.key, 2, 2)
    ]
    with pytest.raises(LearningNotFound):
        await web.get_source(THEM, saved.id)
    await web.mark_source(ME, saved.id, "removed", NOW)
    assert await store.origins(ME, SPACE) == []
    again = await store.import_source(ME, PROJECT, "finding", FINDING.key, 2, SPACE, uid(13), NOW)
    assert again.id != saved.id and again.text == BODY


async def test_snapshots_stay_private_when_project_or_file_changes(
    stores: tuple[LearningResearchStore, LearningStore, str | None],
) -> None:
    store, web, url = stores
    await web.save_space(ME, Space(SPACE, "学习"), NOW)
    doc = await store.import_source(
        ME, PROJECT, "doc", DOC.key, 3, SPACE, uid(15), NOW, snapshot_version_id=uid(5)
    )
    finding = await store.import_source(ME, PROJECT, "finding", FINDING.key, 2, SPACE, uid(16), NOW)
    assert doc.text == TEXT and finding.text == BODY
    if isinstance(store, InMemoryLearningResearchStore):
        store.items[OWNER, PROJECT, "doc", DOC.key] = (
            replace(DOC, snapshot_version_id=uid(7)),
            "快照更新",
        )
        store.items[OWNER, PROJECT, "finding", FINDING.key] = replace(FINDING, revision=3), "更新"
    else:
        assert url
        with psycopg.connect(url) as conn:
            conn.execute(
                "UPDATE public.library_items SET current_version_id=%s WHERE owner_id=%s AND id=%s",
                (uid(7), OWNER, ENTRY),
            )
            conn.execute(
                "UPDATE public.research_findings SET version=3,body='更新' WHERE owner_id=%s AND id=%s",
                (OWNER, FINDING.key),
            )
    with pytest.raises(LearningConflict):
        await store.import_source(
            ME, PROJECT, "doc", DOC.key, 3, SPACE, uid(17), NOW, snapshot_version_id=uid(5)
        )
    assert await store.origins(ME, SPACE) == [
        Origin(finding.id, PROJECT, "finding", FINDING.key, 2, 3, True),
        Origin(doc.id, PROJECT, "doc", DOC.key, 3, 3, True),
    ]
    if isinstance(store, InMemoryLearningResearchStore):
        del store.items[OWNER, PROJECT, "doc", DOC.key]
        del store.items[OWNER, PROJECT, "finding", FINDING.key]
    else:
        assert url
        with psycopg.connect(url) as conn:
            conn.execute(
                "DELETE FROM public.research_docs WHERE owner_id=%s AND id=%s", (OWNER, DOC.key)
            )
            conn.execute(
                "UPDATE public.research_findings SET status='rejected' WHERE owner_id=%s AND id=%s",
                (OWNER, FINDING.key),
            )
    assert await store.origins(ME, SPACE) == [
        Origin(finding.id, PROJECT, "finding", FINDING.key, 2, None),
        Origin(doc.id, PROJECT, "doc", DOC.key, 3, None),
    ]
    assert (await web.get_source(ME, doc.id)).text == TEXT
    assert (await web.get_source(ME, finding.id)).text == BODY


async def test_no_empty_or_truncated_document(
    stores: tuple[LearningResearchStore, LearningStore, str | None],
) -> None:
    store, web, url = stores
    await web.save_space(ME, Space(SPACE, "学习"), NOW)
    for content in ("  ", "x" * 200001):
        if isinstance(store, InMemoryLearningResearchStore):
            store.items[OWNER, PROJECT, "doc", DOC.key] = DOC, content
        else:
            assert url
            with psycopg.connect(url) as conn:
                conn.execute(
                    "UPDATE public.blobs SET extracted_text=%s WHERE owner_id=%s AND sha256=%s",
                    (content, OWNER, digest(TEXT)),
                )
        with pytest.raises(InvalidLearning):
            await store.import_source(
                ME, PROJECT, "doc", DOC.key, 3, SPACE, uid(10), NOW, snapshot_version_id=uid(5)
            )
        assert await store.materials(ME, PROJECT) == [FINDING]
    assert await web.sources(ME) == [] and await store.origins(ME, SPACE) == []


@pytest.mark.integration
def test_research_origin_upgrade_leaves_existing_sources_unbound(
    database_urls: DatabaseUrls, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = Config(str(ROOT / "alembic.ini"))
    with isolated_database(database_urls) as db:
        monkeypatch.setenv("MANTLE_MIGRATION_DATABASE_URL", db.owner)
        command.upgrade(config, "0081")
        with psycopg.connect(db.admin) as conn:
            conn.execute(
                """
                INSERT INTO public.learn_sources(owner_kind,owner_id,id,kind,title,text,sha256,status,created_at,updated_at)
                VALUES('user',%s,%s,'research','旧资料','保留',%s,'ready',%s,%s)
            """,
                (OWNER, uid(32), digest("保留"), NOW, NOW),
            )
        command.upgrade(config, "0082")
        with psycopg.connect(db.admin) as conn:
            assert (
                conn.execute("SELECT source_id FROM public.learn_research_origins").fetchall() == []
            )
            assert conn.execute("SELECT text FROM public.learn_sources").fetchall() == [("保留",)]
        command.downgrade(config, "0081")
        with psycopg.connect(db.admin) as conn:
            assert conn.execute("SELECT text FROM public.learn_sources").fetchall() == [("保留",)]

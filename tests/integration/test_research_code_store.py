"""Codebase card store contract (0084): one card per owned repository, versioned."""

from collections.abc import AsyncIterator
from dataclasses import replace

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import LATER, ME, NOW, SCOPE, THEM, uid
from research_fixtures import research_db as research_db
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.substrate.database import Database
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_code import PostgresCodeCardStore
from mantle.substrate.research_code_fakes import InMemoryCodeCardStore
from mantle.substrate.research_code_protocol import (
    CodeCard,
    CodeCardConflict,
    CodeCardNotFound,
    CodeCardStore,
    InvalidCodeCard,
)
from mantle.substrate.research_protocol import Repo

REPO = uid(90)


@pytest.fixture
async def code_db(
    research_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    await PostgresResearchStore(research_db).save_repo(
        ME, Repo(REPO, SCOPE, "core", None, "/srv/core"), NOW
    )
    yield research_db
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(
            "DELETE FROM public.research_repos WHERE owner_id=ANY(%s::uuid[])",
            ([OWNER, STRANGER],),
        )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> CodeCardStore:
    if request.param == "postgres":
        return PostgresCodeCardStore(request.getfixturevalue("code_db"))
    fake = InMemoryCodeCardStore()
    fake.repos[(ME.user_id, REPO)] = SCOPE
    return fake


CARD = {
    "datasets": [{"name": "TailSet", "path": "data/tail.py"}],
    "models": [{"name": "Net", "path": "models/net.py", "submodules": [["enc", "Encoder()"]]}],
    "entry": [{"path": "train.py", "kind": "train", "flags": ["--config"]}],
}
EXCERPTS = {"models/net.py:Net": {"path": "models/net.py", "code": "class Net: ..."}}


async def test_repository_project_lookup_is_tenant_isolated(store: CodeCardStore) -> None:
    assert await store.project(ME, REPO) == SCOPE
    with pytest.raises(CodeCardNotFound):
        await store.project(THEM, REPO)


async def test_card_is_versioned_and_owner_only(store: CodeCardStore) -> None:
    with pytest.raises(CodeCardNotFound):
        await store.get(ME, REPO)
    card = CodeCard(REPO, "abc123", CARD, EXCERPTS, "", {}, NOW)
    saved = await store.save(ME, card, NOW)
    assert saved.version == 1
    assert saved.card == CARD
    assert dict(saved.excerpts) == EXCERPTS
    assert await store.get(ME, REPO) == saved
    with pytest.raises(CodeCardConflict) as duplicate:
        await store.save(ME, card, NOW)
    assert duplicate.value.current == 1
    with pytest.raises(CodeCardConflict):
        await store.save(ME, card, LATER, expected=7)
    summarised = await store.save(
        ME,
        replace(saved, summary="ResNet on tail split", summary_by={"kind": "user"}),
        LATER,
        expected=1,
    )
    assert summarised.version == 2
    with pytest.raises(CodeCardConflict) as after_update:
        await store.save(ME, card, LATER)
    assert after_update.value.current == 2
    assert await store.get(ME, REPO) == summarised
    assert summarised.summary == "ResNet on tail split"
    with pytest.raises(CodeCardNotFound):
        await store.get(THEM, REPO)
    with pytest.raises(CodeCardNotFound):
        await store.save(THEM, card, NOW)
    with pytest.raises(CodeCardNotFound):
        await store.save(ME, replace(card, repo_id=uid(91)), NOW)


async def test_card_shape_is_checked(store: CodeCardStore) -> None:
    with pytest.raises(InvalidCodeCard):
        await store.save(ME, CodeCard(REPO, "", {"secrets": []}, {}, "", {}, NOW), NOW)
    bad = {"x": {"path": "a.py", "code": "y" * 20001}}
    with pytest.raises(InvalidCodeCard):
        await store.save(ME, CodeCard(REPO, "", {}, bad, "", {}, NOW), NOW)

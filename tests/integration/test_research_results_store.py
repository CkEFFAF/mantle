"""Structured run result store contract (0087): labelled arrays and tables per run."""

from collections.abc import AsyncIterator
from uuid import UUID

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url
from research_fixtures import LATER, ME, NOW, RUN, SCOPE, SECOND, THEM, VARIANT, uid
from research_fixtures import research_db as research_db
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db

from mantle.substrate.database import Database
from mantle.substrate.research_results import PostgresResultStore
from mantle.substrate.research_results_fakes import InMemoryResultStore
from mantle.substrate.research_results_protocol import (
    InvalidResult,
    Result,
    ResultNotFound,
    ResultStore,
)
from mantle.substrate.research_runs import PostgresRunInfoStore
from mantle.substrate.research_runs_protocol import RunInfo


@pytest.fixture
async def results_db(
    research_db: Database, migrated_database: DatabaseUrls
) -> AsyncIterator[Database]:
    runs = PostgresRunInfoStore(research_db)
    await runs.save(ME, RunInfo(RUN, VARIANT), NOW)
    await runs.save(ME, RunInfo(SECOND, VARIANT), NOW)
    yield research_db
    with psycopg.connect(psycopg_url(migrated_database.admin)) as conn:
        conn.execute(
            "DELETE FROM public.research_runs WHERE owner_id=ANY(%s::uuid[])",
            ([OWNER, STRANGER],),
        )


@pytest.fixture(params=("fake", pytest.param("postgres", marks=pytest.mark.integration)))
def store(request: pytest.FixtureRequest) -> ResultStore:
    if request.param == "postgres":
        return PostgresResultStore(request.getfixturevalue("results_db"))
    fake = InMemoryResultStore()
    fake.runs.update({(ME.user_id, RUN), (ME.user_id, SECOND)})
    return fake


MATRIX = {
    "axes": [{"name": "true", "labels": ["a", "b"]}, {"name": "pred", "labels": ["a", "b"]}],
    "values": [[8, 2], [1, 9]],
}
TABLE = {"columns": ["class", "recall"], "rows": [["a", 0.8], ["b", 0.9]]}


def _r(n: int, run: UUID, key: str, kind: str, payload: dict, **at: int) -> Result:
    return Result(uid(200 + n), SCOPE, run, key, kind, payload, at)  # type: ignore[arg-type]


async def test_results_are_stored_per_run_and_listed_in_the_catalog(store: ResultStore) -> None:
    saved = await store.add(
        ME,
        [
            _r(1, RUN, "val/confusion", "array", MATRIX, epoch=1, step=100),
            _r(2, RUN, "val/per_class", "table", TABLE, epoch=1),
        ],
        NOW,
    )
    assert [r.created_at for r in saved] == [NOW, NOW]
    assert saved[0].at == {"epoch": 1, "step": 100} and saved[1].payload == TABLE
    await store.add(ME, [_r(3, SECOND, "val/confusion", "array", MATRIX, epoch=2)], LATER)
    rows = await store.for_runs(ME, SCOPE, [RUN, SECOND], ["val/confusion"])
    assert [(r.run_id, r.at) for r in rows] == [
        (RUN, {"epoch": 1, "step": 100}),
        (SECOND, {"epoch": 2}),
    ]
    assert rows[0].payload == MATRIX
    catalog = await store.catalog(ME, SCOPE)
    assert [(c["key"], c["kind"], c["count"], c["runs"]) for c in catalog] == [
        ("val/confusion", "array", 2, 2),
        ("val/per_class", "table", 1, 1),
    ]
    assert catalog[0]["axes"] == [{"name": "true", "size": 2}, {"name": "pred", "size": 2}]
    assert catalog[0]["last_at"] == {"epoch": 2}
    assert catalog[1]["columns"] == ["class", "recall"]
    assert await store.for_runs(THEM, SCOPE, [RUN], ["val/confusion"]) == []
    assert await store.catalog(THEM, SCOPE) == []
    with pytest.raises(ResultNotFound):
        await store.add(THEM, [_r(4, RUN, "x", "table", TABLE)], NOW)


async def test_batch_timestamps_use_result_id_for_a_stable_order(store: ResultStore) -> None:
    first = _r(8, RUN, "val/order", "table", TABLE, step=1)
    second = _r(9, RUN, "val/order", "table", TABLE, step=2)
    await store.add(ME, [second, first], NOW)
    rows = await store.for_runs(ME, SCOPE, [RUN], ["val/order"])
    assert [r.id for r in rows] == [first.id, second.id]
    assert (await store.catalog(ME, SCOPE))[0]["last_at"] == {"step": 2}


@pytest.mark.parametrize(
    ("kind", "payload", "at"),
    [
        ("array", {"axes": [{"name": "c"}], "values": [[1]]}, {}),
        ("array", {"axes": [{"name": "c", "labels": ["a"]}], "values": [1, 2]}, {}),
        ("array", {"axes": [{"name": "c"}], "values": [1, "x"]}, {}),
        ("table", {"columns": ["a", "a"], "rows": []}, {}),
        ("table", {"columns": ["a"], "rows": [[1, 2]]}, {}),
        ("table", TABLE, {"step": -1}),
        ("table", TABLE, {"step": 2**63}),
        ("table", TABLE, {"epoch": 10**1100}),
        ("table", TABLE, {"bad axis": 1}),
    ],
)
async def test_shapes_are_checked(store: ResultStore, kind: str, payload: dict, at: dict) -> None:
    with pytest.raises(InvalidResult):
        await store.add(ME, [Result(uid(250), SCOPE, RUN, "k", kind, payload, at)], NOW)  # type: ignore[arg-type]

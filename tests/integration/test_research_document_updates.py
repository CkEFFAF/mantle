"""R-08. Coalesce collaborative edits and publish only revisions of live research documents."""

import asyncio
from datetime import timedelta
from pathlib import Path

import pytest
from pycrdt import Doc, Text
from test_group_store import OWNER, STRANGER
from test_group_store import group_db as group_db
from test_library import ROOT
from test_library import library_db as library_db
from test_research_rules_store import ENTRY
from test_research_rules_store import docs_db as docs_db
from test_research_rules_store import rules as rules
from test_research_store import ME, NOW, SCOPE, THEM, uid

from mantle.core.clock import SystemClock
from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.files.documents import Documents
from mantle.files.objects import LocalBlobs, Staging
from mantle.files.service import Library
from mantle.substrate.database import Database
from mantle.substrate.jobs_protocol import JobDraft
from mantle.substrate.library import PostgresLibraryStore
from mantle.substrate.library_protocol import REVISE
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.research_rules_protocol import ResearchDoc, RuleStore
from mantle.worker import library_worker


async def test_debounce_uses_change_time_even_when_jobs_arrive_late(rules: RuleStore) -> None:
    doc = await rules.save_doc(ME, ResearchDoc(uid(25), SCOPE, ENTRY, "D-02", "domain"), NOW)
    edited = NOW + timedelta(seconds=55)
    assert not await rules.bump_revision(
        ME, ENTRY, edited + timedelta(seconds=29), changed_at=edited
    )
    due = edited + timedelta(seconds=30)
    assert not await rules.bump_revision(THEM, ENTRY, due, changed_at=edited)
    left, right = await asyncio.gather(
        *(rules.bump_revision(ME, ENTRY, due, changed_at=edited) for _ in range(2))
    )
    assert len(left + right) == 1
    assert not await rules.bump_revision(ME, ENTRY, due + timedelta(minutes=10), changed_at=edited)
    assert (await rules.get_doc(ME, doc.id)).revision == 2


@pytest.mark.integration
async def test_journal_updates_rearm_the_timer_and_publish_only_once(
    library_db: Database, tmp_path: Path
) -> None:
    clock = FakeClock(SystemClock().now().replace(second=0, microsecond=0))
    ids = UUID7Source(clock)
    ctx = TenantContext(OWNER)
    store = PostgresLibraryStore(library_db, clock)
    library = Library(store, LocalBlobs(tmp_path), Staging(tmp_path), ctx, clock, ids, 50_000_000)
    docs = Documents(library)
    item, _ = await docs.publish(await docs.create(ROOT, "Notes", "markdown"))
    refs = PostgresRuleStore(library_db, store.events)
    scope = f"{ROOT}/project:p1"
    ref = await refs.save_doc(
        ctx, ResearchDoc(ids(), scope, item.id, "D-01", "domain"), clock.now()
    )
    worker = library_worker(library_db, Settings(storage_path=tmp_path), clock)

    async def run(seconds: int, expected: int) -> None:
        clock.advance(timedelta(seconds=seconds))
        for _ in range(10):
            if not await worker.run_once():
                break
        else:
            pytest.fail("worker did not drain")
        assert (await refs.get_doc(ctx, ref.id)).revision == expected

    body = Text("first")
    client = Doc({"body": body})
    first = client.get_update()
    await docs.update(item.id, first)
    await run(12, 1)
    vector = client.get_state()
    body.insert(0, "second ")
    second = client.get_update(vector)
    await docs.update(item.id, second)
    await run(18, 1)
    await run(11, 1)
    await run(1, 2)
    events = await store.events.list(ctx, scope_id=scope)
    assert [(e.type, e.payload) for e in events] == [("research.doc.revised", {"id": str(ref.id)})]

    # Replayed jobs and no-op journal updates do not change the revision.
    _, changed = await docs.update(item.id, second)
    assert not changed
    await docs.compact(item.id, 1)
    for owner in (OWNER, STRANGER):
        await store.queue.enqueue(
            JobDraft(
                "background",
                REVISE,
                clock.now(),
                f"revision-replay:{owner}",
                owner,
                {"item": str(item.id)},
            ),
            clock.now(),
        )
    await run(45, 2)

    # An uncommitted update, including its delayed job, must not escape.
    with pytest.raises(RuntimeError, match="rollback"):
        async with store.transaction(ctx, write=True) as tx:
            previous = await tx.document(item.id)
            await docs.append_update(tx, previous, b"opaque", (b"opaque", b"vector"))
            raise RuntimeError("rollback")
    await run(31, 2)
    vector = client.get_state()
    body.insert(0, "third ")
    await docs.update(item.id, client.get_update(vector))
    await run(30, 3)
    vector = client.get_state()
    body.insert(0, "fourth ")
    await docs.update(item.id, client.get_update(vector))
    await library.change(item.id, item.version, action="delete")
    await run(31, 3)

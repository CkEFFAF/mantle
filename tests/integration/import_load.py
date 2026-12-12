"""Opt-in M3-08 benchmark. Use only with the disposable integration database."""

import json
import os
import sys
from pathlib import Path
from time import perf_counter

import pytest
from test_group_store import group_db as group_db
from test_imports import CLOCK, JOB, ME
from test_imports import import_database as import_database

from mantle.core.ids import UUID7Source
from mantle.core.settings import Settings
from mantle.importer.files import receive
from mantle.substrate.database import Database
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.imports import PostgresImportStore
from mantle.worker import import_worker


@pytest.mark.integration
async def test_import_load(import_database: Database, tmp_path: Path) -> None:
    count = 10_000
    archive = tmp_path / "fixture.jsonl"
    with archive.open("w", encoding="utf8") as output:
        output.write('{"format":"mantle-import/v1"}\n')
        for i in range(count):
            output.write(
                json.dumps(
                    {
                        "type": "conversation",
                        "id": str(i),
                        "title": f"Report {i}",
                        "messages": [
                            {
                                "id": f"{i}-{n}",
                                "role": "user" if n % 2 == 0 else "assistant",
                                "text": f"Tracking the quarterly report, project {i}, discussion {n}.",
                            }
                            for n in range(20)
                        ],
                    }
                )
                + "\n"
            )
    with archive.open("rb") as stream:
        digest = receive(tmp_path, JOB, stream)
    store = PostgresImportStore(
        import_database, PostgresEventLog(import_database, CLOCK), UUID7Source()
    )
    worker = import_worker(
        import_database, Settings(storage_path=tmp_path, local_model_url=None), CLOCK
    )
    print(f"import pid={os.getpid()}", flush=True)
    started = perf_counter()
    await store.create(ME, JOB, digest, CLOCK.now())
    assert await worker.run_once()
    preview = (await store.get(ME, JOB)).job
    assert preview.preview and preview.preview.totals.messages == 20 * count
    parsed = perf_counter()
    print(f"parse={parsed - started:.2f}s", flush=True)
    await store.change(ME, JOB, preview.version, "confirm", None, CLOCK.now())
    batches = 0
    while await worker.run_once():
        batches += 1
        if batches % 100 == 0:
            print(f"batches={batches} elapsed={perf_counter() - started:.2f}s", flush=True)
    elapsed = perf_counter() - started
    job = (await store.get(ME, JOB)).job
    assert job.status == "done" and job.stats.conversations == count
    assert job.stats.messages == count * 20 and job.stats.episodes >= count
    print(
        f"total={elapsed:.2f}s conversations={job.stats.conversations} messages={job.stats.messages}",
        flush=True,
    )
    if sys.platform == "linux":
        import resource

        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss * 1024
        print(f"peak_rss={rss} bytes")
        assert rss < 500_000_000
    assert elapsed < 600

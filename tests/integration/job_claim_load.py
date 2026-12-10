"""Measure job claims under a mixed backlog on a disposable PostgreSQL instance."""

import json
from collections import Counter
from datetime import UTC, datetime
from statistics import median
from time import perf_counter

import psycopg
import pytest
from conftest import DatabaseUrls, psycopg_url

from mantle.bench.http_reads import p95

NOW = datetime(2026, 1, 1, tzinfo=UTC)
SAMPLES = 25
CLAIM_SQL = {
    "generic": "SELECT owner_id FROM admin.claim_jobs('background', 32, 30, %s)",
    "explicit": """SELECT owner_id FROM admin.claim_jobs_for(
        'background', 32, 30, %s, ARRAY['fixture.alpha']
    )""",
}


@pytest.mark.integration
def test_claim_load_by_backlog(migrated_database: DatabaseUrls) -> None:
    with (
        psycopg.connect(psycopg_url(migrated_database.owner), autocommit=True) as owner,
        psycopg.connect(psycopg_url(migrated_database.app), autocommit=True) as app,
    ):
        assert owner.execute("SELECT count(*) FROM admin.jobs").fetchone() == (0,)
        try:
            for backlog in (10_000, 100_000):
                owner.execute("TRUNCATE admin.jobs RESTART IDENTITY")
                owner.execute(
                    """
                    INSERT INTO admin.jobs
                        (lane, kind, owner_id, priority, run_after, idempotency_key, created_at)
                    SELECT 'background',
                        CASE mod(i, 2) WHEN 0 THEN 'fixture.alpha' ELSE 'fixture.beta' END,
                        lpad(to_hex(1 + mod(i / 2, 8)), 32, '0')::uuid, mod(i, 4),
                        %s::timestamptz - interval '1 hour' + i * interval '1 millisecond',
                        'job-claim-load-' || i, %s
                    FROM generate_series(1, %s) AS series(i)
                    """,
                    (NOW, NOW, backlog),
                )
                owner.execute("ANALYZE admin.jobs")
                for path, statement in CLAIM_SQL.items():
                    times = []
                    for sample in range(SAMPLES + 5):
                        # Roll back each claim so every sample sees the same ready jobs.
                        with app.transaction(force_rollback=True):
                            start = perf_counter()
                            rows = app.execute(statement, (NOW,)).fetchall()
                            elapsed = (perf_counter() - start) * 1000
                        owners = Counter(owner_id for (owner_id,) in rows)
                        assert len(owners) == 8 and set(owners.values()) == {4}
                        if sample >= 5:
                            times.append(elapsed)
                    print(
                        json.dumps(
                            {
                                "backlog": backlog,
                                "path": path,
                                "samples": SAMPLES,
                                "median_ms": round(median(times), 2),
                                "p95_ms": round(p95(times), 2),
                            }
                        )
                    )
        finally:
            owner.execute("TRUNCATE admin.jobs RESTART IDENTITY")

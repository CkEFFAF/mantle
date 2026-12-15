"""Device-local job journal. No command text, tokens, environment, stdout or stderr."""

import asyncio
import json
import os
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from mantle_protocol import OutboxAck, OutboxBatch, OutboxItem

MAX_ROWS = 1_000_000
BATCH = 256


class Outbox:
    def __init__(self, directory: Path, device: UUID) -> None:
        self.device = device
        self.path = directory / "device.db"
        self.changed = asyncio.Event()
        self.detached: set[asyncio.Task[None]] = set()
        if not self.path.exists():
            os.close(os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        if self.path.is_symlink() or not self.path.is_file():
            raise OSError("Unsafe device journal")
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS outbox (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT NOT NULL,
                    kind TEXT NOT NULL, run_id TEXT NOT NULL, dispatch_id TEXT NOT NULL,
                    epoch INTEGER NOT NULL, payload TEXT NOT NULL, created_at INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS outbox_owner ON outbox(device,seq);
                CREATE TABLE IF NOT EXISTS cache (
                    device TEXT NOT NULL, key TEXT NOT NULL,value TEXT NOT NULL,etag TEXT NOT NULL,expires_at INTEGER NOT NULL,
                    PRIMARY KEY(device,key)
                );
            """)
            # Recreating a lost database must not normally reuse a server receipt sequence.
            db.execute(
                "INSERT INTO sqlite_sequence(name,seq) SELECT 'outbox',? WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name='outbox')",
                (time.time_ns() // 1000,),
            )

    @contextmanager
    def _db(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=10)
        try:
            with db:
                yield db
        finally:
            db.close()

    def _put(self, item: OutboxItem) -> None:
        now = int(time.time())
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            if (
                item.kind == "run.progress"
                and db.execute("SELECT count(*) FROM outbox").fetchone()[0] >= MAX_ROWS
            ):
                raise OSError("Finish syncing existing jobs before starting another job")
            db.execute(
                """INSERT INTO outbox(device,kind,run_id,dispatch_id,epoch,payload,created_at)
                 VALUES(?,?,?,?,?,?,?)""",
                (
                    str(self.device),
                    item.kind,
                    item.run_id,
                    item.dispatch_id,
                    item.epoch,
                    json.dumps(item.payload, separators=(",", ":")),
                    now,
                ),
            )
            db.execute("DELETE FROM cache WHERE expires_at<=?", (now,))
            db.execute(
                """INSERT INTO cache(device,key,value,etag,expires_at) VALUES(?,?,?,?,?)
                ON CONFLICT(device,key) DO UPDATE SET value=excluded.value,etag=excluded.etag,expires_at=excluded.expires_at""",
                (
                    str(self.device),
                    item.run_id,
                    json.dumps({"epoch": item.epoch, "kind": item.kind}),
                    item.dispatch_id,
                    now + 86400,
                ),
            )

    async def put(self, item: OutboxItem) -> None:
        await asyncio.to_thread(self._put, item)
        self.changed.set()

    def cached(self, run: UUID, etag: str) -> dict[str, object] | None:
        with self._db() as db:
            row = db.execute(
                "SELECT value FROM cache WHERE device=? AND key=? AND etag=? AND expires_at>?",
                (str(self.device), str(run), etag, int(time.time())),
            ).fetchone()
            return dict(json.loads(row[0])) if row else None

    def batch(self) -> OutboxBatch | None:
        with self._db() as db:
            rows = db.execute(
                """SELECT seq,kind,run_id,dispatch_id,epoch,payload FROM outbox
                 WHERE device=? ORDER BY seq LIMIT ?""",
                (str(self.device), BATCH),
            ).fetchall()
            if not rows:
                return None
            db.execute(
                "UPDATE outbox SET attempts=attempts+1 WHERE device=? AND seq<=?",
                (str(self.device), rows[-1][0]),
            )
            return OutboxBatch(
                items=[
                    OutboxItem(
                        seq=r[0],
                        kind=r[1],
                        run_id=r[2],
                        dispatch_id=r[3],
                        epoch=r[4],
                        payload=json.loads(r[5]),
                    )
                    for r in rows
                ]
            )

    def acknowledge(self, batch: OutboxBatch, ack: OutboxAck) -> None:
        if [r.seq for r in ack.results] != [r.seq for r in batch.items]:
            raise ValueError("Acknowledgment does not match the sent batch")
        with self._db() as db:
            db.executemany(
                "DELETE FROM outbox WHERE device=? AND seq=? AND dispatch_id=?",
                [(str(self.device), item.seq, item.dispatch_id) for item in batch.items],
            )

    async def stop(self) -> None:
        pending = list(self.detached)
        for job in pending:
            job.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

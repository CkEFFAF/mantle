import asyncio
from uuid import UUID

import pytest
from mantle_device.connection import _invoke, _Wire
from mantle_device.outbox import Outbox
from mantle_protocol import (
    InvokeFrame,
    InvokePayload,
    OutboxAck,
    OutboxBatch,
    OutboxBatchFrame,
    OutboxItem,
    OutboxReceipt,
    decode_frame,
    encode_frame,
)
from pydantic import ValidationError

RUN = UUID(int=102)
DEVICE = UUID(int=103)
KEY = UUID(int=104)


def _result() -> OutboxItem:
    return OutboxItem(
        seq=1,
        kind="run.result",
        epoch=1,
        run_id=str(RUN),
        dispatch_id=str(KEY),
        payload={"exit_code": 0, "timed_out": False},
    )


async def test_journal_persists_retries_correct_batches_and_ignores_an_unrelated_enrollment(
    tmp_path,
):
    first = Outbox(tmp_path, DEVICE)
    await first.put(_result())
    batch = first.batch()
    assert batch and len(batch.items) == 1
    assert first.cached(RUN, str(KEY)) == {"kind": "run.result", "epoch": 1}
    assert first.cached(RUN, "new-etag") is None
    other = Outbox(tmp_path, UUID(int=222))
    assert not other.batch() and not other.cached(RUN, str(KEY))
    restarted = Outbox(tmp_path, DEVICE)
    assert restarted.batch() == batch
    with pytest.raises(ValueError):
        restarted.acknowledge(
            batch,
            OutboxAck(results=[OutboxReceipt(seq=batch.items[0].seq + 1, result="duplicate")]),
        )
    await restarted.put(_result())
    restarted.acknowledge(
        batch, OutboxAck(results=[OutboxReceipt(seq=batch.items[0].seq, result="duplicate")])
    )
    left = restarted.batch()
    assert left and len(left.items) == 1 and left.items[0].seq > batch.items[0].seq
    frame = OutboxBatchFrame(id=1, p=left)
    assert decode_frame(encode_frame(frame)) == frame


def test_wire_bounds_and_redaction():
    row = _result()
    with pytest.raises(ValidationError):
        OutboxBatch(items=[row] * 257)
    with pytest.raises(ValidationError):
        OutboxBatch(items=[row, row])
    with pytest.raises(ValidationError):
        OutboxItem.model_validate(
            {**row.model_dump(), "payload": {**row.payload, "stdout": "private"}}
        )


async def test_disconnected_computation_persists_only_exit_status_then_flushes(tmp_path):
    class Broken:
        async def send(self, raw):
            raise OSError("disconnected")

    class Operations:
        async def run(self, op, args, emit, call):
            assert op == "compute.job" and "dispatch_id" not in args
            await emit("info", "private log")
            return {"exit_code": 0, "timed_out": False, "stdout": "private bytes"}

    journal = Outbox(tmp_path, DEVICE)
    wire = _Wire(Broken())
    wire.jobs_v1 = True
    wire.journal = journal
    await _invoke(
        wire,
        Operations(),
        InvokeFrame(
            id=11,
            p=InvokePayload(
                op="compute.job",
                run_id=str(RUN),
                lease_epoch=1,
                args={"dispatch_id": str(KEY), "argv": ["private-arg"]},
            ),
        ),
    )
    rows = journal.batch()
    assert rows and [i.kind for i in rows.items] == ["run.progress", "run.result"]
    assert rows.items[-1].payload == _result().payload
    assert b"private" not in journal.path.read_bytes()

    class Connected:
        async def send(self, raw):
            batch = decode_frame(raw)
            assert isinstance(batch, OutboxBatchFrame)
            session.sent[1].set_result(
                OutboxAck(
                    results=[OutboxReceipt(seq=i.seq, result="applied") for i in batch.p.items]
                )
            )

    session = _Wire(Connected())
    task = asyncio.create_task(session.flush(journal))
    try:
        async with asyncio.timeout(5):
            while await asyncio.to_thread(journal.batch):
                await asyncio.sleep(0.01)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_disconnect_only_detaches_the_journalled_invocation(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from mantle_device import connection

    journal = Outbox(tmp_path, DEVICE)
    wire = Mock(journal=journal, flush=AsyncMock())
    ops = Mock()
    ops.relays.close = AsyncMock()
    ops.sockets.close = AsyncMock()
    gate = asyncio.Event()
    durable = asyncio.create_task(gate.wait())
    ordinary = asyncio.create_task(gate.wait())
    journal.detached.add(durable)

    async def simulate(wire, config, enrolled, heartbeat_s, collect, operations, running, initial):
        running.update({5: durable, 6: ordinary})
        raise OSError("socket closed")

    monkeypatch.setattr(connection, "_inventory", AsyncMock())
    monkeypatch.setattr(connection, "_loop", simulate)
    try:
        with pytest.raises(OSError):
            await connection._session(wire, None, None, 5, None, ops)
        assert not durable.done() and ordinary.cancelled()
    finally:
        gate.set()
        await asyncio.gather(durable, ordinary, return_exceptions=True)


async def test_full_queue_does_not_run_or_write_an_unstarted_result(tmp_path, monkeypatch):
    from unittest.mock import AsyncMock

    from mantle_device import outbox

    journal = Outbox(tmp_path, DEVICE)
    wire = _Wire(AsyncMock())
    wire.jobs_v1 = True
    wire.journal = journal
    ops = AsyncMock()
    monkeypatch.setattr(outbox, "MAX_ROWS", 0)
    await _invoke(
        wire,
        ops,
        InvokeFrame(
            id=6,
            p=InvokePayload(
                op="compute.job", run_id=str(RUN), lease_epoch=1, args={"dispatch_id": str(KEY)}
            ),
        ),
    )
    ops.run.assert_not_called()
    assert journal.batch() is None

"""Parts of files on their way: in order, once, bounded, and only for the owner of the job."""

import asyncio
from uuid import UUID

import pytest

from mantle.gateway import job_relay as module
from mantle.gateway.job_relay import AHEAD, JobRelay, Key, Part
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import DEVICE, ME, OTHER, SCOPE

KEY: Key = (UUID(int=1), UUID(int=2), "to-device")


async def test_a_fast_sender_waits_for_the_reader() -> None:
    relay = JobRelay(wait_s=0.02)
    for seq in range(AHEAD):
        assert await relay.put(KEY, seq, Part(str(seq), False))
    assert not await relay.put(KEY, AHEAD, Part("late", False))
    assert await relay.put(KEY, 0, Part("0", False))  # Sent twice after a lost reply.
    assert await relay.get(KEY, 0) == Part("0", False) == await relay.get(KEY, 0)
    assert not await relay.put(KEY, AHEAD, Part("late", False))
    assert await relay.get(KEY, 1) == Part("1", False)
    assert await relay.put(KEY, AHEAD, Part("late", True))
    assert await relay.put(KEY, 0, Part("0", False))  # Long gone: nothing comes back.
    assert await relay.get((KEY[0], KEY[1], "from-device"), 1) is None


async def test_an_early_reader_gets_the_part_when_it_comes() -> None:
    relay = JobRelay(wait_s=5)
    waiting = asyncio.create_task(relay.get(KEY, 0))
    await asyncio.sleep(0)
    assert await relay.put(KEY, 0, Part("a", True))
    assert await waiting == Part("a", True)


async def test_what_nobody_collects_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    relay = JobRelay(wait_s=0.01)
    monkeypatch.setattr(module, "TOTAL_BYTES", 10)
    assert await relay.put(KEY, 0, Part("x" * 8, False))
    other: Key = (UUID(int=5), UUID(int=6), "to-device")
    assert not await relay.put(other, 0, Part("x" * 8, False))
    monkeypatch.setattr(module, "IDLE_S", 0.0)
    await asyncio.sleep(0.02)
    assert await relay.put(other, 0, Part("x" * 8, False))


async def test_parts_over_http(api) -> None:
    lab, client = api.lab, api.client
    api.app.state.job_relay = JobRelay(wait_s=0.01)
    variant = await lab.variant()
    env = {"MANTLE_JOB_N": "1"}
    job, _ = await lab.queue.submit(
        ME, SCOPE, variant.id, "job", "/lab", resources={"gpus": 0}, env=env
    )
    plain, _ = await lab.queue.submit(ME, SCOPE, variant.id, "train", "/lab")
    path = f"queue/items/{job.id}/parts/to-device/0"
    body = {"data": "YWJj", "last": False}
    api.token("experiments.read")
    assert (await client.put(path, json=body)).status_code == 403
    api.token("experiments.write")
    assert (await client.put(path, json=body)).status_code == 409  # Not running yet.
    await lab.idle()
    await lab.queue.claim(ME, SCOPE, DEVICE)
    await lab.queue.started(ME, job.id)
    assert (await client.put(path, json={"data": "no base64!"})).status_code == 422
    assert (await client.put(path, json=body)).status_code == 204
    training = f"queue/items/{plain.id}/parts/to-device/0"
    assert (await client.put(training, json=body)).status_code == 404
    api.browser(OTHER)
    assert (await client.post(path)).status_code == 404
    assert (await client.put(path, json=body)).status_code == 404
    api.token("experiments.write")
    assert (await client.post(path)).json() == body
    assert (await client.post(path[:-1] + "1")).json() == {"data": None, "last": False}

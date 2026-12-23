"""Queue safety and SDK/HTTP contracts, all transports stubbed."""

from datetime import timedelta
from unittest.mock import Mock

import mantle_sdk as sdk
import pytest
from mantle_sdk import _research, _supervise, _worker

from mantle.substrate.research_events_protocol import Event
from mantle.substrate.research_queue_protocol import QueueItem, QueueNotFound
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_sdk_signals import STOP, child
from tests.unit.test_research_services import DEVICE, ME, RUN, SCOPE


async def test_same_owner_other_project_cannot_enqueue_or_dispatch(api):
    api.browser()
    lab = api.lab
    variant = await lab.variant()
    other = SCOPE + "-other"
    body = {
        "scope": other,
        "variant_id": str(variant.id),
        "workdir": "/private",
        "command": "train",
    }
    response = await api.client.post("queue/items", json=body)
    assert response.status_code == 404 and "/private" not in response.text
    assert await lab.queue_store.items(ME, other) == []
    item = QueueItem(lab.next_id(), other, variant.id, "train", "/private")
    await lab.queue_store.submit(ME, item, lab.clock.now())
    await lab.idle()
    with pytest.raises(QueueNotFound):
        await lab.queue.claim(ME, other, DEVICE)
    assert (await lab.queue_store.get_item(ME, item.id)).state == "queued"
    await lab.queue.cancel(ME, item.id)
    with pytest.raises(QueueNotFound):
        await lab.queue.requeue(ME, item.id)


async def test_http_mixed_producer_timeline_filters_scope_before_limit(api):
    api.browser()
    lab = api.lab
    lab.event_store.experiments.add((ME.user_id, RUN))
    first = Event(lab.next_id(), SCOPE, "exp.run.stage", "sdk", RUN, seq=5)
    later = Event(lab.next_id(), SCOPE, "exp.run.error", "supervisor", RUN, seq=1)
    await lab.event_store.add(ME, later, lab.clock.now() + timedelta(seconds=1))
    await lab.event_store.add(ME, first, lab.clock.now())
    path = "events"
    params = {"run_id": str(RUN), "limit": 1}
    assert (await api.client.get(path, params=params)).json()[0]["id"] == str(first.id)
    assert (await api.client.get(path, params={**params, "scope": SCOPE + "-other"})).json() == []


def test_stale_stop_cannot_kill_new_attempt_or_another_device():
    stops = [{**STOP, "run_id": "old"}, {**STOP, "run_id": "new", "device_id": "other"}]
    send = Mock(return_value=(200, stops))
    worker = _worker.Worker(sdk.connect(scope="lab", transport=send), "device")
    process = child()
    worker._running["item"] = _worker._Child(process, run_id="new")
    worker.poll_stops()
    process.terminate.assert_not_called()
    assert send.call_count == 1


def test_attached_worker_records_explicit_stop_reason_before_status(tmp_path, monkeypatch):
    monkeypatch.setattr(_research, "CACHE", tmp_path)
    send = Mock(return_value=(200, {}))
    run = sdk.Run(send, project="test", name="seed", existing=str(RUN), background=False)
    run.attach(scope=SCOPE, snapshot=False)
    run.finish("stopped", reason="stopped_by_rule", stop_rule_id=str(DEVICE))
    paths = [c.args[:2] for c in send.call_args_list]
    assert paths[0] == ("PATCH", f"/v1/experiments/{RUN}")
    assert ("POST", "/v1/experiments") not in paths
    assert paths.index(("POST", f"/v1/research/runs/{RUN}/end")) < paths.index(paths[0], 1)
    send = Mock(return_value=(403, {"error": "hidden"}))
    with pytest.raises(sdk.MantleError) as caught:
        sdk.Run(send, project="test", name="seed", existing=str(RUN), background=False)
    assert "hidden" not in str(caught.value)
    with pytest.raises(sdk.MantleError):
        sdk.Run(send, project="test", name="seed", existing="../other", background=False)
    assert send.call_count == 1


def test_supervisor_heartbeat_and_disjoint_offline_buffers(tmp_path, monkeypatch):
    monkeypatch.setattr(_research, "CACHE", tmp_path)
    send = Mock(return_value=(503, {}))
    recorder = _research.Events(send, SCOPE, str(RUN), supervisor=True)
    script = _research.Events(send, SCOPE, str(RUN))
    recorder.heartbeat()
    send.assert_called_once_with("POST", f"/v1/experiments/{RUN}/metrics", {"points": []})
    recorder.emit("exp.run.started", source="supervisor")
    script.emit("exp.run.stage")
    assert len(list(tmp_path.glob("*.jsonl"))) == 2
    send.return_value = (200, {})
    assert script.replay() and recorder.replay()
    assert not list(tmp_path.glob("*.jsonl"))


def test_gpu_probe_ignores_missing_utilisation_without_aborting_training(monkeypatch):
    probe = Mock(side_effect=[Mock(stdout="12, GPU-A\n"), Mock(stdout="GPU-A, [N/A]\n")])
    monkeypatch.setattr(_supervise.subprocess, "run", probe)
    monkeypatch.setattr(_supervise, "_descendants", lambda pid: {pid})
    assert _supervise.gpu_busy(12) is None


def test_supervisor_uses_effective_reason_with_write_only_token():
    send = Mock(side_effect=[(200, {"end_reason": "stopped_by_user"}), (200, {})])
    client = sdk.connect(scope=SCOPE, transport=send)
    _supervise._close_own_run(client, str(RUN), 137)
    assert [c.args[0] for c in send.call_args_list] == ["POST", "PATCH"]
    assert send.call_args.args[2] == {"status": "finished"}

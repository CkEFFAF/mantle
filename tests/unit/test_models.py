import asyncio
import json

import pytest

from mantle.models.fakes import FakeModelGateway
from mantle.models.protocol import ModelGateway, ModelMessage, ModelRequest, ModelResponse
from mantle.models.replay import RecordingNotFound, RecordReplayModelGateway, request_hash


class CountingGateway(FakeModelGateway):
    def __init__(self) -> None:
        self.calls = 0

    async def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls += 1
        await asyncio.sleep(0)
        return await super().complete(request)


def test_request_hash_uses_model_messages_and_response_format() -> None:
    messages = (ModelMessage("user", "给 Mantle 的测试"), ModelMessage("assistant", "好的"))
    request = ModelRequest("sim-1", messages)
    assert request_hash(request) == request_hash(ModelRequest(messages=messages, model="sim-1"))
    assert request_hash(request) != request_hash(ModelRequest("sim-2", messages))
    assert request_hash(request) != request_hash(ModelRequest("sim-1", messages[::-1]))
    assert request_hash(request) != request_hash(ModelRequest("sim-1", messages, "json_object"))


@pytest.mark.parametrize(
    "model", [FakeModelGateway(), RecordReplayModelGateway(FakeModelGateway())]
)
def test_offline_model_gateway_contract(model: ModelGateway) -> None:
    request = ModelRequest("sim", (ModelMessage("user", "synthetic test"),), "json_object")

    async def complete_twice() -> tuple[ModelResponse, ModelResponse]:
        return await model.complete(request), await model.complete(request)

    first, second = asyncio.run(complete_twice())
    assert first == second
    assert json.loads(first.content)["result"].startswith("simulated-")
    assert first.input_tokens == 2
    assert first.output_tokens > 0


def test_recording_serves_concurrent_repeats_and_replays_offline() -> None:
    request = ModelRequest("sim", (ModelMessage("user", "sample"),))
    gateway = CountingGateway()
    recording = RecordReplayModelGateway(gateway)

    async def call_in_parallel() -> tuple[ModelResponse, ModelResponse]:
        first, second = await asyncio.gather(
            recording.complete(request), recording.complete(request)
        )
        return first, second

    first, second = asyncio.run(call_in_parallel())
    assert first == second
    assert gateway.calls == 1

    replay = RecordReplayModelGateway(recordings=recording.recordings)
    assert asyncio.run(replay.complete(request)) == first
    with pytest.raises(RecordingNotFound):
        asyncio.run(replay.complete(ModelRequest("missing", request.messages)))
    assert gateway.calls == 1

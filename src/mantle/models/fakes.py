import json

from mantle.models.protocol import ModelRequest, ModelResponse
from mantle.models.replay import request_hash


class FakeModelGateway:
    async def complete(self, request: ModelRequest) -> ModelResponse:
        sample = f"simulated-{request_hash(request)[:12]}"
        content = (
            json.dumps({"result": sample}) if request.response_format == "json_object" else sample
        )
        return ModelResponse(
            content=content,
            input_tokens=sum(len(message.content.split()) for message in request.messages),
            output_tokens=len(content.split()),
        )

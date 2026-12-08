from typing import Annotated, Literal

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, TypeAdapter, ValidationError


class Connect(BaseModel):
    type: Literal["connect"] = "connect"
    version: Literal[4]
    device_id: str = Field(min_length=1)


class Heartbeat(BaseModel):
    type: Literal["heartbeat"] = "heartbeat"


class Inventory(BaseModel):
    type: Literal["inventory"] = "inventory"
    os: str = Field(min_length=1)
    capabilities: list[str]


DeviceFrame = Annotated[Connect | Heartbeat | Inventory, Field(discriminator="type")]
_FRAME = TypeAdapter[DeviceFrame](DeviceFrame)

app = FastAPI(title="Mantle device simulator")


@app.websocket("/device/v4")
async def device_link(socket: WebSocket) -> None:
    await socket.accept()
    device_id: str | None = None
    try:
        while True:
            message = await socket.receive()
            if message["type"] == "websocket.disconnect":
                return
            try:
                frame = _FRAME.validate_json(message.get("text") or "")
            except ValidationError:
                await socket.close(code=1008, reason="Invalid device frame")
                return

            if isinstance(frame, Connect) and device_id is None:
                device_id = frame.device_id
            elif isinstance(frame, Connect) or device_id is None:
                await socket.close(code=1008, reason="Send one connect frame first")
                return

            await socket.send_json({"type": "ack", "event": frame.type, "device_id": device_id})
    except WebSocketDisconnect:
        return

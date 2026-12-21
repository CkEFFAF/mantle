"""Deterministic, network-free HTTP peer for exercising real MCP sessions."""

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from mantle.fabric.connector_discovery import DiscoveryRequest, DiscoveryResponse

TOOL = {
    "name": "read",
    "description": "remote description",
    "inputSchema": {
        "type": "object",
        "properties": {"item": {"type": "string"}},
        "required": ["item"],
        "additionalProperties": False,
    },
}


class Peer:
    def __init__(self) -> None:
        self.listing = asyncio.Event()
        self.ready = asyncio.Event()
        self.ready.set()
        self.methods: list[str] = []
        self.sent: list[object] = []
        self.fail = False

    @asynccontextmanager
    async def request(self, request: DiscoveryRequest) -> AsyncIterator[DiscoveryResponse]:
        assert request.headers["Authorization"] == "Bearer fake-bearer"
        if request.before_send is not None:
            await request.before_send()
        message = json.loads(request.body)
        method = message["method"]
        assert (request.before_send is not None) == (method == "tools/call")
        self.methods.append(method)
        result: dict[str, object] = {}
        if method == "initialize":
            result = {
                "protocolVersion": "2025-06-18",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "offline", "version": "1"},
            }
        if method == "tools/list":
            self.listing.set()
            await self.ready.wait()
            result = {"tools": [TOOL]}
        if method == "tools/call":
            self.sent.append(message["params"])
            if self.fail:
                raise RuntimeError("private peer response")
            result = {"content": [{"type": "text", "text": "external content"}]}

        async def body() -> AsyncIterator[bytes]:
            if "id" in message:
                yield json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": result}).encode()

        yield DiscoveryResponse(
            200 if "id" in message else 202, (("content-type", "application/json"),), body()
        )

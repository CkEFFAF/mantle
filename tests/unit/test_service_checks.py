"""Trying SimpleTex and arXiv tells a bad key, a busy service and a dead line apart."""

import pytest
from httpx2 import AsyncClient, ConnectError, MockTransport, Request, Response

from mantle.research.formulas import Formula, simpletex
from mantle.research.service_checks import check_arxiv, check_formulas

KEY = "synthetic-formula-key"
READ = {"status": True, "res": {"latex": "x+1=2", "conf": 0.9}}


@pytest.mark.parametrize(
    ("reply", "state"),
    [
        (Response(200, json=READ), "ok"),
        (Response(401), "invalid"),
        (Response(429), "busy"),
        (Response(500), "unreachable"),
        (None, "unreachable"),
    ],
)
async def test_formula_service(reply: Response | None, state: str) -> None:
    def respond(request: Request) -> Response:
        assert request.headers["token"] == KEY and b"WEBP" in request.content
        if reply is None:
            raise ConnectError("offline")
        return reply

    async with AsyncClient(transport=MockTransport(respond)) as http:

        async def recognize(picture: bytes, key: str) -> Formula | None:
            return await simpletex(picture, key, client=http)

        assert await check_formulas(KEY, recognize) == state
        assert await check_formulas(None, recognize) == "unset"


@pytest.mark.parametrize(
    ("reply", "state"),
    [
        (Response(200), "ok"),
        (Response(301, headers={"location": "https://arxiv.org/abs/1706.03762"}), "ok"),
        (Response(302, headers={"location": "https://portal.example/login"}), "unreachable"),
        (Response(429), "busy"),
        (Response(503), "unreachable"),
        (None, "unreachable"),
    ],
)
async def test_arxiv(reply: Response | None, state: str) -> None:
    def respond(request: Request) -> Response:
        assert request.url.host == "export.arxiv.org"
        if reply is None:
            raise ConnectError("offline")
        return reply

    async with AsyncClient(transport=MockTransport(respond)) as http:
        assert await check_arxiv(http) == state

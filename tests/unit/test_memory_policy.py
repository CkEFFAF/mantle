from uuid import UUID

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from httpx2 import ASGITransport, AsyncClient

from mantle.auth.principal import _issue_principal
from mantle.core.errors import MantleError
from mantle.core.principal import Principal, PrincipalKind
from mantle.core.tenancy import TenantContext
from mantle.gateway import authentication
from mantle.gateway.routes import memory_policy
from mantle.substrate.memory_policy import MemoryPolicy, StaleMemoryPolicy
from mantle.substrate.protocol import UnitOfWork

ALICE = UUID(int=1001)
BOB = UUID(int=1002)
INITIAL = MemoryPolicy(
    automatic_extraction=True, maintenance_hour=3, decay_observations=False, version=0
)


class PolicyStore:
    def __init__(self) -> None:
        self.policies: dict[UUID, MemoryPolicy] = {}

    async def get(self, ctx: TenantContext) -> MemoryPolicy:
        return self.policies.get(ctx.user_id, INITIAL)

    async def save(
        self, ctx: TenantContext, policy: MemoryPolicy, *, work: UnitOfWork | None = None
    ) -> MemoryPolicy:
        if (await self.get(ctx)).version != policy.version:
            raise StaleMemoryPolicy
        saved = policy.model_copy(update={"version": policy.version + 1})
        self.policies[ctx.user_id] = saved
        return saved


async def test_memory_settings_are_authenticated_validated_and_owner_scoped() -> None:
    app = FastAPI()
    memory_policy.install(app)
    store = PolicyStore()
    principals = {
        "alice": _issue_principal(
            kind=PrincipalKind.SESSION, user_id=ALICE, session_id=UUID(int=1)
        ),
        "bob": _issue_principal(kind=PrincipalKind.SESSION, user_id=BOB, session_id=UUID(int=2)),
        "token": _issue_principal(kind=PrincipalKind.PAT, user_id=ALICE, token_id=UUID(int=3)),
    }

    async def resolve(request: Request) -> Principal | None:
        return principals.get(request.headers.get("test-viewer", ""))

    @app.exception_handler(MantleError)
    async def error(_request: Request, exc: MantleError) -> JSONResponse:
        return JSONResponse({"code": exc.code}, status_code=exc.status_code)

    app.dependency_overrides[authentication.resolve_principal] = resolve
    app.dependency_overrides[memory_policy._store] = lambda: store
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        url = "/v1/memory/settings"
        alice = {"test-viewer": "alice"}
        body = {
            **INITIAL.model_dump(),
            "automatic_extraction": False,
            "maintenance_hour": 5,
            "audit_retention_days": 365,
        }
        for headers in ({}, {"test-viewer": "token"}):
            assert (await client.get(url, headers=headers)).status_code == 401
            assert (await client.put(url, headers=headers, json=body)).status_code == 401
        response = await client.get(url, headers=alice)
        assert response.status_code == 200
        assert response.headers["Cache-Control"] == "private, no-store"
        assert response.json() == INITIAL.model_dump()
        for extra in (
            {"maintenance_hour": 8},
            {"audit_retention_days": 30},
            {"owner_id": str(BOB)},
        ):
            invalid = await client.put(url, headers=alice, json={**body, **extra})
            assert invalid.status_code == 422
        saved = await client.put(url, headers=alice, json=body)
        assert saved.status_code == 200
        assert saved.json() == {**body, "version": 1}
        assert (await client.put(url, headers=alice, json=body)).status_code == 409
        assert (
            await client.get(url, headers={"test-viewer": "bob"})
        ).json() == INITIAL.model_dump()

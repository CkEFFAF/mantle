import ast
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core import context
from mantle.core.principal import Grant, Principal, PrincipalKind
from mantle.gateway.app import create_app
from mantle.gateway.authentication import CurrentPrincipal, resolve_principal
from mantle.gateway.fakes import FakeReadiness

_SOURCE = Path(__file__).resolve().parents[2] / "src" / "mantle"
_USER_ID = UUID(int=1)
_GROUP_ID = UUID(int=2)
_FORGED_GROUP_ID = UUID(int=3)


def _protected_app() -> FastAPI:
    app = create_app(readiness=FakeReadiness())

    @app.get("/test-protected")
    async def protected(principal: CurrentPrincipal) -> dict[str, str | tuple[str, ...]]:
        tenant = principal.tenant()
        assert context.user_id.get() == str(principal.user_id)
        expected_device = str(principal.device_id) if principal.device_id is not None else None
        assert context.device_id.get() == expected_device
        return {
            "user_id": str(tenant.user_id),
            "group_ids": tuple(map(str, tenant.group_ids)),
            "group_write_ids": tuple(map(str, tenant.group_write_ids)),
        }

    return app


def test_untrusted_code_cannot_construct_principal_with_an_arbitrary_issuer() -> None:
    with pytest.raises(TypeError, match="Only Mantle authentication"):
        Principal(_issuer=object(), kind=PrincipalKind.SESSION, user_id=_USER_ID)


def test_auth_derives_tenant_without_widening_the_principals_group_authority() -> None:
    grant = Grant(scope_pattern="project:research", ops=("read",))
    actor = _issue_principal(
        kind=PrincipalKind.PAT,
        user_id=_USER_ID,
        group_ids=(_GROUP_ID, _FORGED_GROUP_ID),
        group_write_ids=(_GROUP_ID,),
        token_id=UUID(int=4),
        grants=(grant,),
    )
    tenant = actor.tenant()
    assert tenant.user_id == actor.user_id == _USER_ID
    assert tenant.group_ids == actor.group_ids
    assert tenant.group_write_ids == actor.group_write_ids == (_GROUP_ID,)
    assert actor.grants == (grant,)
    with pytest.raises(ValueError, match="Writable groups"):
        _issue_principal(kind=PrincipalKind.SESSION, user_id=_USER_ID, group_write_ids=(_GROUP_ID,))


async def test_unauthenticated_request_cannot_supply_identity_or_groups() -> None:
    transport = ASGITransport(app=_protected_app())
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/test-protected", headers={"X-User-ID": str(_USER_ID)})
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthenticated"
    assert context.user_id.get() is None
    assert context.device_id.get() is None


@pytest.mark.parametrize("kind", [PrincipalKind.SESSION, PrincipalKind.DEVICE])
async def test_auth_identity_drives_tenant_even_with_forged_group_inputs(
    kind: PrincipalKind,
) -> None:
    app = _protected_app()
    actor = _issue_principal(
        kind=kind,
        user_id=_USER_ID,
        group_ids=(_GROUP_ID,),
        group_write_ids=(_GROUP_ID,),
        device_id=UUID(int=4) if kind is PrincipalKind.DEVICE else None,
        session_id=UUID(int=4) if kind is PrincipalKind.SESSION else None,
    )
    app.dependency_overrides[resolve_principal] = FakeAuth(actor).resolve_principal
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get(
            "/test-protected",
            params={"group_ids": str(_FORGED_GROUP_ID), "group_write_ids": str(_FORGED_GROUP_ID)},
            headers={"X-User-ID": str(UUID(int=99)), "X-Group-IDS": str(_FORGED_GROUP_ID)},
        )
    assert response.status_code == 200
    assert response.json() == {
        "user_id": str(_USER_ID),
        "group_ids": [str(_GROUP_ID)],
        "group_write_ids": [str(_GROUP_ID)],
    }
    assert context.user_id.get() is None
    assert context.device_id.get() is None


def test_application_source_keeps_principal_issuing_private_to_auth() -> None:
    private_names = {"_PRINCIPAL_ISSUER", "_issue_principal"}
    model = _SOURCE / "core" / "principal.py"
    offenders = []
    for path in _SOURCE.rglob("*.py"):
        if path == model or path.is_relative_to(_SOURCE / "auth"):
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
            if (
                isinstance(node, ast.alias | ast.Name | ast.Attribute)
                and _referenced_name(node) in private_names
            ):
                offenders.append(f"{path.relative_to(_SOURCE)}:{node.lineno}")
    assert offenders == [], "Principal-issuing internals are private to auth: " + ", ".join(
        offenders
    )


def test_application_derives_tenant_context_from_principal() -> None:
    model = _SOURCE / "core" / "principal.py"
    offenders = []
    for path in _SOURCE.rglob("*.py"):
        if path == model:
            continue
        nodes = tuple(ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))))
        constructors = {"TenantContext"} | {
            node.asname
            for node in nodes
            if isinstance(node, ast.alias) and node.name == "TenantContext" and node.asname
        }
        for node in nodes:
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name | ast.Attribute)
                and _referenced_name(node.func) in constructors
            ):
                offenders.append(f"{path.relative_to(_SOURCE)}:{node.lineno}")
    assert offenders == [], "Derive tenant context with Principal.tenant(): " + ", ".join(offenders)


def _referenced_name(node: ast.alias | ast.Name | ast.Attribute) -> str:
    if isinstance(node, ast.alias):
        return node.name
    if isinstance(node, ast.Name):
        return node.id
    return node.attr

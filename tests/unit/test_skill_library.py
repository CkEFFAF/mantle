"""Private skill lifecycle and caller boundaries with an in-process FastAPI client."""

from datetime import timedelta
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core.fakes import FakeClock
from mantle.core.principal import Grant, PrincipalKind
from mantle.core.settings import Settings
from mantle.core.tenancy import TenantContext
from mantle.gateway import authentication
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import skills
from mantle.gateway.skills import BUILTINS, DUTY_SKILLS
from mantle.learning.duties import DUTIES
from mantle.runtime.skill_library import SkillLibrary
from mantle.substrate.duties_protocol import DIAGNOSE
from mantle.substrate.skills_fakes import InMemorySkillStore
from mantle.substrate.skills_protocol import (
    InvalidSkill,
    SkillBinding,
    SkillConflict,
    SkillNotFound,
    check_catalog,
)

ALICE, BOB = TenantContext(UUID(int=1)), TenantContext(UUID(int=2))
FILE, BOT = UUID(int=3), UUID(int=4)
INPUT = {"name": "reading-plan", "body": "# private draft", "description": "private instructions"}
ROOT = "/v1/skills"


@pytest.fixture
def store():
    return InMemorySkillStore(BUILTINS)


@pytest.fixture
def service(store):
    ids = iter(UUID(int=i) for i in range(100, 200))
    return SkillLibrary(store, BUILTINS, FakeClock(), ids.__next__)


@pytest.fixture
async def gateway(service):
    app = create_app(Settings(features=frozenset({"m1", "m2"})), readiness=FakeReadiness())
    app.dependency_overrides[skills.library] = lambda: service

    def auth(owner=ALICE, kind=PrincipalKind.SESSION):
        principal = None
        if owner:
            principal = _issue_principal(
                kind=kind,
                user_id=owner.user_id,
                session_id=UUID(int=8) if kind is PrincipalKind.SESSION else None,
                token_id=UUID(int=9) if kind is PrincipalKind.PAT else None,
                grants=(Grant(f"user:{owner.user_id}", ("bots.read", "bots.write")),),
            )
        app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
            principal
        ).resolve_principal

    auth()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, auth


def test_shipped_skills_are_versioned_text_for_known_duties():
    catalog = check_catalog(BUILTINS)
    assert set(catalog) == {
        "mantle-learning",
        "mantle-research",
        "mantle-daily",
        "mantle-learning-visual",
    }
    assert set(DUTY_SKILLS) == set(DUTIES) | {DIAGNOSE}
    given = [skill for skills in DUTY_SKILLS.values() for skill in skills]
    assert all(DUTY_SKILLS.values())
    # The drawing guide is for one duty only, so it is not in the library.
    assert {row.name for row in given} - catalog.keys() == {"mantle-learning-drawing"}
    assert check_catalog({row.name: row for row in given})
    assert all(
        row.id is None and not row.files and row.source == "builtin"
        for row in (*catalog.values(), *given)
    )


async def test_service_owner_copy_attachments_and_versioning(service, store):
    store.files.add((ALICE.user_id, FILE))
    original = await service.create(ALICE, **INPUT, files=(FILE,), source="imported")
    assert "private" not in repr(original)
    key = str(original.id)
    with pytest.raises(SkillNotFound):
        await service.copy(BOB, key, "copy")
    with pytest.raises(SkillConflict):
        await service.copy(ALICE, key, "copy", version=2)
    copied = await service.copy(ALICE, key, "copy", version=1)
    assert copied.source == "user" and copied.id != original.id and copied.files == (FILE,)
    assert copied.body == original.body
    with pytest.raises(SkillConflict):
        await service.create(ALICE, **INPUT)
    service.clock.advance(timedelta(minutes=2))
    changed = await service.update(ALICE, key, 1, name="updated", description="new", files=())
    assert changed.files == () and changed.created_at == original.created_at
    assert changed.updated_at == service.clock.now() and changed.version == 2
    assert changed.body == original.body and changed.source == "imported"
    with pytest.raises(SkillConflict):
        await service.delete(ALICE, key, 1)
    store.files.clear()
    assert (await service.get(ALICE, str(copied.id))).files == ()
    await service.delete(ALICE, key, 2)
    with pytest.raises(SkillNotFound):
        await service.get(ALICE, key)


async def test_service_prevents_renaming_into_reserved_namespace_and_changing_active_grants(
    service, store
):
    store.bots.add((ALICE.user_id, BOT))
    row = await service.create(ALICE, **INPUT)
    key = str(row.id)
    for name in ("mantle-learning", "mantle-future", "../name", "X", "a--b"):
        with pytest.raises(InvalidSkill):
            await service.update(ALICE, key, 1, name=name)
    await store.set_bindings(ALICE, BOT, (SkillBinding(skill_id=row.id),), service.clock.now())
    with pytest.raises(SkillConflict):
        await service.update(ALICE, key, 1, body="new")
    with pytest.raises(SkillConflict):
        await service.delete(ALICE, key, 1)
    assert (await service.get(ALICE, key)) == row
    await store.set_bindings(ALICE, BOT, (), service.clock.now())
    assert (await service.update(ALICE, key, 1, body="new")).version == 2


async def test_skill_routes_list_minimum_copy_edit_remove(gateway, store):
    client, _ = gateway
    store.files.add((ALICE.user_id, FILE))
    listing = await client.get(ROOT)
    assert listing.status_code == 200 and "no-store" in listing.headers["cache-control"]
    assert {item["name"] for item in listing.json()} == BUILTINS.keys()
    assert all("body" not in row and "files" not in row for row in listing.json())
    builtin = ROOT + "/mantle-research"
    shipped = (await client.get(builtin)).json()
    assert shipped["source"] == "builtin" and shipped["id"] is None
    assert (await client.delete(builtin + "?version=1")).status_code == 409
    patch = {"version": 1, "body": "replacement", "files": [str(FILE)]}
    assert (await client.patch(builtin, json=patch)).status_code == 409
    copied = await client.post(builtin + "/copy", json={"name": "my-lab"})
    assert copied.status_code == 201
    data = copied.json()
    assert data["source"] == "user" and data["body"] == shipped["body"] and data["version"] == 1
    path = ROOT + "/" + data["id"]
    result = await client.patch(path, json=patch)
    assert result.status_code == 200 and result.json()["files"] == [str(FILE)]
    assert result.json()["version"] == 2 and "no-store" in result.headers["cache-control"]
    assert (await client.patch(path, json=patch)).status_code == 409
    assert (await client.get(builtin)).json() == shipped
    assert (await client.delete(path + "?version=2")).status_code == 204
    assert (await client.get(path)).status_code == 404


async def test_foreign_skills_and_files_are_unavailable(gateway, store):
    client, auth = gateway
    result = await client.post(ROOT, json=INPUT | {"source": "imported"})
    assert result.status_code == 201
    path = ROOT + "/" + result.json()["id"]
    assert (await client.get(path)).json()["source"] == "imported"
    assert (await client.post(ROOT, json=INPUT)).status_code == 409
    store.files.add((ALICE.user_id, FILE))
    auth(BOB)
    assert "private" not in (await client.get(ROOT)).text
    for denial in (
        await client.get(path),
        await client.post(path + "/copy", json={"name": "acopy"}),
        await client.patch(path, json={"version": 1, "body": "private draft"}),
        await client.delete(path + "?version=1"),
        await client.post(ROOT, json=INPUT | {"files": [str(FILE)]}),
    ):
        assert denial.status_code == 404 and "private" not in denial.text
    assert (await client.post(ROOT, json=INPUT)).status_code == 201


async def test_invalid_imports_and_edits_are_never_reflected(gateway):
    client, _ = gateway
    for bad in (
        {"source": "builtin"},
        {"name": "mantle-role"},
        {"body": "private " * 3000},
        {"body": " "},
        {"description": " "},
        {"name": "private.."},
        {"files": [str(FILE)] * 2},
        {"files": ["../../private"]},
        {"url": "https://private.invalid"},
        {"private field": "private"},
        {"path": "private"},
    ):
        result = await client.post(ROOT, json=INPUT | bad)
        assert result.status_code == 422 and "private" not in result.text
    path = ROOT + "/" + (await client.post(ROOT, json=INPUT)).json()["id"]
    for change in ({}, {"version": True}, {"body": None}, {"source": "user"}):
        bad = await client.patch(path, json={"version": 1} | change)
        assert bad.status_code == 422 and "private" not in bad.text
    assert (await client.post(path + "/copy", json={"version": 1})).status_code == 422
    assert (await client.delete(path)).status_code == 422


async def test_all_management_routes_require_an_owner_session(gateway):
    client, auth = gateway
    path = ROOT + "/mantle-learning"
    for owner, kind in (
        (None, PrincipalKind.SESSION),
        (ALICE, PrincipalKind.PAT),
        (ALICE, PrincipalKind.AGENT),
    ):
        auth(owner, kind)
        for denial in (
            await client.get(ROOT),
            await client.get(path),
            await client.post(ROOT, json=INPUT),
            await client.post(path + "/copy", json={"name": "copy"}),
            await client.patch(path, json={"version": 1, "body": "private"}),
            await client.delete(path + "?version=1"),
        ):
            assert denial.status_code == 401 and "private" not in denial.text

"""Keep SDK-visible operations tied to the gateway's PAT authentication chain."""

from collections.abc import Iterator

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute

from mantle.core.grants import GrantOperation
from mantle.gateway.authentication import current_principal, require_browser, require_step_up
from mantle.gateway.routes import account, device_files, devices, memory, records, tasks


def _dependencies(root: Dependant) -> Iterator[object]:
    for child in root.dependencies:
        yield child.call
        yield from _dependencies(child)


def test_advertised_pat_operations_accept_token_authentication() -> None:
    expected = {
        "account.read": {"GET /v1/me"},
        "devices.read": {
            "GET /v1/devices",
            "GET /v1/devices/{device_id}",
            "GET /v1/devices/{device_id}/capabilities",
            "GET /v1/devices/{device_id}/events",
            "GET /v1/devices/{device_id}/inventory",
        },
        "files.read": {
            "GET /v1/devices/{device_id}/files",
            "GET /v1/devices/{device_id}/files/content",
            "GET /v1/devices/{device_id}/files/download",
            "GET /v1/devices/{device_id}/files/stat",
            "POST /v1/devices/{device_id}/files/search",
        },
        "files.write": {
            "POST /v1/devices/{device_id}/files/folder",
            "PUT /v1/devices/{device_id}/files/content",
        },
        "tasks.read": {
            "GET /v1/tasks",
            "GET /v1/tasks/{task_id}",
            "GET /v1/tasks/{task_id}/runs",
            "GET /v1/runs/{run_id}",
        },
        "records.read": {
            "POST /v1/records/query",
            "GET /v1/records/{record_id}",
            "GET /v1/records/{record_id}/history",
        },
        "records.write": {"POST /v1/records"},
        "memory.recall": {"GET /v1/memory", "POST /v1/memory/recall"},
        "memory.write": {"POST /v1/memory"},
    }
    actual: dict[str, set[str]] = {}
    for module in (account, device_files, devices, memory, records, tasks):
        for route in module.router.routes:
            if not isinstance(route, APIRoute):
                continue
            grant = (route.openapi_extra or {}).get("x-mantle-grant")
            if grant is None:
                continue
            assert grant in GrantOperation
            dependencies = list(_dependencies(route.dependant))
            assert current_principal in dependencies
            assert require_browser not in dependencies and require_step_up not in dependencies
            for method in route.methods:
                actual.setdefault(grant, set()).add(f"{method} {route.path}")
    assert actual == expected

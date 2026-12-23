"""The device page shows the client that is running, not the one that enrolled the device."""

from types import SimpleNamespace

import pytest

from mantle.gateway.routes.devices import _client_version


@pytest.mark.parametrize(
    ("inventory", "shown"),
    [
        ({"system": {"client_version": "0.2.0"}}, "0.2.0"),
        ({}, "0.1.0"),
        ({"system": None}, "0.1.0"),
        ({"system": {"client_version": "<b>"}}, "0.1.0"),
        ({"system": {"client_version": 2}}, "0.1.0"),
    ],
)
def test_client_version_follows_the_inventory(inventory: object, shown: str) -> None:
    device = SimpleNamespace(inventory=inventory, client_version="0.1.0")
    assert _client_version(device) == shown  # type: ignore[arg-type]

"""Keep the shared OpenCode Go catalog in step with the provider's public list.

The list is read from one fixed address without any credential, so no user's account or
custom address can influence what other users of the instance see.
"""

import asyncio
import logging
from collections.abc import Sequence
from datetime import datetime, timedelta

import httpx2
from fastapi import FastAPI

from mantle.models.go_catalog import ADAPTER, merge
from mantle.substrate.providers_protocol import (
    CatalogModel,
    InstanceProviderStore,
    ProviderAccount,
)

LIST_URL = "https://opencode.ai/inference/go/v1/models"
_FRESH_FOR = timedelta(hours=6)
_RETRY_AFTER = timedelta(minutes=10)
_TIMEOUT = httpx2.Timeout(8.0, connect=5.0)
_LOGGER = logging.getLogger(__name__)


async def _read(client: httpx2.AsyncClient) -> object:
    reply = await client.get(LIST_URL, headers={"User-Agent": "Mantle"}, timeout=_TIMEOUT)
    return reply.json() if reply.status_code == 200 else None


async def refresh_go_catalog(app: FastAPI, catalog: InstanceProviderStore, now: datetime) -> None:
    """Read the list once; on any failure the catalog stays as it was."""
    app.state.go_catalog_asked = now
    shared: httpx2.AsyncClient | None = getattr(app.state, "provider_http", None)
    try:
        if shared is not None:
            body = await _read(shared)
        else:
            async with httpx2.AsyncClient() as client:
                body = await _read(client)
    except (httpx2.HTTPError, ValueError):
        _LOGGER.warning("The OpenCode Go model list could not be read")
        return
    for row in merge(body, await catalog.list_models(), now):
        await catalog.upsert_model(row)


def keep_go_catalog(
    app: FastAPI,
    catalog: InstanceProviderStore,
    accounts: Sequence[ProviderAccount],
    models: Sequence[CatalogModel],
    now: datetime,
) -> None:
    """Refresh behind the reader's back once the list is old; the next read shows the result."""
    if not any(account.adapter == ADAPTER for account in accounts):
        return
    ages = [now - m.refreshed_at for m in models if m.adapter == ADAPTER and m.info.get("listed")]
    if ages and min(ages) < _FRESH_FOR:
        return
    asked: datetime | None = getattr(app.state, "go_catalog_asked", None)
    if asked is not None and now - asked < _RETRY_AFTER:
        return
    app.state.go_catalog_asked = now
    task = asyncio.create_task(_quietly(app, catalog, now), name="mantle-go-catalog")
    app.state.go_catalog_task = task  # Held so that the task is not collected half way.


async def _quietly(app: FastAPI, catalog: InstanceProviderStore, now: datetime) -> None:
    try:
        await refresh_go_catalog(app, catalog, now)
    except Exception as error:
        _LOGGER.warning("The OpenCode Go catalog was not updated: %s", type(error).__name__)

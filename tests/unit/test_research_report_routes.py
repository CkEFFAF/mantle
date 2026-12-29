"""Offline HTTP and scheduler tests for deterministic research reports."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID

from mantle.core.fakes import FakeClock
from mantle.gateway.report_jobs import ReportWake, check_embeds, sweep
from mantle.gateway.routes import research_boards, research_reports
from mantle.research.reports import Reports
from mantle.substrate.protocol import Owner
from mantle.substrate.research_reports_fakes import InMemoryReportStore
from mantle.substrate.research_reports_protocol import DraftRef
from tests.unit.test_research_boards import setup_board
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, OTHER, RUN, SCOPE


async def service_for(api):
    store, spec = await setup_board(api)
    boards = api.app.dependency_overrides[research_boards.boards]()
    reports = Reports(InMemoryReportStore(), boards, api.lab.clock, api.lab.next_id)
    api.app.dependency_overrides[research_reports.reports] = lambda: reports
    return reports, store, spec


async def test_report_route_grants_and_local_period(api):
    service, _, _ = await service_for(api)
    service.store.zones[ME.user_id] = "Asia/Shanghai"
    api.token("experiments.write")
    body = {"scope": SCOPE, "period": "this"}
    result = await api.client.post("reports/generate", json=body)
    assert result.status_code == 200, result.text
    assert result.json()["period_start"] == "2025-12-28T16:00:00Z"
    api.token("experiments.read")
    listing = await api.client.get("reports", params=body)
    assert listing.json() == [result.json()]
    assert listing.headers["cache-control"] == "no-store"
    assert (await api.client.post("reports/generate", json=body)).status_code == 403
    api.browser(OTHER)
    assert (await api.client.get("reports", params=body)).status_code == 404
    assert (await api.client.post("reports/generate", json=body)).status_code == 404


async def test_only_authorized_full_draft_updates_refs_and_stale_is_sent_once(api):
    service, store, spec = await service_for(api)
    snap = await service.boards.freeze(ME, SCOPE, "table", spec)
    doc = api.lab.next_id()
    ref = DraftRef("snapshot", snap.id)
    service.store.documents.add((ME.user_id, SCOPE, doc))
    service.store.targets[ME.user_id, SCOPE, "table", snap.code] = ref
    api.token("experiments.read")
    body = {"scope": SCOPE, "text": "secret prose {{table:" + snap.code + "}}"}
    preview = await api.client.post("drafts/check", json=body)
    assert preview.status_code == 200
    assert "secret prose" not in preview.text
    assert preview.json()["materials"][0]["status"] == "current"
    body["doc_id"] = str(doc)
    assert (await api.client.post("drafts/check", json=body)).status_code == 403
    assert not await service.store.draft_refs(ME, SCOPE, doc)
    api.token("experiments.read", "experiments.write")
    assert (await api.client.post("drafts/check", json=body)).status_code == 200
    assert await service.store.draft_refs(ME, SCOPE, doc) == (ref,)
    await check_embeds(service, ME, SCOPE)
    assert service.store.notices == []
    store.metrics[ME.user_id, SCOPE, RUN]["acc"][3] = 0.9
    await check_embeds(service, ME, SCOPE)
    await check_embeds(service, ME, SCOPE)
    assert service.store.notices == [("research.snapshot.stale", snap.id)]
    api.browser(OTHER)
    denial = await api.client.post("drafts/check", json=body)
    assert denial.status_code == 404 and "secret prose" not in denial.text


async def test_periodic_sweep_checks_drafts_and_writes_no_report(api):
    """The bots write the weekly report now (0027); nobody asked for the old list of events."""
    service, store, spec = await service_for(api)
    snap = await service.boards.freeze(ME, SCOPE, "table", spec)
    doc = api.lab.next_id()
    service.store.documents.add((ME.user_id, SCOPE, doc))
    service.store.targets[ME.user_id, SCOPE, "table", snap.code] = DraftRef("snapshot", snap.id)
    await service.check(ME, SCOPE, "{{table:" + snap.code + "}}", doc)
    store.metrics[ME.user_id, SCOPE, RUN]["acc"][3] = 0.9
    service.clock = FakeClock(datetime(2026, 1, 5, 0, 14, tzinfo=UTC))
    work = SimpleNamespace(projects=AsyncMock(return_value=[(ME.user_id, SCOPE, "Asia/Shanghai")]))
    assert await sweep(service, work) == service.clock.now() + timedelta(hours=1)
    await sweep(service, work)
    assert service.store.notices == [("research.snapshot.stale", snap.id)]
    assert await service.reports(ME, SCOPE) == []


def test_research_wake_coalesces_only_owned_scopes():
    wake = ReportWake()
    for owner in (ME.user_id, ME.user_id, UUID(int=42)):
        event = SimpleNamespace(type="research.run.ended", scope_id=SCOPE, owner=Owner.user(owner))
        wake.receive(SimpleNamespace(event=event))
    assert wake.pending == {(ME.user_id, SCOPE)}
    assert wake.signal.is_set()

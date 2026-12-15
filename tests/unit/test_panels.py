"""Sidebar preferences remain separate from task and approval versions."""

from uuid import UUID

import pytest
from pydantic import ValidationError

from mantle.core.clock import SystemClock
from mantle.core.tenancy import TenantContext
from mantle.panels.service import PanelService
from mantle.substrate.events_fakes import InMemoryEventLog
from mantle.substrate.panels_fakes import InMemoryPanelStore
from mantle.substrate.panels_protocol import (
    KINDS,
    Panel,
    PanelConfig,
    PanelLayout,
    PanelUpdate,
    Sidebar,
)


def test_legacy_sidebar_preserves_template_order_and_deduplicates_aliases():
    layout = PanelLayout.stored(["devices", "notes", "drafts", "unknown", "tasks", "files"])
    assert [p.panel for p in layout.panels if p.config.visible] == [
        "tasks",
        "questions",
        "triggers",
        "devices",
        "records",
        "files",
    ]
    assert len(layout.panels) == len(KINDS)
    assert PanelLayout.stored(layout.model_dump(mode="json")["panels"]).revision == layout.revision
    assert PanelLayout(panels=layout.panels[::-1]).revision != layout.revision


def test_reject_unsupported_filters_plugins_and_unknown_fields():
    layout = PanelLayout.stored([])
    for invalid in (
        Panel(panel="custom", config=PanelConfig()),
        Panel(panel="tasks", config=PanelConfig(record_type="note")),
    ):
        with pytest.raises(ValidationError):
            PanelLayout(
                panels=tuple(invalid if p.panel == invalid.panel else p for p in layout.panels)
            )
    for value in ({"record_type": "script"}, {"visible": 1}, {"url": "https://example.test"}):
        with pytest.raises(ValidationError):
            PanelConfig.model_validate(value)


async def test_m5_without_library_cannot_save_a_files_only_sidebar():
    clock = SystemClock()
    store = InMemoryPanelStore(InMemoryEventLog(clock))
    service = PanelService(store, clock, files=False)
    ctx = TenantContext(user_id=UUID(int=123))
    bot = UUID(int=124)
    layout = PanelLayout.stored([])
    store.snapshots[ctx.user_id, bot] = Sidebar(
        bot_id=bot, layout=layout, revision_id=layout.revision
    )
    change = PanelUpdate(
        revision_id=layout.revision,
        panels=tuple(
            Panel(panel=p.panel, config=p.config.model_copy(update={"visible": p.panel == "files"}))
            for p in layout.panels
        ),
    )
    with pytest.raises(ValueError, match="No available panel"):
        await service.configure(ctx, bot, change)
    assert (await service.read(ctx, bot)).layout == layout

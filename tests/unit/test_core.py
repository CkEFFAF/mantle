from datetime import UTC, datetime, timedelta
from uuid import RFC_4122

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from mantle.core.fakes import FakeClock
from mantle.core.ids import UUID7Source
from mantle.core.settings import Settings


def test_fake_clock_advances_from_fixed_start() -> None:
    start = datetime(2026, 8, 1, tzinfo=UTC)
    clock = FakeClock(start)
    clock.advance(timedelta(minutes=2))
    assert clock.now() == start + timedelta(minutes=2)


@given(st.lists(st.integers(min_value=-100, max_value=100), min_size=1, max_size=100))
def test_uuid7_order_survives_simultaneous_ids_and_clock_adjustments(offsets: list[int]) -> None:
    clock = FakeClock()
    source = UUID7Source(clock, randbits=lambda _bits: 19)
    identifiers = []
    for offset in offsets:
        clock.advance(timedelta(milliseconds=offset))
        identifiers.append(source())

    assert identifiers == sorted(set(identifiers))
    assert all(value.version == 7 and value.variant == RFC_4122 for value in identifiers)


def test_uuid7_embeds_the_clock_timestamp() -> None:
    clock = FakeClock(datetime(1970, 1, 1, 0, 0, 1, 234000, tzinfo=UTC))
    assert UUID7Source(clock)().int >> 80 == 1234


def test_settings_read_namespaced_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MANTLE_PORT", "8100")
    monkeypatch.setenv("MANTLE_DATABASE_URL", "postgresql://mantle_app@localhost/mantle")
    config = Settings()
    assert config.port == 8100
    assert config.database_url is not None
    assert config.database_url.get_secret_value().endswith("/mantle")


def test_settings_reject_non_postgres(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MANTLE_DATABASE_URL", "sqlite:///data.sqlite")
    with pytest.raises(ValidationError):
        Settings()


def test_settings_errors_omit_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for url in ("mysql://test:FAKE_PASSWORD@db/", "postgresql://test:FAKE_PASSWORD@[bad]/"):
        monkeypatch.setenv("MANTLE_DATABASE_URL", url)
        with pytest.raises(ValidationError) as error:
            Settings()
        assert "FAKE_PASSWORD" not in str(error.value)

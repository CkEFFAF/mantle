from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import JsonValue


class Clock(Protocol):
    def now(self) -> datetime: ...


class IdSource(Protocol):
    def __call__(self) -> UUID: ...


type JsonObject = dict[str, JsonValue]

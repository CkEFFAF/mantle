"""The owner reads, corrects and confirms what is noted about a device (0011 §3.1)."""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from mantle.core.errors import ErrorCode, MantleError
from mantle.core.protocol import Clock
from mantle.core.secret_text import holds_secret
from mantle.substrate.device_notes import PostgresDeviceNoteStore
from mantle.substrate.device_notes_protocol import (
    MAX_BODY,
    MAX_TITLE,
    DeviceNote,
    NoteConflict,
    NoteKind,
    NoteMissing,
    TooManyNotes,
)

from ..authentication import BrowserPrincipal, identity_database
from .devices import _ERRORS, _READ_ERRORS, RegistryDependency, _get_device

router = APIRouter(prefix="/v1/devices", tags=["devices"])
_OPEN = {"x-mantle-idempotent": False}
_WRITE_ERRORS = {**_READ_ERRORS, 409: _ERRORS[409] | {"description": "The note has changed"}}


class DeviceNoteReply(BaseModel):
    id: UUID
    kind: NoteKind
    title: str
    text: str
    confirmed: bool
    """Written or confirmed by the owner; told to every bot at the start of its work."""
    author_bot_id: UUID | None
    author: str | None
    version: int
    checked_at: datetime


class WriteNote(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: NoteKind
    title: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_TITLE)
    ]
    text: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=MAX_BODY)
    ] = Field(repr=False)

    @field_validator("title", "text")
    @classmethod
    def plain(cls, value: str) -> str:
        if "\x00" in value:
            raise ValueError("Unsupported characters")
        return value


class EditNote(WriteNote):
    version: Annotated[int, Field(strict=True, ge=1)]


def _reply(note: DeviceNote) -> DeviceNoteReply:
    return DeviceNoteReply(
        id=note.id,
        kind=note.kind,
        title=note.title,
        text=note.body,
        confirmed=note.confirmed,
        author_bot_id=note.author_bot_id,
        author=note.author_name,
        version=note.version,
        checked_at=note.checked_at,
    )


def _missing() -> MantleError:
    return MantleError(ErrorCode.NOT_FOUND, "Device note unavailable", status_code=404)


def _draft(request: Request, device_id: UUID, note_id: UUID, body: WriteNote) -> DeviceNote:
    if holds_secret(body.title) or holds_secret(body.text):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED,
            "Leave out passwords, tokens and keys",
            status_code=422,
            details={"reason": "secret"},
        )
    clock: Clock = request.app.state.device_clock
    now = clock.now()
    version = body.version if isinstance(body, EditNote) else 1
    title = " ".join(body.title.split())
    try:
        return DeviceNote(
            note_id, device_id, body.kind, title, body.text, True, None, None, version, now, now
        )
    except ValueError:
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid device note", status_code=422
        ) from None


@router.get("/{device_id}/notes", responses=_READ_ERRORS)
async def device_notes(
    device_id: UUID,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    registry: RegistryDependency,
) -> list[DeviceNoteReply]:
    await _get_device(registry, principal, device_id)
    store = PostgresDeviceNoteStore(await identity_database(request))
    response.headers["Cache-Control"] = "no-store"
    return [_reply(n) for n in await store.of_device(principal.tenant(), device_id)]


@router.post("/{device_id}/notes", status_code=201, openapi_extra=_OPEN, responses=_WRITE_ERRORS)
async def add_device_note(
    device_id: UUID, body: WriteNote, request: Request, principal: BrowserPrincipal
) -> DeviceNoteReply:
    store = PostgresDeviceNoteStore(await identity_database(request))
    note = _draft(request, device_id, request.app.state.device_ids(), body)
    try:
        return _reply(await store.add(principal.tenant(), note))
    except NoteMissing:
        raise _missing() from None
    except NoteConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "Another note has this title", status_code=409
        ) from None
    except TooManyNotes:
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "Too many notes on this device",
            status_code=409,
            details={"reason": "too_many"},
        ) from None


@router.put("/{device_id}/notes/{note_id}", openapi_extra=_OPEN, responses=_WRITE_ERRORS)
async def edit_device_note(
    device_id: UUID, note_id: UUID, body: EditNote, request: Request, principal: BrowserPrincipal
) -> DeviceNoteReply:
    """Saving a bot's note, changed or not, confirms it."""
    store = PostgresDeviceNoteStore(await identity_database(request))
    try:
        return _reply(
            await store.edit(principal.tenant(), _draft(request, device_id, note_id, body))
        )
    except NoteMissing:
        raise _missing() from None
    except NoteConflict:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "The note has changed", status_code=409
        ) from None


@router.delete(
    "/{device_id}/notes/{note_id}", status_code=204, openapi_extra=_OPEN, responses=_READ_ERRORS
)
async def remove_device_note(
    device_id: UUID, note_id: UUID, request: Request, principal: BrowserPrincipal
) -> Response:
    store = PostgresDeviceNoteStore(await identity_database(request))
    if not await store.remove(principal.tenant(), device_id, note_id):
        raise _missing()
    return Response(status_code=204)

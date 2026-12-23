"""The notes of a device: what one bot found out, the next one starts with (0011 §3.1).

A bot's note is an observation of a device, so it reaches other bots as external text and only
when they ask for it. What every run is told unasked is that notes exist, in Mantle's own words,
and what the owner wrote or confirmed.
"""

from collections.abc import Awaitable, Callable, Mapping
from datetime import datetime, timedelta
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource
from mantle.core.secret_text import holds_secret
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.device_notes_protocol import (
    MAX_BODY,
    MAX_NOTES,
    MAX_TITLE,
    NOTE_KINDS,
    DeviceNote,
    DeviceNoteStore,
    NoteKind,
    NoteLocked,
    NoteMissing,
    TooManyNotes,
)

from .protocol import DeviceBridge, DeviceView
from .tools import DEVICE_NOTE, DEVICE_NOTES, Tool, ToolContext, ToolError, ToolResult, switched_off

type Facts = Callable[[TenantContext], Awaitable[Mapping[UUID, str]]]
"""One line on the system of each device, as its client reported it."""

OLD = timedelta(days=30)
SHOWN_CHARS = 24_000
OPENING_CHARS = 1_500
SECRET = (
    "This looks like it holds a password, token or key. Leave it out; say where it is kept instead."
)


def allowed(bot: Bot, found: list[DeviceView]) -> list[DeviceView]:
    """The owner's devices, or only the ones the bot was limited to."""
    return [d for d in found if d.id in bot.allowed_devices] if bot.allowed_devices else found


async def find_device(bridge: DeviceBridge, call: ToolContext, raw: JsonValue) -> DeviceView:
    wanted = str(raw).strip().lower()
    available = allowed(call.bot, list(await bridge.devices(call.tenant)))
    for device in available:
        if str(device.id) == wanted:
            return device
    for device in available:
        if call.check_run is None and device.name.lower() == wanted:
            return device
    raise ToolError("No such device; call devices.list")


def _head(note: DeviceNote, now: datetime) -> str:
    who = "confirmed by the owner" if note.confirmed else f"noted by {note.author_name or 'a bot'}"
    old = "; may be out of date, check before relying on it" if now - note.checked_at > OLD else ""
    return f"- [{note.kind}] {note.title} ({who}, {note.checked_at:%Y-%m-%d}{old})"


def build_note_tools(
    *, bridge: DeviceBridge, notes: DeviceNoteStore, facts: Facts, clock: Clock, ids: IdSource
) -> list[Tool]:
    async def read(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        device = await find_device(bridge, call, args["device"])
        rows = await notes.of_device(call.tenant, device.id)
        if (title := args.get("title")) is not None:
            rows = [n for n in rows if n.title.lower() == str(title).strip().lower()]
            if not rows:
                raise ToolError("No note with this title")
        now = clock.now()
        system = (await facts(call.tenant)).get(device.id) or "not reported"
        lines = [f"{device.name} ({device.id})", f"System: {system}"]
        room = SHOWN_CHARS
        for note in rows:
            room -= len(note.body)
            lines.append(_head(note, now))
            lines.append(note.body if room >= 0 else "  (give this title to read it)")
        if not rows:
            lines.append("No notes yet. Save what you find out with device.note.")
        return ToolResult("\n".join(lines), trust="untrusted", references=(f"device:{device.id}",))

    async def write(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        device = await find_device(bridge, call, args["device"])
        title, body = " ".join(str(args["title"]).split()), str(args["text"]).strip()
        if holds_secret(title) or holds_secret(body):
            raise ToolError(SECRET)
        now = clock.now()
        try:
            note = DeviceNote(
                ids(),
                device.id,
                cast(NoteKind, args["kind"]),
                title,
                body,
                False,
                call.bot.id,
                call.bot.name[:100],
                1,
                now,
                now,
            )
        except ValueError:
            raise ToolError("Give a title and a text") from None
        try:
            saved = await notes.observe(call.tenant, note)
        except NoteLocked:
            raise ToolError(
                "The owner wrote or confirmed the note with this title. Use another title, and "
                "tell the owner if theirs is no longer right."
            ) from None
        except TooManyNotes:
            raise ToolError(
                f"This device has {MAX_NOTES} notes. Update one of them instead."
            ) from None
        except NoteMissing:
            raise ToolError("No such device; call devices.list") from None
        return ToolResult("Updated the note." if saved.version > 1 else "Saved the note.")

    device_arg: dict[str, JsonValue] = {"type": "string", "minLength": 1, "maxLength": 100}
    title_arg: dict[str, JsonValue] = {"type": "string", "minLength": 1, "maxLength": MAX_TITLE}
    return [
        Tool(
            DEVICE_NOTES,
            "Read what is already known about a device: its system and what the owner and other "
            "bots noted, such as where software is installed and known problems. Read this before "
            "you work on a device or look around on it.",
            {
                "type": "object",
                "properties": {"device": device_arg, "title": title_arg},
                "required": ["device"],
                "additionalProperties": False,
            },
            "read",
            read,
            verbatim=True,
        ),
        Tool(
            DEVICE_NOTE,
            "Note something lasting about a device for every bot that works on it later: install "
            "paths, how to use an environment, where data is, a known problem and its fix. The "
            "same title replaces an earlier note. Not for passing states, and never passwords, "
            "tokens or keys.",
            {
                "type": "object",
                "properties": {
                    "device": device_arg,
                    "kind": {"type": "string", "enum": [*NOTE_KINDS]},
                    "title": title_arg,
                    "text": {"type": "string", "minLength": 1, "maxLength": MAX_BODY},
                },
                "required": ["device", "kind", "title", "text"],
                "additionalProperties": False,
            },
            "memory.write",
            write,
        ),
    ]


async def opening(
    ctx: TenantContext, bot: Bot, *, bridge: DeviceBridge, notes: DeviceNoteStore
) -> str:
    """What a run is told at the start. Holds no text written by a bot or a device."""
    if switched_off(bot, DEVICE_NOTES):
        return ""
    counts = await notes.counts(ctx)
    if not counts:
        return ""
    known = [d.id for d in allowed(bot, list(await bridge.devices(ctx))) if counts.get(d.id)]
    if not known:
        return ""
    listed = ", ".join(f"{key} ({counts[key]})" for key in known[:20])
    lines = [
        f"There are notes about these devices: {listed}. Before you work on one of them, read "
        f"its notes with {DEVICE_NOTES} instead of finding everything out again."
    ]
    room = OPENING_CHARS
    for note in await notes.confirmed(ctx, known):
        text = f"- {note.device_id}: {note.title}: {note.body}"
        if len(text) > room:
            continue
        if room == OPENING_CHARS:
            lines.append("The owner's own notes:")
        room -= len(text)
        lines.append(text)
    return "\n".join(lines)

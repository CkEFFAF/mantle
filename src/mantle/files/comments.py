"""Versioned private threads. Suggestions never change content until the owner accepts."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Literal
from uuid import UUID

from mantle.core.protocol import JsonObject
from mantle.core.trust import origin
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.jobs_protocol import JobDraft
from mantle.substrate.library_protocol import (
    Comment,
    CommentStatus,
    Conflict,
    Invalid,
    LibraryUnit,
    Missing,
)
from mantle.substrate.protocol import Owner, UnitOfWork

from .anchors import Match
from .comment_targets import (
    TARGET,
    CommentTarget,
    DeviceAccess,
    DeviceTarget,
    LibraryTarget,
    Replacement,
    Selection,
    Source,
    Sources,
    identity,
)
from .device import DeviceFileService
from .service import Library

SUGGEST = "comment.suggest"
type Commit = Callable[[UnitOfWork | None], Awaitable[Comment]]
type Action = Literal["edit", "resolve", "accept", "reject", "delete"]


@dataclass(frozen=True, slots=True)
class Located:
    row: Comment
    location: Match | None
    can_accept: bool
    page: int | None = None
    offset: int | None = None
    reconcile: bool = False


def _valid(value: str, *, allow_empty: bool = False) -> str:
    if (not allow_empty and not value.strip()) or "\0" in value or len(value) > 8000:
        raise Invalid
    return value


def current_target(row: Comment) -> CommentTarget:
    target = TARGET.validate_python(row.target)
    if isinstance(target, DeviceTarget):
        return DeviceTarget(device_id=target.device_id, path=target.path)
    if isinstance(target, LibraryTarget):
        return LibraryTarget(library_item=target.library_item)
    return target


def _check_open(row: Comment, expected: int) -> None:
    if row.version != expected or row.status != "open":
        raise Conflict


def _text(row: Comment) -> bool:
    return row.anchor.get("kind") in ("text", "yjs")


def locate(source: Source, row: Comment) -> Located:
    if (
        isinstance(source.target, DeviceTarget)
        and row.status == "open"
        and row.suggestion
        and row.suggestion.get("result") == source.revision
    ):
        # The confirmed device replacement already landed. The only remaining
        # operation is to finish the receipt, not to locate or write the old text.
        return Located(row, None, True, reconcile=True)
    match = source.locate(row)
    original = TARGET.validate_python(row.target)
    if row.status == "open" and match is None:
        row = replace(row, status="orphaned")
    can_accept = bool(
        row.kind == "suggestion"
        and row.status == "open"
        and match
        and not match.distance
        and _text(row)
        and source.text is not None
        and source.text[match.start : match.end] == row.anchor.get("quote")
        and row.suggestion
        and row.suggestion.get("replacement") != row.anchor.get("quote")
    )
    if row.suggestion and "transfer" in row.suggestion:
        can_accept = can_accept and row.suggestion["base"] == source.revision
    if isinstance(original, LibraryTarget) and source.item:
        can_accept = (
            can_accept
            and isinstance(source.target, LibraryTarget)
            and source.target.version == source.item.current_version_id
        )
    # A duplicate remaining elsewhere after a deletion must never become a silent write.
    if (
        can_accept
        and match
        and not source.document
        and source.text is not None
        and source.revision != _anchor_revision(row)
    ):
        left = source.text[: match.start]
        right = source.text[match.end :]
        prefix = str(row.anchor.get("prefix", ""))
        suffix = str(row.anchor.get("suffix", ""))
        quote = str(row.anchor["quote"])
        if (
            not row.anchor.get("unique")
            or source.text.find(quote) != source.text.rfind(quote)
            or not ((prefix and left.endswith(prefix)) or (suffix and right.startswith(suffix)))
        ):
            can_accept = False
    if match and source.text is not None and row.anchor.get("kind") == "text":
        raw = source.text[: match.start].encode("utf-8-sig" if source.bom else "utf8")
        page = len(raw) // 65536
        first = page * 65536
        while first < len(raw) and raw[first] & 192 == 128:
            first += 1
        local = len(raw[first:].decode("utf8" if first else "utf-8-sig"))
        return Located(row, match, can_accept, page, local)
    return Located(row, match, can_accept)


def _anchor_revision(row: Comment) -> str:
    return str(row.anchor.get("revision", ""))


class Comments:
    def __init__(self, lib: Library, access: DeviceAccess | None = None) -> None:
        self.lib = lib
        self.sources = Sources(lib, access)

    def _event(self, row: Comment, action: str, source: Source) -> EventDraft:
        is_bot = action == "created" and row.author_kind == "bot"
        return EventDraft(
            Owner.user(self.lib.user),
            EventActor("bot", row.author_id, "agent")
            if is_bot
            else EventActor("user", self.lib.user, "session"),
            f"comment.{action}",
            {"comment_id": str(row.id), "version": row.version},
            scope_id=source.item.scope_id if source.item else f"user:{self.lib.user}",
            trust="untrusted",
            provenance=origin("file", f"comment:{row.id}"),
        )

    async def _find(self, key: UUID) -> Comment:
        async with self.lib.store.transaction(self.lib.ctx) as tx:
            return await tx.comment(key)

    async def read(self, key: UUID, *, text: bool = False) -> tuple[Comment, Source]:
        row = await self._find(key)
        source = await self.sources.load(current_target(row), text=text)
        if source.key != row.target_key:
            raise Missing
        return row, source

    async def list(
        self, target: CommentTarget, after: UUID | None, limit: int
    ) -> tuple[Source, list[Located]]:
        if not 1 <= limit <= 51:
            raise Invalid
        async with self.lib.store.transaction(self.lib.ctx) as tx:
            rows = await tx.comments(identity(target), after, limit)
        source = await self.sources.load(
            target, text=any(_text(row) for row in rows), probe=bool(rows)
        )
        located = await asyncio.to_thread(lambda: [locate(source, row) for row in rows])
        return source, located

    async def create(
        self,
        target: CommentTarget,
        body: str,
        selection: Selection | None,
        *,
        replacement: str | None = None,
        thread_root: UUID | None = None,
        mention: UUID | None = None,
        prepared: Source | None = None,
        work: UnitOfWork | None = None,
    ) -> Comment:
        if (selection is None) == (thread_root is None):
            raise Invalid
        if isinstance(target, LibraryTarget) and target.version is None:
            raise Invalid
        if isinstance(target, DeviceTarget) and not (target.version or target.content_hash):
            raise Invalid
        source = prepared or await self.sources.load(
            target,
            text=bool(selection and selection.kind in ("text", "yjs")),
            probe=bool(selection),
        )
        anchor = await asyncio.to_thread(source.capture, selection) if selection else None
        if anchor is not None:
            anchor["revision"] = source.revision
        if source.key != identity(target):
            raise Missing
        if mention:
            if (
                not anchor
                or replacement is not None
                or not source.item
                or anchor["kind"] not in ("text", "yjs")
                or isinstance(source.target, LibraryTarget)
                and source.target.version != source.item.current_version_id
            ):
                raise Invalid
            anchor["bot_id"] = str(mention)
        return await self._insert(source, body, anchor, replacement, thread_root, None, None, work)

    async def reply_from_bot(
        self,
        source: Source,
        root: Comment,
        bot: UUID,
        body: str,
        replacement: str | None,
        work: UnitOfWork | None,
    ) -> Comment:
        if root.anchor.get("bot_id") != str(bot) or root.version != 1 or root.thread_root:
            raise Conflict
        return await self._insert(source, body, None, replacement, root.id, bot, root.version, work)

    async def _insert(
        self,
        source: Source,
        body: str,
        anchor: JsonObject | None,
        replacement: str | None,
        root: UUID | None,
        bot: UUID | None,
        expected: int | None,
        work: UnitOfWork | None,
    ) -> Comment:
        lib = self.lib
        async with lib.store.transaction(lib.ctx, write=True, work=work) as tx:
            await source.check(tx)
            target = source.target.model_dump(mode="json")
            if root:
                parent = await tx.comment(root)
                if parent.thread_root or parent.target_key != source.key:
                    raise Missing
                _check_open(parent, expected if expected is not None else parent.version)
                if bot and parent.bot_status != "pending":
                    raise Conflict
                anchor = parent.anchor
                target = parent.target
            if not anchor:
                raise Invalid
            if replacement is not None:
                if anchor.get("kind") not in ("text", "yjs") or replacement == anchor.get("quote"):
                    raise Invalid
                _valid(replacement, allow_empty=True)
            now = lib.clock.now()
            comment_id = UUID(str(anchor["reply_id"])) if bot else lib.ids()
            if not root and anchor.get("bot_id"):
                anchor["reply_id"] = str(lib.ids())
            row = Comment(
                id=comment_id,
                target_key=source.key,
                item_id=source.item.id if source.item else None,
                target=target,
                anchor=anchor,
                thread_root=root,
                author_kind="bot" if bot else "user",
                author_id=bot or lib.user,
                body=_valid(body),
                kind="comment" if replacement is None else "suggestion",
                suggestion=None if replacement is None else {"replacement": replacement},
                status="open",
                bot_status="pending" if not root and anchor.get("bot_id") else None,
                version=1,
                created_at=now,
                updated_at=now,
            )
            await tx.save_comment(row, self._event(row, "created", source))
            if root and bot:
                await tx.finish_comment_bot(root, True)
            if not root and anchor.get("bot_id"):
                await tx.enqueue(
                    JobDraft(
                        "interactive",
                        SUGGEST,
                        now,
                        f"{SUGGEST}:{lib.user}:{row.id}",
                        lib.user,
                        {"comment": str(row.id)},
                        max_attempts=2,
                    ),
                    now,
                )
            return row

    async def _open_parent(self, tx: LibraryUnit, row: Comment) -> None:
        if row.thread_root:
            parent = await tx.comment(row.thread_root)
            if parent.status != "open" or parent.target_key != row.target_key:
                raise Conflict

    def _leased(self, data: JsonObject) -> bool:
        return int(str(data.get("until", 0))) > self.lib.clock.now().timestamp()

    async def _transfer(
        self,
        writer: DeviceFileService,
        device: DeviceTarget,
        row: Comment,
        source: Source,
        plan: Replacement,
        start: int,
        reserve: Callable[[Commit], Awaitable[Comment]] | None,
    ) -> Comment:
        # The lease outlasts the bounded transfer. The transfer ID is stable
        # across restarts. A distinct attempt ID fences stale finalizers.
        async def acquire(work: UnitOfWork | None) -> Comment:
            async with self.lib.store.transaction(self.lib.ctx, write=True, work=work) as tx:
                current = await tx.comment(row.id)
                _check_open(current, row.version)
                await self._open_parent(tx, current)
                pending = await tx.pending_device_acceptance(row.thread_root or row.id)
                data = current.suggestion
                if (
                    not data
                    or data != row.suggestion
                    or current.target_key != source.key
                    or self._leased(data)
                ):
                    raise Conflict
                if pending and (
                    pending != row.id
                    or data.get("base") != source.revision
                    or data.get("result") != plan.digest
                    or data.get("start") != start
                ):
                    raise Conflict
                intent = replace(
                    current,
                    suggestion={
                        **data,
                        "base": source.revision,
                        "result": plan.digest,
                        "start": start,
                        "transfer": data["transfer"] if pending else str(self.lib.ids()),
                        "attempt": str(self.lib.ids()),
                        "until": int(self.lib.clock.now().timestamp()) + 300,
                    },
                )
                await tx.reserve_device_acceptance(intent)
                return intent

        intent = await reserve(acquire) if reserve else await acquire(None)
        assert (
            intent.suggestion
            and row.suggestion
            and plan.device_bytes is not None
            and device.content_hash
        )
        try:
            async with asyncio.timeout(240):
                await writer.write(
                    device.path,
                    device.content_hash,
                    plan.device_bytes,
                    UUID(str(intent.suggestion["transfer"])),
                    restart="transfer" in row.suggestion,
                )
        except Exception:
            # A completed failure may be retried immediately. A hard process
            # exit leaves the lease in place. Recovery may always acknowledge
            # the exact result digest without starting a second transfer.
            async with self.lib.store.transaction(self.lib.ctx, write=True) as tx:
                current = await tx.comment(row.id)
                if current.suggestion == intent.suggestion and current.version == intent.version:
                    await tx.reserve_device_acceptance(
                        replace(intent, suggestion={**intent.suggestion, "until": 0})
                    )
            raise
        return intent

    async def prepare_change(
        self,
        key: UUID,
        version: int,
        action: Action,
        *,
        body: str | None = None,
        replacement: str | None = None,
        revision: str | None = None,
        start: int | None = None,
        reserve: Callable[[Commit], Awaitable[Comment]] | None = None,
    ) -> Commit:
        """Plan local writes. For confirmed devices, persist the intent and
        transfer outside any transaction, then return a fenced finalizer.
        """
        accepting = action == "accept"
        row, source = await self.read(key, text=accepting)
        if row.version != version:
            raise Conflict
        if action in ("edit", "delete") and (
            row.author_kind != "user" or row.author_id != self.lib.user
        ):
            raise Missing
        if action != "delete":
            _check_open(row, version)
        if action in ("accept", "reject") and row.kind != "suggestion":
            raise Invalid
        if action == "resolve" and row.kind != "comment":
            raise Invalid
        status: CommentStatus = row.status
        plan = None
        device = source.target if isinstance(source.target, DeviceTarget) else None
        intended = row
        if accepting:
            located = await asyncio.to_thread(locate, source, row)
            if not located.can_accept or not row.suggestion or start is None:
                raise Conflict
            if located.reconcile:
                if (
                    revision not in (row.suggestion["base"], source.revision)
                    or start != row.suggestion["start"]
                ):
                    raise Conflict
            else:
                if (
                    not located.location
                    or revision != source.revision
                    or start != located.location.start
                ):
                    raise Conflict
                plan = await self.sources.plan(
                    source, located.location, str(row.suggestion["replacement"])
                )
            if device:
                if not self.sources.access:
                    raise Missing
                writer = await self.sources.access(device.device_id, device.path, True)
                if plan:
                    intended = await self._transfer(
                        writer, device, row, source, plan, start, reserve
                    )
            status = "accepted"
        elif action == "resolve":
            status = "resolved"
        elif action == "reject":
            status = "rejected"
        elif action == "edit":
            if body is None or (
                replacement is not None
                and (not row.suggestion or replacement == row.anchor["quote"])
            ):
                raise Invalid
            row = replace(row, body=_valid(body))
            if replacement is not None:
                row = replace(
                    row, suggestion={"replacement": _valid(replacement, allow_empty=True)}
                )
        elif action != "delete":
            raise Invalid

        async def commit(work: UnitOfWork | None) -> Comment:
            async with self.lib.store.transaction(self.lib.ctx, write=True, work=work) as tx:
                await source.check(tx)
                current = await tx.comment(key)
                if current.version != version or current.target_key != source.key:
                    raise Conflict
                if device:
                    pending = await tx.pending_device_acceptance(row.thread_root or row.id)
                    if pending and (
                        pending != key
                        or action not in ("accept", "reject")
                        or current.suggestion != intended.suggestion
                    ):
                        raise Conflict
                    if pending and action == "reject":
                        assert current.suggestion
                        if (
                            self._leased(current.suggestion)
                            or source.revision == current.suggestion["result"]
                        ):
                            raise Conflict
                if action == "delete":
                    await tx.delete_comment(row, self._event(row, "deleted", source))
                    return row
                await self._open_parent(tx, current)
                if device and accepting:
                    if (
                        not pending
                        or not current.suggestion
                        or (not plan and current.suggestion.get("result") != source.revision)
                    ):
                        raise Conflict
                elif plan:
                    await self.sources.commit(tx, source, plan)
                updated = replace(
                    row, version=row.version + 1, updated_at=self.lib.clock.now(), status=status
                )
                if action in ("accept", "reject") and row.suggestion:
                    updated = replace(
                        updated, suggestion={"replacement": row.suggestion["replacement"]}
                    )
                event = self._event(updated, "updated" if action == "edit" else "resolved", source)
                await tx.save_comment(updated, event)
                return updated

        return commit

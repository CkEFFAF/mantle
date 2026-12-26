"""Device work: the bridge bots use, direct invocation, folder grants and approvals."""

import asyncio
from collections.abc import Awaitable, Callable
from copy import copy
from datetime import datetime
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints
from starlette.requests import HTTPConnection

from mantle.automation.approval_replies import interpret
from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.protocol import Clock, IdSource
from mantle.core.tenancy import TenantContext
from mantle.fabric.links import DeviceLinks, DeviceUnavailable, InvokeEvent
from mantle.runtime.devices import DeviceOffline, DeviceView, InvokeOutcome, LogSink
from mantle.runtime.placement import Candidate
from mantle.runtime.protocol import ProgressSink
from mantle.runtime.transfer import TransferFailed, copy_path
from mantle.substrate.actions import device_action
from mantle.substrate.actions_protocol import ActionUnavailable
from mantle.substrate.database import CONNECTION_ERRORS, Database
from mantle.substrate.device_access import PostgresDeviceAccessStore
from mantle.substrate.device_access_protocol import (
    SDK_ACCESS,
    AccessNotFound,
    Approval,
    ApprovalClass,
    ApprovalStatus,
    FolderGrant,
    InvalidPath,
    OpClass,
    normal_path,
)
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.devices_protocol import CapabilityAd
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.events_protocol import EventActor, EventDraft
from mantle.substrate.protocol import Owner
from mantle.substrate.sync import PostgresDeviceSync
from mantle.substrate.sync_protocol import Dispatch
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.tasks_protocol import owns_run_lease

from .access_grants import grant_access
from .authentication import BrowserPrincipal, identity_database, require_step_up

router = APIRouter(tags=["device work"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Device, grant or approval unavailable"},
    409: {"model": ErrorEnvelope, "description": "The device refused or the approval is decided"},
    422: {"model": ErrorEnvelope, "description": "Invalid request"},
    503: {"model": ErrorEnvelope, "description": "The device is offline"},
}
_PLAIN = {"x-mantle-idempotent": False}
Op = Annotated[
    str, StringConstraints(pattern=r"^(system\.info|files\.(list|read|write)|shell\.exec)$")
]


class LinkBridge:
    """Reach devices through this process's device links."""

    def __init__(
        self,
        links: Callable[[], DeviceLinks | None],
        database: Database,
        clock: Clock,
        *,
        dispatch_ids: IdSource | None = None,
    ) -> None:
        self._find_links = links
        self._file_guard: Callable[[], Awaitable[None]] | None = None
        self._dispatch_ids = dispatch_ids
        self._pending: set[tuple[UUID, int]] = set()
        self._sync = PostgresDeviceSync(database, clock)
        self._clock = clock
        events = PostgresEventLog(database, clock)
        self._registry = PostgresDeviceRegistry(database, events)
        self._tasks = PostgresTaskStore(database, events)
        self._events = events

    def with_file_guard(self, guard: Callable[[], Awaitable[None]]) -> "LinkBridge":
        scoped = copy(self)
        scoped._file_guard = guard
        return scoped

    def receiving(self, run_id: UUID, epoch: int) -> bool:
        return (run_id, epoch) in self._pending

    async def candidates(self, ctx: TenantContext, ids: tuple[UUID, ...]) -> tuple[Candidate, ...]:
        links = self._find_links()
        found = []
        now = self._clock.now()
        for option in await self._registry.placement_options(ctx, ids, now):
            local = links.online(ctx.user_id, option.id) if links else None
            features = option.live_features if local is None else local
            ads = option.ads
            if "jobs.v1" in features and not any(ad.capability == "compute.job" for ad in ads):
                ads.append(CapabilityAd("compute.job", 1, {}, {"mode": "ask"}, "ok", now))
            found.append(
                Candidate(
                    option.id,
                    ctx.user_id,
                    bool(features),
                    features,
                    tuple(ads),
                    option.labels,
                    remote=local is None and bool(features),
                )
            )
        return tuple(found)

    async def owned(self, ctx: TenantContext, device_id: UUID) -> DeviceView | None:
        device = await self._registry.get(ctx, device_id)
        if device is None or device.owner_id != ctx.user_id or device.revoked_at is not None:
            return None
        links = self._find_links()
        features = None if links is None else links.online(ctx.user_id, device.id)
        return DeviceView(device.id, device.name, features is not None, features or frozenset())

    async def devices(self, ctx: TenantContext) -> list[DeviceView]:
        found = await self._registry.list_devices(ctx, limit=100)
        views = []
        for device in found:
            if device.revoked_at is not None:
                continue
            links = self._find_links()
            features = None if links is None else links.online(ctx.user_id, device.id)
            views.append(
                DeviceView(device.id, device.name, features is not None, features or frozenset())
            )
        return views

    async def invoke(
        self,
        ctx: TenantContext,
        device_id: UUID,
        op: str,
        args: dict[str, JsonValue],
        *,
        run_id: UUID,
        timeout_s: float,
        on_log: LogSink | None = None,
        on_progress: ProgressSink | None = None,
        lease_epoch: int | None = None,
    ) -> InvokeOutcome:
        links = self._find_links()
        if links is None:
            raise DeviceOffline

        fenced = False

        async def current(*, reply: bool = False) -> bool:
            nonlocal fenced
            if fenced:
                return False
            if lease_epoch is None:
                return True
            run = await self._tasks.get_run(ctx, run_id)
            valid = (
                run is not None
                and run.lease_epoch == lease_epoch
                and run.lease_expires_at is not None
                and run.device_id in (None, device_id)
                and owns_run_lease(run, run, self._clock.now())
            )
            if not valid and reply:
                fenced = True
                await self._events.append(
                    ctx,
                    EventDraft(
                        Owner.user(ctx.user_id),
                        EventActor("system", None, "internal"),
                        "outbox.fenced",
                        {
                            "user_id": str(ctx.user_id),
                            "run_id": str(run_id),
                            "device_id": str(device_id),
                            "lease_epoch": lease_epoch,
                        },
                    ),
                )
            return valid

        if not await current():
            raise DeviceOffline

        async def listen(event: InvokeEvent) -> None:
            if event.kind == "progress" and on_progress and event.percent is not None:
                if await current(reply=True):
                    await on_progress(event.percent)
            elif on_log is not None and event.message and await current(reply=True):
                await on_log(event.level or "info", event.message)

        dispatch = None
        deadline = asyncio.get_running_loop().time() + timeout_s
        if (
            self._dispatch_ids
            and lease_epoch
            and (op == "compute.job" or (op == "shell.exec" and args.get("job_step") is True))
            and "outbox" in (links.online(ctx.user_id, device_id) or ())
        ):
            latest = await self._tasks.get_run(ctx, run_id)
            step = latest.checkpoint.get("next_step") if latest else None
            if type(step) is not int:
                raise DeviceOffline
            dispatch = Dispatch(self._dispatch_ids(), run_id, device_id, lease_epoch, step)
            if not await self._sync.arm(ctx, dispatch, self._clock.now()):
                raise DeviceOffline
            args = {**args, "dispatch_id": str(dispatch.id)}

        async def delivery(bound: Dispatch) -> InvokeOutcome:
            # During a disconnect the supervisor waits without extending the lease.
            while asyncio.get_running_loop().time() < deadline and await current():
                receipt = await self._sync.outcome(ctx, bound, self._clock.now())
                if receipt is not None and await current(reply=True):
                    return InvokeOutcome(True, receipt)
                await asyncio.sleep(0.5)
            raise DeviceOffline

        if dispatch:
            self._pending.add((dispatch.run_id, dispatch.epoch))
        try:
            try:
                meter = (
                    links.transfer_meter(ctx.user_id, device_id)
                    if isinstance(links, DeviceLinks) and op in ("files.read", "files.write")
                    else None
                )
                result = await links.invoke(
                    ctx.user_id,
                    device_id,
                    op,
                    args,
                    run_id=run_id,
                    timeout_s=timeout_s,
                    listener=listen,
                    lease_epoch=lease_epoch,
                    before_send=self._file_guard
                    if op == "files.write" and args.get("mode") != "abort"
                    else None,
                )
            except DeviceUnavailable:
                if dispatch:
                    return await delivery(dispatch)
                raise DeviceOffline from None
            except TimeoutError:
                return InvokeOutcome(False, None, "timeout", "The device did not answer in time")
            if not await current(reply=True):
                raise DeviceOffline
            if result.ok:
                if dispatch:
                    return await delivery(dispatch)
                return InvokeOutcome(True, result.data, measured=meter)
            error = result.error
            return InvokeOutcome(
                False,
                None,
                None if error is None else error.code.value,
                None if error is None else error.message,
            )
        finally:
            if dispatch:
                self._pending.discard((dispatch.run_id, dispatch.epoch))


async def bridge(request: HTTPConnection) -> LinkBridge:
    database = await identity_database(request)
    state = request.app.state
    return LinkBridge(
        lambda: getattr(state, "device_links", None),
        database,
        request.app.state.work_clock,
    )


async def access_store(request: Request) -> PostgresDeviceAccessStore:
    return PostgresDeviceAccessStore(await identity_database(request))


Bridge = Annotated[LinkBridge, Depends(bridge)]
Access = Annotated[PostgresDeviceAccessStore, Depends(access_store)]


class DeviceInvokeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    op: Op
    args: dict[str, JsonValue] = Field(default_factory=dict)
    timeout_s: float = Field(default=120, gt=0, le=3600)


class DeviceInvokeReply(BaseModel):
    ok: bool
    data: JsonValue = None
    error_code: str | None = None
    error: str | None = None
    logs: list[str] = Field(default_factory=list)


DevicePath = Annotated[str, StringConstraints(min_length=1, max_length=1024)]


class TransferBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    from_device: UUID
    from_path: DevicePath
    to_device: UUID
    to_path: DevicePath
    overwrite: bool = False


class TransferReply(BaseModel):
    path: str
    bytes: int


class FolderGrantBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    root: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    op_class: OpClass
    bot_id: UUID | None = None


class FolderGrantReply(BaseModel):
    id: UUID
    device_id: UUID
    root: str
    op_class: OpClass
    bot_id: UUID | None
    uses_left: int | None
    created_at: datetime


class ApprovalReply(BaseModel):
    id: UUID
    device_id: UUID | None
    bot_id: UUID
    task_id: UUID | None
    op: str
    op_class: ApprovalClass
    path: str
    detail: dict[str, JsonValue]
    status: ApprovalStatus
    remember: bool
    message_id: UUID | None
    created_at: datetime
    decided_at: datetime | None
    run_id: UUID | None = None
    action: dict[str, JsonValue] | None = None
    summary: str | None = None
    estimate: dict[str, JsonValue] | None = None
    tainted_by: list[str] = Field(default_factory=list)
    expires_at: datetime | None = None
    decided_via: str | None = None


class ApprovalText(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
    approval_ids: list[UUID] = Field(min_length=1, max_length=200)
    message_id: UUID | None = None


class ReplyOutcome(BaseModel):
    result: Literal["clarify", "approved", "denied"]
    approval_id: UUID | None = None


class ApproveBody(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    remember: bool = False


class ApprovalDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["once", "always", "deny"]


def _grant(grant: FolderGrant) -> FolderGrantReply:
    return FolderGrantReply(
        id=grant.id,
        device_id=grant.device_id,
        root=grant.root,
        op_class=grant.op_class,
        bot_id=grant.bot_id,
        uses_left=grant.uses_left,
        created_at=grant.created_at,
    )


def approval_reply(approval: Approval) -> ApprovalReply:
    return ApprovalReply(
        id=approval.id,
        device_id=approval.device_id,
        bot_id=approval.bot_id,
        task_id=approval.task_id,
        op=approval.op,
        op_class=approval.op_class,
        path=approval.path,
        detail=approval.detail if approval.review is None else {},
        run_id=approval.run_id,
        action=approval.review.action if approval.review else None,
        summary=approval.review.summary if approval.review else None,
        estimate=approval.review.estimate if approval.review else None,
        tainted_by=list(approval.review.tainted_by) if approval.review else [],
        expires_at=approval.review.expires_at if approval.review else None,
        decided_via=approval.decided_via,
        status=approval.status,
        remember=approval.remember,
        message_id=approval.message_id,
        created_at=approval.created_at,
        decided_at=approval.decided_at,
    )


def _missing(what: str = "Device unavailable") -> NoReturn:
    raise MantleError(ErrorCode.NOT_FOUND, what, status_code=404) from None


async def _own_device(found: LinkBridge, ctx: TenantContext, device_id: UUID) -> DeviceView:
    device = await found.owned(ctx, device_id)
    if device is None:
        _missing()
    return device


@router.post(
    "/v1/devices/{device_id}/invoke",
    openapi_extra={**_PLAIN, "x-mantle-confirm": "shell.exec"},
    responses=_ERRORS,
)
async def invoke(
    device_id: UUID,
    body: DeviceInvokeBody,
    request: Request,
    principal: BrowserPrincipal,
    found: Bridge,
    confirm: Annotated[
        str | None,
        Header(
            alias="X-Mantle-Confirm",
            description="M4 requires shell.exec when invoking a shell command.",
        ),
    ] = None,
) -> DeviceInvokeReply:
    """Run an operation on your own device with explicit command confirmation in M4."""
    ctx = principal.tenant()
    await _own_device(found, ctx, device_id)
    database = await identity_database(request)
    logs: list[str] = []

    async def keep(level: str, message: str) -> None:
        if len(logs) < 500:
            logs.append(f"[{level}] {message}")

    ids: IdSource = request.app.state.work_ids
    run = ids()
    clock: Clock = request.app.state.work_clock
    if database.action_ids is not None and body.op == "shell.exec":
        allowed = confirm == "shell.exec"
        try:
            async with database.unit_of_work(ctx) as unit:
                if allowed:
                    await device_action(
                        database, ctx, device_id, body.op, run, clock.now(), work=unit
                    )
                await PostgresEventLog(database, clock).append(
                    ctx,
                    EventDraft(
                        owner=Owner("user", ctx.user_id),
                        actor=EventActor("user", ctx.user_id, "session"),
                        type="permission.decided",
                        payload={
                            "user_id": str(ctx.user_id),
                            "device_id": str(device_id),
                            "category": "shell.exec",
                            "rule": "owner",
                            "tainted": False,
                            "result": "allowed" if allowed else "denied",
                        },
                    ),
                    uow=unit,
                )
        except (*CONNECTION_ERRORS, ActionUnavailable):
            raise MantleError(
                ErrorCode.SERVICE_UNAVAILABLE, "Command history unavailable", status_code=503
            ) from None
        if not allowed:
            raise MantleError(ErrorCode.APPROVAL_REQUIRED, "Confirm this command", status_code=403)
    if body.op == "files.write" and body.args.get("mode") not in ("stage", "abort"):
        await device_action(database, ctx, device_id, body.op, run, clock.now())
    try:
        outcome = await found.invoke(
            ctx, device_id, body.op, body.args, run_id=run, timeout_s=body.timeout_s, on_log=keep
        )
    except DeviceOffline:
        raise MantleError(
            ErrorCode.DEVICE_UNAVAILABLE, "The device is offline", status_code=503
        ) from None
    return DeviceInvokeReply(
        ok=outcome.ok,
        data=outcome.data,
        error_code=outcome.error_code,
        error=outcome.error,
        logs=logs,
    )


@router.post("/v1/device-transfers", openapi_extra=_PLAIN, responses=_ERRORS)
async def transfer(
    body: TransferBody, request: Request, principal: BrowserPrincipal, found: Bridge
) -> TransferReply:
    """Copy a file between two of your devices; the gateway relays it without keeping it."""
    ctx = principal.tenant()
    source = await _own_device(found, ctx, body.from_device)
    target = await _own_device(found, ctx, body.to_device)
    if not (source.online and target.online):
        raise MantleError(ErrorCode.DEVICE_UNAVAILABLE, "A device is offline", status_code=503)
    ids: IdSource = request.app.state.work_ids
    run = ids()
    await device_action(
        await identity_database(request),
        ctx,
        target.id,
        "files.write",
        run,
        request.app.state.work_clock.now(),
    )
    try:
        copied = await copy_path(
            found,
            ctx,
            source=source.id,
            source_path=body.from_path,
            target=target.id,
            target_path=body.to_path,
            run_id=run,
            overwrite=body.overwrite,
        )
    except DeviceOffline:
        raise MantleError(
            ErrorCode.DEVICE_UNAVAILABLE, "A device went offline", status_code=503
        ) from None
    except TransferFailed as error:
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            error.message,
            status_code=409,
            details={"reason": error.code},
        ) from None
    return TransferReply(path=copied.path, bytes=copied.bytes)


@router.get("/v1/devices/{device_id}/folder-grants", openapi_extra=_PLAIN, responses=_ERRORS)
async def list_grants(
    device_id: UUID, principal: BrowserPrincipal, found: Bridge, access: Access
) -> list[FolderGrantReply]:
    ctx = principal.tenant()
    await _own_device(found, ctx, device_id)
    return [_grant(g) for g in await access.grants(ctx, device_id)]


@router.post(
    "/v1/devices/{device_id}/folder-grants",
    status_code=201,
    openapi_extra=_PLAIN,
    responses=_ERRORS,
)
async def add_grant(
    device_id: UUID,
    body: FolderGrantBody,
    request: Request,
    principal: BrowserPrincipal,
    access: Access,
) -> FolderGrantReply:
    """Let bots (or one bot) work in a folder of the device without asking."""
    try:
        root = normal_path(body.root)
    except InvalidPath as error:
        raise MantleError(ErrorCode.VALIDATION_FAILED, str(error), status_code=422) from None
    ids: IdSource = request.app.state.work_ids
    clock: Clock = request.app.state.work_clock
    grant = FolderGrant(ids(), device_id, root, body.op_class, body.bot_id, None, clock.now())
    try:
        return _grant(await access.grant(principal.tenant(), grant))
    except AccessNotFound:
        _missing("Device or bot unavailable")


@router.delete(
    "/v1/devices/{device_id}/folder-grants/{grant_id}",
    status_code=204,
    openapi_extra=_PLAIN,
    responses=_ERRORS,
)
async def remove_grant(
    device_id: UUID, grant_id: UUID, principal: BrowserPrincipal, access: Access
) -> Response:
    try:
        await access.revoke(principal.tenant(), grant_id)
    except AccessNotFound:
        _missing("Grant unavailable")
    return Response(status_code=204)


@router.get("/v1/approvals", openapi_extra=_PLAIN, responses=_ERRORS)
async def list_approvals(
    response: Response,
    principal: BrowserPrincipal,
    access: Access,
    status: ApprovalStatus | None = "pending",
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    approval_id: UUID | None = None,
) -> list[ApprovalReply]:
    response.headers["Cache-Control"] = "no-store"
    if approval_id is not None:
        entry = await access.get(principal.tenant(), approval_id)
        if entry is None or (status is not None and entry.status != status):
            return []
        return [approval_reply(entry)]
    found = await access.approvals(principal.tenant(), status=status, limit=limit)
    return [approval_reply(a) for a in found]


@router.post("/v1/approvals/reply", openapi_extra=_PLAIN, responses=_ERRORS)
async def reply_to_approvals(
    body: ApprovalText,
    request: Request,
    response: Response,
    principal: BrowserPrincipal,
    access: Access,
) -> ReplyOutcome:
    from .supervision import supervisor

    if not request.app.state.action_permissions:
        _missing("Approval unavailable")
    response.headers["Cache-Control"] = "no-store"
    ctx = principal.tenant()
    ids = body.approval_ids
    if len(set(ids)) != len(ids) or (body.message_id and len(ids) != 1):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, "Invalid approval selection", status_code=422
        )
    service = await supervisor(request)

    def conflict() -> NoReturn:
        raise MantleError(
            ErrorCode.STATE_CONFLICT, "The approval selection changed", status_code=409
        )

    async def selected() -> list[Approval]:
        if body.message_id is not None:
            item = await access.get(ctx, ids[0])
            if item is None or not await service.approval_card(ctx, item, body.message_id):
                _missing("Approval unavailable")
            if item.status != "pending":
                conflict()
            items = [item]
        else:
            # The list form refers to the exact page the owner saw. Never rebase
            # an ordinal onto new requests that arrived during classification.
            items = await access.approvals(ctx, status="pending", limit=200)
            current = [row.id for row in items]
            if not set(ids).issubset(current):
                _missing("Approval unavailable")
            if current != ids:
                conflict()
        return items

    options = await selected()
    intent = await interpret(
        body.text,
        options,
        lambda bot, prompt, text: service.classify_approval(ctx, bot, prompt, text),
    )
    if intent is None:
        return ReplyOutcome(result="clarify")
    target = (await selected())[intent.target - 1]
    if intent.decision != "deny" and target.review and target.review.elevate == SDK_ACCESS:
        # This hands out access, so it needs the button and a recent sign-in.
        return ReplyOutcome(result="clarify")
    decided = await service.decide_approval(
        ctx, target.id, intent.decision, message_id=body.message_id, via_reply=True
    )
    if decided is None:
        conflict()
    request.app.state.supervision_run_wake.set()
    return ReplyOutcome(
        result="approved" if decided.status == "approved" else "denied", approval_id=decided.id
    )


@router.post("/v1/approvals/{approval_id}/decide", openapi_extra=_PLAIN, responses=_ERRORS)
async def decide(
    approval_id: UUID, body: ApprovalDecision, request: Request, principal: BrowserPrincipal
) -> ApprovalReply:
    """Approve once, approve for the folder, or deny; the waiting task then resumes."""
    from .supervision import supervisor

    if body.decision == "always":
        await require_step_up(request, principal)
    if request.app.state.action_permissions:
        await _lookup(request, principal, approval_id)
        await grant_access(request, principal, approval_id, body.decision)
    decided = await (await supervisor(request)).decide_approval(
        principal.tenant(), approval_id, body.decision
    )
    if decided is None:
        raise MantleError(
            ErrorCode.STATE_CONFLICT,
            "This approval is unavailable or already decided",
            status_code=409,
        )
    request.app.state.supervision_run_wake.set()
    return approval_reply(decided)


async def _lookup(request: Request, principal: BrowserPrincipal, approval_id: UUID) -> Approval:
    if not request.app.state.action_permissions:
        _missing("Approval unavailable")
    item = await PostgresDeviceAccessStore(await identity_database(request)).get(
        principal.tenant(), approval_id
    )
    if item is None:
        _missing("Approval unavailable")
    return item


@router.post("/v1/approvals/{approval_id}/approve", openapi_extra=_PLAIN, responses=_ERRORS)
async def approve(
    approval_id: UUID,
    request: Request,
    principal: BrowserPrincipal,
    body: ApproveBody | None = None,
) -> ApprovalReply:
    if not request.app.state.action_permissions:
        _missing("Approval unavailable")
    return await decide(
        approval_id,
        ApprovalDecision(decision="always" if body is not None and body.remember else "once"),
        request,
        principal,
    )


@router.post("/v1/approvals/{approval_id}/deny", openapi_extra=_PLAIN, responses=_ERRORS)
async def deny(approval_id: UUID, request: Request, principal: BrowserPrincipal) -> ApprovalReply:
    if not request.app.state.action_permissions:
        _missing("Approval unavailable")
    return await decide(approval_id, ApprovalDecision(decision="deny"), request, principal)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.work_clock = clock
    app.state.work_ids = ids
    app.include_router(router)

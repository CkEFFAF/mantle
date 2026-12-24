"""Role templates and personal bots (M2-13, m08)."""

import asyncio
import json
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Annotated, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, FastAPI, Request, Response
from pydantic import BaseModel, ConfigDict, Field, JsonValue, StrictBool, StringConstraints

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.executor import in_placement, to_executor, to_runtime
from mantle.core.grants import GrantOperation
from mantle.core.permissions import (
    RESEARCH_ACTIONS,
    ActionClass,
    Policy,
    ResearchAction,
    Unit,
    Verdict,
)
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.runtime.bot_builder import BotPlan, Choice, PlanUnusable, plan_bot
from mantle.runtime.bot_capabilities import BotCapabilities, CapabilityService
from mantle.runtime.model import ModelUnavailable, UsageLimitHit
from mantle.runtime.permissions import ActionRequest, Amount, evaluate
from mantle.runtime.research_policy import CITE, RESEARCH_READS, RESEARCH_WRITES
from mantle.runtime.tools import SWITCHED_OFF
from mantle.substrate.bots import PostgresBotStore, PostgresTemplateStore
from mantle.substrate.bots_protocol import (
    Bot,
    BotChanges,
    BotConflict,
    BotDraft,
    BotNotFound,
    NightPolicy,
    RoleTemplate,
    TemplateNotFound,
)
from mantle.substrate.device_access_protocol import InvalidPath, normal_path
from mantle.substrate.devices import PostgresDeviceRegistry
from mantle.substrate.duties import PostgresDutyStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.memory import PostgresMemoryStore
from mantle.substrate.memory_access_log import PostgresMemoryAccessLog
from mantle.substrate.memory_protocol import MemoryNotFound
from mantle.substrate.protocol import UnitOfWork
from mantle.substrate.scopes import PostgresScopeStore
from mantle.substrate.skills import PostgresSkillStore
from mantle.substrate.skills_protocol import (
    MAX_SKILLS,
    InvalidSkill,
    SkillBinding,
    SkillConflict,
    SkillNotFound,
    check_bindings,
)
from mantle.substrate.tasks import PostgresTaskStore
from mantle.substrate.workspaces import PostgresWorkspaceStore

from ..authentication import (
    BrowserPrincipal,
    RecentPrincipal,
    identity_database,
    require_grant,
    require_step_up,
)
from ..idempotency import IdempotentRequest, WriteResponse
from ..model_router import RouterCaller, process_router
from ..platform import color_for
from ..skills import BUILTINS
from ..supervision import context_tool_registry
from . import bot_connectors
from .routing import BindingBody

router = APIRouter(tags=["bots"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication or recent confirmation required"},
    403: {"model": ErrorEnvelope, "description": "Permission or CSRF verification failed"},
    404: {"model": ErrorEnvelope, "description": "Bot unavailable"},
    409: {"model": ErrorEnvelope, "description": "Slug taken or the bot changed"},
    422: {"model": ErrorEnvelope, "description": "Invalid bot"},
    503: {"model": ErrorEnvelope, "description": "Bot storage unavailable"},
}
_READ = {"x-mantle-idempotent": False}
_DRAFT_SECONDS = 150
BotReader = Annotated[Principal, Depends(require_grant(GrantOperation.BOTS_READ))]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9](?:[a-z0-9-]{0,30}[a-z0-9])?$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Color = Annotated[str, StringConstraints(pattern=r"^#[0-9a-f]{6}$")]
TemplateId = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
Instructions = Annotated[str, StringConstraints(max_length=20000)]
ProjectId = Annotated[str, StringConstraints(min_length=1, max_length=1024)]
ProfileName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]
Profiles = Annotated[dict[ProfileName, list[BindingBody]], Field(max_length=12)]


class TemplateReply(BaseModel):
    id: str
    version: int
    role: str
    name: str
    instructions: str
    sidebar: list[str]
    tools: list[str]
    publishes: list[str]
    default_permission_mode: dict[str, JsonValue]


def _native_runtime() -> dict[str, JsonValue]:
    return {"kind": "native"}


class Mount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    skill_id: UUID | None = None
    builtin: str | None = Field(default=None, max_length=40)
    pinned: bool = Field(default=False, strict=True)


class BotReply(BaseModel):
    id: UUID
    slug: str
    name: str
    avatar_color: str
    role: str
    instructions: str
    scope_id: str
    projects: list[str]
    publishes: list[str]
    sidebar: list[str]
    permission_mode: dict[str, JsonValue]
    notify: dict[str, JsonValue]
    model_profiles: dict[str, JsonValue]
    tools: list[str]
    max_concurrent_runs: int
    night_policy: NightPolicy
    status: Literal["active", "paused", "degraded"]
    version: int
    created_at: datetime
    updated_at: datetime
    runtime: dict[str, JsonValue] = Field(default_factory=_native_runtime)
    executor: JsonObject
    skills: tuple[SkillBinding, ...]
    home_device: UUID | None = None
    allowed_devices: list[UUID] = Field(default_factory=list)
    style: str = ""


class Placement(BaseModel):
    """Where a bot works: the preferred device, and the only devices it may use (none: all)."""

    model_config = ConfigDict(extra="forbid")
    home_device: UUID | None
    allowed_devices: list[UUID] = Field(max_length=32)


class PlacementSettings(Placement):
    version: int = Field(ge=1)


class NativeRuntime(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["native"]


AgentOption = Annotated[str, StringConstraints(pattern=r"^[^\s\x00-\x1f]{1,120}$")]
"""A value the agent listed itself, see GET /v1/devices/{id}/agents/{agent}/models."""


class AcpRuntime(BaseModel):
    """Answer with a coding agent on one of your devices, through ACP."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["acp"]
    device_id: UUID
    agent: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")]
    cwd: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    model: AgentOption | None = None
    """Nothing means the model set up in the agent itself."""
    effort: AgentOption | None = None


Runtime = Annotated[NativeRuntime | AcpRuntime, Field(discriminator="kind")]


class NativeExecutor(NativeRuntime):
    profile: ProfileName = "chat"


class LocalAgentExecutor(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    kind: Literal["local_agent"]
    device_id: UUID
    agent: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")]
    cwd: Annotated[str, StringConstraints(min_length=1, max_length=1024)]
    model: AgentOption | None = None
    """Nothing means the model set up in the agent itself."""
    effort: AgentOption | None = None
    fallback: Literal["wait", "native"] = "native"
    """What a new choice of agent does while its device is away. Stored bots keep theirs."""


Executor = Annotated[NativeExecutor | LocalAgentExecutor, Field(discriminator="kind")]


class CreateBot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template: TemplateId
    executor: Executor | None = None
    placement: Placement | None = None
    name: Name
    slug: Slug
    projects: list[ProjectId] = Field(default_factory=list, max_length=50)
    model_profiles: Profiles | None = None
    instructions: Instructions = ""
    style: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] = ""
    avatar_color: Color | None = None


class DescribeBot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    prompt: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=4000)]
    current: BotPlan | None = None
    """The plan on screen, with the owner's own edits, when asking for changes."""
    feedback: Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)] = ""


class UpdateBot(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: int = Field(ge=1)
    name: Name | None = None
    avatar_color: Color | None = None
    instructions: Instructions | None = None
    style: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    projects: list[ProjectId] | None = Field(default=None, max_length=50)
    model_profiles: Profiles | None = None
    notify: dict[str, JsonValue] | None = None
    max_concurrent_runs: int | None = Field(default=None, ge=1, le=10)
    night_policy: NightPolicy | None = None
    runtime: Runtime | None = None
    executor: Executor | None = None
    skills: list[Mount] | None = Field(default=None, max_length=MAX_SKILLS)
    propose_shared: bool | None = Field(default=None, strict=True)
    research_tools: list[str] | None = Field(
        default=None, max_length=len(RESEARCH_READS) + len(RESEARCH_WRITES) + 1
    )
    placement: Placement | None = None
    permission_mode: Policy | None = None
    tool_switches: dict[str, StrictBool] | None = Field(default=None, max_length=100)
    """Built-in tools to turn on or off; the others stay as they are."""


class PermissionMode(Policy):
    version: int = Field(ge=1)


class Preview(BaseModel):
    result: Verdict
    reason: str
    rule: int | None
    tainted: bool


def _template_reply(template: RoleTemplate) -> TemplateReply:
    return TemplateReply(
        id=template.id,
        version=template.version,
        role=template.role,
        name=template.name,
        instructions=template.instructions,
        sidebar=template.sidebar,
        tools=template.tools,
        publishes=template.publishes,
        default_permission_mode=template.default_permission_mode,
    )


def _reply(bot: Bot) -> BotReply:
    return BotReply(
        id=bot.id,
        slug=bot.slug,
        name=bot.name,
        avatar_color=bot.avatar_color,
        role=bot.role,
        instructions=bot.instructions,
        style=bot.style,
        scope_id=bot.scope_id,
        projects=bot.projects,
        publishes=bot.publishes,
        sidebar=bot.sidebar,
        permission_mode=bot.permission_mode,
        notify=bot.notify,
        model_profiles=bot.model_profiles,
        tools=bot.tools,
        max_concurrent_runs=bot.max_concurrent_runs,
        night_policy=bot.night_policy,
        runtime=bot.runtime,
        executor=to_executor(bot.runtime),
        skills=bot.skills,
        status=bot.status,
        version=bot.version,
        created_at=bot.created_at,
        updated_at=bot.updated_at,
        home_device=bot.home_device,
        allowed_devices=bot.allowed_devices,
    )


def _not_found() -> NoReturn:
    raise MantleError(ErrorCode.NOT_FOUND, "Bot unavailable", status_code=404) from None


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, BotConflict):
        if error.reason == "slug":
            raise MantleError(
                ErrorCode.STATE_CONFLICT,
                "Another bot already uses this slug",
                status_code=409,
                details={"reason": "slug_taken"},
            ) from None
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The bot changed since it was read",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    _not_found()


def _invalid(message: str) -> NoReturn:
    raise MantleError(ErrorCode.VALIDATION_FAILED, message, status_code=422) from None


def _bounded(value: JsonObject | None) -> JsonObject | None:
    if (
        value is not None
        and len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf8"))
        > 64 * 1024
    ):
        _invalid("Bot settings exceed 64 KiB")
    return value


def _profiles(profiles: dict[str, list[BindingBody]] | None) -> JsonObject | None:
    if profiles is None:
        return None
    return _bounded(
        {
            name: [binding.model_dump(mode="json") for binding in bindings]
            for name, bindings in profiles.items()
        }
    )


class Stores:
    def __init__(
        self,
        bots: PostgresBotStore,
        templates: PostgresTemplateStore,
        scopes: PostgresScopeStore,
        clock: Clock,
        devices: PostgresDeviceRegistry,
    ) -> None:
        self.bots = bots
        self.templates = templates
        self.scopes = scopes
        self.clock = clock
        self.devices = devices


async def stores(request: Request) -> Stores:
    database = await identity_database(request)
    clock: Clock = request.app.state.bot_clock
    events = PostgresEventLog(database, clock)
    return Stores(
        PostgresBotStore(database, events, skills=PostgresSkillStore(database, BUILTINS)),
        PostgresTemplateStore(database),
        PostgresScopeStore(database, events),
        clock,
        PostgresDeviceRegistry(database, events),
    )


Found = Annotated[Stores, Depends(stores)]


async def _check_projects(found: Stores, ctx: TenantContext, projects: list[str]) -> None:
    """Every project must be a project scope the owner can read (m08 §4.3)."""
    for project in projects:
        scope = await found.scopes.get(ctx, project)
        if scope is None or scope.kind != "project" or scope.status != "active":
            _invalid("Each project must be an active project you can read")


@router.get("/v1/role-templates", openapi_extra=_READ, responses=_ERRORS)
async def list_templates(
    response: Response, principal: BotReader, found: Found
) -> list[TemplateReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_template_reply(t) for t in await found.templates.templates()]


@router.get("/v1/bots", openapi_extra=_READ, responses=_ERRORS)
async def list_bots(response: Response, principal: BotReader, found: Found) -> list[BotReply]:
    response.headers["Cache-Control"] = "no-store"
    return [_reply(bot) for bot in await found.bots.list_bots(principal.tenant())]


async def _execution(
    tenant: TenantContext, found: Stores, choice: Executor | Runtime | None
) -> JsonObject | None:
    if choice is None:
        return None
    data = choice.model_dump(mode="json", exclude_none=True)
    if isinstance(choice, (LocalAgentExecutor, AcpRuntime)):
        try:
            data["cwd"] = normal_path(choice.cwd)
        except InvalidPath:
            _invalid("Invalid agent working directory")
        device = await found.devices.get(tenant, choice.device_id)
        if device is None or device.owner_id != tenant.user_id or device.revoked_at is not None:
            _not_found()
    return to_runtime(data)


async def _initial_home(
    request: Request,
    principal: Principal,
    found: Stores,
    runtime: JsonObject | None,
    current: Bot | None = None,
) -> UUID | None:
    if not runtime or runtime.get("kind") != "acp":
        return None
    device = UUID(str(runtime["device_id"]))
    if current and (current.allowed_devices or current.home_device is not None):
        if not in_placement(device, current.home_device, current.allowed_devices):
            _invalid("Choose a device in the bot placement")
        return None
    # The first device selection is itself a placement change. Use the same
    # authentication and valid-device checks as PUT /placement.
    await require_step_up(request, principal)
    if not await found.devices.placement_options(principal.tenant(), (device,), found.clock.now()):
        _not_found()
    return device


async def _check_placement(
    found: Stores, ctx: TenantContext, body: Placement, runtime: JsonObject
) -> None:
    ids = tuple(
        dict.fromkeys(key for key in (body.home_device, *body.allowed_devices) if key is not None)
    )
    if len(set(body.allowed_devices)) != len(body.allowed_devices):
        raise MantleError(ErrorCode.VALIDATION_FAILED, "Duplicate device", status_code=422)
    if ids and len(await found.devices.placement_options(ctx, ids, found.clock.now())) != len(ids):
        _not_found()
    if runtime.get("kind") in ("acp", "local_agent"):
        device = UUID(str(runtime["device_id"]))
        if not in_placement(device, body.home_device, body.allowed_devices):
            _invalid("Keep the current executor in placement or change the executor first")


async def _switched(
    request: Request, ctx: TenantContext, bot: Bot, switches: dict[str, bool]
) -> tuple[str, ...]:
    """The bot's tools after the switches. A default that is off is kept as ``-name``."""
    registry = context_tool_registry(request.app, await identity_database(request))
    if not switches.keys() <= {tool.name for tool in registry.switchable()}:
        _invalid("Unknown tool")
    tools = [t for t in bot.tools if t.removeprefix(SWITCHED_OFF) not in switches]
    offered = await registry.available_for(ctx, replace(bot, tools=tools))
    default = {tool.name for tool in offered}
    for name, on in switches.items():
        if on != (name in default):
            tools.append(name if on else SWITCHED_OFF + name)
    return tuple(tools)


@router.post("/v1/bots/draft", openapi_extra=_READ, responses=_ERRORS)
async def draft_bot(
    body: DescribeBot, request: Request, principal: BrowserPrincipal, found: Found
) -> BotPlan:
    """Write a bot from a description. Nothing is created until the owner sends the plan back."""
    tenant = principal.tenant()
    database = await identity_database(request)
    templates, bots, spaces = await asyncio.gather(
        found.templates.templates(),
        found.bots.list_bots(tenant),
        PostgresWorkspaceStore(database).list_workspaces(tenant),
    )
    try:
        async with asyncio.timeout(_DRAFT_SECONDS):
            return await plan_bot(
                RouterCaller(process_router(request.app, database)),
                tenant,
                body.prompt,
                templates=[
                    Choice(id=t.id, name=t.name, about=" ".join(t.instructions.split())[:300])
                    for t in templates
                ],
                workspaces=[Choice(id=w.key, name=w.title) for w in spaces if not w.hidden],
                taken=[b.name for b in bots][:100],
                current=body.current,
                feedback=body.feedback,
            )
    except UsageLimitHit:
        raise MantleError(
            ErrorCode.USAGE_LIMIT_REACHED, "A usage limit was reached", status_code=409
        ) from None
    except (ModelUnavailable, PlanUnusable, TimeoutError) as error:
        reason = "unusable" if isinstance(error, PlanUnusable) else "unavailable"
        raise MantleError(
            ErrorCode.PROVIDER_UNAVAILABLE,
            "No model could write this bot",
            status_code=503,
            details={"reason": reason},
        ) from None


@router.post(
    "/v1/bots",
    status_code=201,
    response_model=BotReply,
    openapi_extra={"x-mantle-idempotent": True},
    responses=_ERRORS,
)
async def create_bot(
    body: CreateBot,
    request: Request,
    principal: BrowserPrincipal,
    found: Found,
    idem: IdempotentRequest,
) -> Response:
    tenant = principal.tenant()
    ids: IdSource = request.app.state.bot_ids
    try:
        template = await found.templates.template(body.template)
    except TemplateNotFound:
        _invalid("Unknown role template")
    projects = list(dict.fromkeys(body.projects))
    await _check_projects(found, tenant, projects)

    runtime = await _execution(tenant, found, body.executor)
    if body.placement is not None:
        await require_step_up(request, principal)
        await _check_placement(found, tenant, body.placement, runtime or {})
        home = body.placement.home_device
    else:
        home = await _initial_home(request, principal, found, runtime)
    allowed = tuple(body.placement.allowed_devices) if body.placement else None

    async def create(work: UnitOfWork | None) -> WriteResponse:
        draft = BotDraft(
            ids(),
            body.slug,
            body.name,
            body.avatar_color or color_for(body.slug),
            template,
            body.instructions,
            tuple(projects),
            _profiles(body.model_profiles) or {},
        )
        try:
            bot = await found.bots.create(tenant, draft, found.clock.now(), work=work)
            moved = runtime if runtime != bot.runtime else None
            if moved is not None or body.style or body.placement is not None:
                bot = await found.bots.update(
                    tenant,
                    bot.id,
                    BotChanges(
                        runtime=moved,
                        home_device=home,
                        allowed_devices=allowed,
                        style=body.style or None,
                    ),
                    bot.version,
                    found.clock.now(),
                    work=work,
                )
        except BotConflict as error:
            _fail(error)
        return WriteResponse(201, _reply(bot).model_dump(mode="json"))

    payload = body.model_dump(mode="json")
    if body.executor is None:
        payload.pop("executor", None)
    if body.placement is None:
        payload.pop("placement", None)
    return await idem.execute(tenant, payload, create)


@router.get("/v1/bots/{bot_id}", openapi_extra=_READ, responses=_ERRORS)
async def get_bot(bot_id: UUID, principal: BotReader, found: Found) -> BotReply:
    bot = await found.bots.get(principal.tenant(), bot_id)
    if bot is None:
        _not_found()
    return _reply(bot)


@router.get("/v1/bots/{bot_id}/capabilities", openapi_extra=_READ, responses=_ERRORS)
async def capabilities(
    bot_id: UUID, request: Request, response: Response, principal: BrowserPrincipal, found: Found
) -> BotCapabilities:
    response.headers["Cache-Control"] = "no-store"
    database = await identity_database(request)
    events = PostgresEventLog(database, found.clock)
    connectors = await bot_connectors.configured_service(request)
    service = CapabilityService(
        bots=found.bots,
        workspaces=PostgresWorkspaceStore(database),
        tools=context_tool_registry(request.app, database),
        skills=PostgresSkillStore(database, BUILTINS),
        duties=PostgresDutyStore(database),
        devices=found.devices,
        tasks=PostgresTaskStore(database, events),
        access=PostgresMemoryAccessLog(database),
        memory=PostgresMemoryStore(database, events),
        connectors=connectors.preview if connectors else None,
        clock=found.clock,
        heartbeat=timedelta(seconds=request.app.state.device_settings.device_heartbeat_s),
        policy_enabled=request.app.state.action_permissions,
    )
    try:
        return await service.preview(principal.tenant(), bot_id)
    except (BotConflict, BotNotFound, MemoryNotFound, SkillNotFound) as error:
        _fail(error)


def _mode(policy: Policy) -> JsonObject | None:
    return _bounded(
        policy.model_dump(mode="json", by_alias=True, exclude={"version"}, exclude_none=True)
    )


async def _update(
    found: Found,
    principal: Principal,
    bot_id: UUID,
    changes: BotChanges,
    version: int | None,
    *,
    clear_home: bool = False,
) -> BotReply:
    try:
        bot = await found.bots.update(
            principal.tenant(), bot_id, changes, version, found.clock.now(), clear_home=clear_home
        )
    except (BotNotFound, BotConflict, SkillNotFound) as error:
        _fail(error)
    except InvalidSkill:
        _invalid("Invalid skill bindings")
    except SkillConflict:
        raise MantleError(ErrorCode.STATE_CONFLICT, "Skill unavailable", status_code=409) from None
    return _reply(bot)


@router.patch("/v1/bots/{bot_id}", openapi_extra=_READ, responses=_ERRORS)
async def update_bot(
    request: Request, bot_id: UUID, body: UpdateBot, principal: BrowserPrincipal, found: Found
) -> BotReply:
    tenant = principal.tenant()
    current = await found.bots.get(tenant, bot_id)
    if current is None:
        _not_found()
    tools = None
    if (
        body.research_tools is not None
        or body.propose_shared is not None
        or body.placement is not None
        or body.permission_mode is not None
        or any((body.tool_switches or {}).values())
    ):
        await require_step_up(request, principal)
    if body.research_tools is not None:
        grants = set(body.research_tools)
        known = RESEARCH_READS | RESEARCH_WRITES.keys() | {CITE}
        if not grants <= known or len(grants) != len(body.research_tools):
            _invalid("Unknown or duplicate research tool")
        # This surface can never grant arbitrary tools or revoke unrelated capabilities.
        tools = (*(name for name in current.tools if name not in known), *sorted(grants))
    if body.propose_shared is not None:
        current_tools = current.tools if tools is None else tools
        others = tuple(name for name in current_tools if name != "memory.propose_shared")
        tools = (*others, "memory.propose_shared") if body.propose_shared else others
    if body.tool_switches:
        base = current if tools is None else replace(current, tools=list(tools))
        tools = await _switched(request, tenant, base, body.tool_switches)
    projects = None if body.projects is None else list(dict.fromkeys(body.projects))
    if projects is not None:
        await _check_projects(found, tenant, projects)
    if body.runtime is not None and body.executor is not None:
        _invalid("Choose one executor format")
    runtime = await _execution(tenant, found, body.executor or body.runtime)
    placement = body.placement
    if placement is not None:
        await _check_placement(found, tenant, placement, runtime or current.runtime)
        home = placement.home_device
    else:
        home = await _initial_home(request, principal, found, runtime, current)
    skills = None
    if body.skills is not None:
        skills = tuple(SkillBinding(m.skill_id, m.builtin, m.pinned) for m in body.skills)
        try:
            check_bindings(skills, BUILTINS)
        except InvalidSkill:
            _invalid("Invalid skill bindings")
        except SkillNotFound:
            _not_found()
    changes = BotChanges(
        skills=skills,
        tools=tools,
        name=body.name,
        avatar_color=body.avatar_color,
        instructions=body.instructions,
        style=body.style,
        projects=None if projects is None else tuple(projects),
        model_profiles=_profiles(body.model_profiles),
        notify=_bounded(body.notify),
        max_concurrent_runs=body.max_concurrent_runs,
        night_policy=body.night_policy,
        runtime=runtime,
        home_device=home,
        allowed_devices=None if placement is None else tuple(placement.allowed_devices),
        permission_mode=None if body.permission_mode is None else _mode(body.permission_mode),
    )
    clear = placement is not None and placement.home_device is None
    return await _update(found, principal, bot_id, changes, body.version, clear_home=clear)


@router.get("/v1/bots/{bot_id}/permissions/preview", openapi_extra=_READ, responses=_ERRORS)
async def preview_permission(
    request: Request,
    response: Response,
    bot_id: UUID,
    action: ActionClass | ResearchAction,
    principal: BrowserPrincipal,
    found: Found,
    scope: ProjectId | None = None,
    device: UUID | None = None,
    run_id: UUID | None = None,
    irreversible: bool = False,
    unit: Unit | None = None,
    amount: Annotated[float | None, Field(ge=0, allow_inf_nan=False)] = None,
) -> Preview:
    """Explain the live policy without creating a permission or consuming an approval."""
    if not request.app.state.action_permissions:
        _not_found()
    response.headers["Cache-Control"] = "private, no-store"
    ctx = principal.tenant()
    bot = await found.bots.get(ctx, bot_id)
    if bot is None:
        _not_found()
    if (amount is None) != (unit is None):
        _invalid("Both the amount and unit are required")
    sources: tuple[str, ...] = ()
    if run_id is not None:
        db = await identity_database(request)
        run = await PostgresTaskStore(db, PostgresEventLog(db, found.clock)).get_run(ctx, run_id)
        if run is None or run.bot_id != bot_id:
            _not_found()
        sources = run.tainted_by
    charge = Amount(unit, amount) if unit is not None and amount is not None else None
    decision = evaluate(
        bot,
        ActionRequest(
            bot_id,
            run_id,
            RESEARCH_ACTIONS[action] if isinstance(action, ResearchAction) else action,
            scope or bot.scope_id,
            device,
            charge,
            sources,
            irreversible,
            action=action if isinstance(action, ResearchAction) else None,
        ),
        found.clock.now(),
    )
    return Preview(
        result=decision.result, reason=decision.reason, rule=decision.rule, tainted=bool(sources)
    )


@router.put("/v1/bots/{bot_id}/placement", openapi_extra=_READ, responses=_ERRORS)
async def set_placement(
    bot_id: UUID,
    body: PlacementSettings,
    request: Request,
    principal: RecentPrincipal,
    found: Found,
) -> BotReply:
    if not request.app.state.action_permissions:
        _not_found()
    tenant = principal.tenant()
    current = await found.bots.get(tenant, bot_id)
    if current is None:
        _not_found()
    if current.version != body.version:
        _fail(BotConflict(current.version))
    await _check_placement(found, tenant, body, current.runtime)
    try:
        bot = await found.bots.update(
            tenant,
            bot_id,
            BotChanges(home_device=body.home_device, allowed_devices=tuple(body.allowed_devices)),
            body.version,
            found.clock.now(),
            clear_home=body.home_device is None,
        )
    except (BotNotFound, BotConflict) as error:
        _fail(error)
    return _reply(bot)


@router.put("/v1/bots/{bot_id}/permission-mode", openapi_extra=_READ, responses=_ERRORS)
async def set_permission_mode(
    bot_id: UUID, body: PermissionMode, principal: RecentPrincipal, found: Found
) -> BotReply:
    """Any change to what a bot may do without asking needs a recent confirmation."""
    return await _update(
        found, principal, bot_id, BotChanges(permission_mode=_mode(body)), body.version
    )


class FullTrust(BaseModel):
    model_config = ConfigDict(extra="forbid")

    on: bool


@router.put("/v1/bots/{bot_id}/full-trust", openapi_extra=_READ, responses=_ERRORS)
async def set_full_trust(
    bot_id: UUID, body: FullTrust, principal: RecentPrincipal, found: Found
) -> BotReply:
    """Let a bot act without asking, or take that back. Work in progress follows at once."""
    try:
        bot = await found.bots.set_full_trust(
            principal.tenant(), bot_id, body.on, found.clock.now()
        )
    except BotNotFound as error:
        _fail(error)
    return _reply(bot)


@router.post("/v1/bots/{bot_id}/pause", openapi_extra=_READ, responses=_ERRORS)
async def pause_bot(bot_id: UUID, principal: BrowserPrincipal, found: Found) -> BotReply:
    return await _update(found, principal, bot_id, BotChanges(status="paused"), None)


@router.post("/v1/bots/{bot_id}/resume", openapi_extra=_READ, responses=_ERRORS)
async def resume_bot(bot_id: UUID, principal: BrowserPrincipal, found: Found) -> BotReply:
    return await _update(found, principal, bot_id, BotChanges(status="active"), None)


def install(app: FastAPI, *, clock: Clock, ids: IdSource) -> None:
    app.state.bot_clock = clock
    app.state.bot_ids = ids
    app.include_router(router)

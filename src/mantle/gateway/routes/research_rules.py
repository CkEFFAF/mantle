"""Stop rules and research documents over HTTP (m32 §3.2; R-04, R-08).

Changing stop rules needs a browser session (m32 §5.1); the SDK reads the resolved rules that
apply to its variant. Documents are metadata over library entries (the text stays in the library).
"""

from dataclasses import replace
from datetime import datetime
from typing import Annotated, Any, Literal, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from mantle.core.errors import ErrorCode, ErrorEnvelope, MantleError
from mantle.core.grants import GrantOperation
from mantle.core.principal import Principal
from mantle.core.protocol import Clock, IdSource
from mantle.research.rules import Rules
from mantle.runtime.permissions import ActionRequest, evaluate
from mantle.substrate.bots import PostgresBotStore
from mantle.substrate.events import PostgresEventLog
from mantle.substrate.experiments import PostgresExperimentStore
from mantle.substrate.research import PostgresResearchStore
from mantle.substrate.research_findings import PostgresFindingStore
from mantle.substrate.research_protocol import InvalidResearch, ResearchNotFound
from mantle.substrate.research_rules import PostgresRuleStore
from mantle.substrate.research_rules_protocol import (
    InvalidRule,
    ResearchDoc,
    RuleConflict,
    RuleNotFound,
    StopRule,
)

from ..authentication import BrowserPrincipal, CurrentPrincipal, identity_database, require_grant
from .research import authorize_research_project, check_scope_owner

router = APIRouter(prefix="/v1/research", tags=["research"])
_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorEnvelope, "description": "Authentication required"},
    403: {"model": ErrorEnvelope, "description": "Forbidden"},
    404: {"model": ErrorEnvelope, "description": "Item unavailable"},
    409: {"model": ErrorEnvelope, "description": "The item changed"},
    422: {"model": ErrorEnvelope, "description": "Invalid value"},
}
_WRITE = {"x-mantle-idempotent": False}
SdkReader = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_READ))]
SdkWriter = Annotated[Principal, Depends(require_grant(GrantOperation.EXPERIMENTS_WRITE))]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class RuleReply(_Body):
    id: UUID
    scope_id: str
    code: str
    rule: dict[str, Any]
    applies_to: dict[str, Any]
    enabled: bool
    doc_id: UUID | None
    version: int
    updated_at: datetime | None


class RuleBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    rule: dict[str, Any]
    applies_to: dict[str, Any] = Field(default_factory=dict)
    enabled: bool = True


class RulePatch(_Body):
    version: int = Field(ge=1)
    rule: dict[str, Any] | None = None
    applies_to: dict[str, Any] | None = None
    enabled: bool | None = None


class DocReply(_Body):
    id: UUID
    scope_id: str
    entry_id: UUID
    code: str
    kind: str
    bot_onboarding: bool
    priority: int
    revision: int
    summary: str
    version: int
    revised_at: datetime | None


class DocBody(_Body):
    scope: str = Field(min_length=1, max_length=1024)
    entry_id: UUID
    kind: Literal["domain", "manual"]
    summary: str = Field(default="", max_length=1000)
    bot_onboarding: bool = False
    priority: int = Field(default=0, ge=-1000, le=1000)


class DocPatch(_Body):
    version: int = Field(ge=1)
    summary: str | None = Field(default=None, max_length=1000)
    bot_onboarding: bool | None = None
    priority: int | None = Field(default=None, ge=-1000, le=1000)


def _fail(error: Exception) -> NoReturn:
    if isinstance(error, RuleConflict):
        raise MantleError(
            ErrorCode.VERSION_CONFLICT,
            "The item changed",
            status_code=409,
            details={"current_version": error.current},
        ) from None
    if isinstance(error, InvalidRule | InvalidResearch):
        raise MantleError(
            ErrorCode.VALIDATION_FAILED, f"Invalid {error}", status_code=422
        ) from None
    raise MantleError(ErrorCode.NOT_FOUND, "Item unavailable", status_code=404) from None


_HANDLED = (RuleNotFound, RuleConflict, InvalidRule, InvalidResearch, ResearchNotFound)


async def rules(request: Request) -> Rules:
    database = await identity_database(request)
    clock: Clock = request.app.state.research_clock
    log = PostgresEventLog(database, clock)
    ids: IdSource = request.app.state.research_ids
    return Rules(
        PostgresRuleStore(database, log),
        PostgresResearchStore(database, log),
        PostgresFindingStore(database, log),
        PostgresExperimentStore(database),
        ids,
        clock.now,
        PostgresBotStore(database, log),
        allow_onboarding=lambda bot, scope, now: (
            evaluate(bot, ActionRequest(bot.id, None, "read", scope), now).result == "allow"
        ),
    )


Service = Annotated[Rules, Depends(rules)]


def _rule(r: StopRule) -> RuleReply:
    return RuleReply(
        id=r.id,
        scope_id=r.scope_id,
        code=r.code,
        rule=dict(r.rule),
        applies_to=dict(r.applies_to),
        enabled=r.enabled,
        doc_id=r.doc_id,
        version=r.version,
        updated_at=r.updated_at,
    )


def _doc(d: ResearchDoc) -> DocReply:
    return DocReply(
        id=d.id,
        scope_id=d.scope_id,
        entry_id=d.entry_id,
        code=d.code,
        kind=d.kind,
        bot_onboarding=d.bot_onboarding,
        priority=d.priority,
        revision=d.revision,
        summary=d.summary,
        version=d.version,
        revised_at=d.revised_at,
    )


Scope = Annotated[str, Query(min_length=1, max_length=1024)]


@router.get("/stop-rules", responses=_ERRORS)
async def applicable_rules(
    principal: SdkReader, service: Service, scope: Scope, variant_id: UUID | None = None
) -> list[dict[str, Any]]:
    """Resolved rules for a variant (what the SDK judges after each log)."""
    check_scope_owner(principal, scope)
    try:
        return await service.applicable(principal.tenant(), scope, variant_id)
    except _HANDLED as error:
        _fail(error)


@router.get("/stop-rules/all", responses=_ERRORS)
async def list_rules(principal: SdkReader, service: Service, scope: Scope) -> list[RuleReply]:
    check_scope_owner(principal, scope)
    return [_rule(r) for r in await service.store.rules(principal.tenant(), scope)]


@router.post("/stop-rules", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def add_rule(body: RuleBody, principal: BrowserPrincipal, service: Service) -> RuleReply:
    check_scope_owner(principal, body.scope)
    try:
        return _rule(
            await service.add(
                principal.tenant(), body.scope, body.rule, body.applies_to, enabled=body.enabled
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.patch("/stop-rules/{rule_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_rule(
    rule_id: UUID, body: RulePatch, principal: BrowserPrincipal, service: Service
) -> RuleReply:
    ctx = principal.tenant()
    try:
        current = await service.store.get_rule(ctx, rule_id)
        changed = replace(
            current,
            rule=body.rule if body.rule is not None else current.rule,
            applies_to=body.applies_to if body.applies_to is not None else current.applies_to,
            enabled=body.enabled if body.enabled is not None else current.enabled,
        )
        return _rule(await service.update(ctx, changed, body.version))
    except _HANDLED as error:
        _fail(error)


@router.delete("/stop-rules/{rule_id}", status_code=204, openapi_extra=_WRITE, responses=_ERRORS)
async def delete_rule(
    rule_id: UUID,
    principal: BrowserPrincipal,
    service: Service,
    version: Annotated[int | None, Query(ge=1, le=2_147_483_647)] = None,
) -> Response:
    try:
        await service.store.delete_rule(principal.tenant(), rule_id, expected=version)
    except _HANDLED as error:
        _fail(error)
    return Response(status_code=204)


@router.get("/docs", responses=_ERRORS)
async def list_docs(principal: SdkReader, service: Service, scope: Scope) -> list[DocReply]:
    check_scope_owner(principal, scope)
    return [_doc(d) for d in await service.store.docs(principal.tenant(), scope)]


@router.post("/docs", status_code=201, openapi_extra=_WRITE, responses=_ERRORS)
async def add_doc(body: DocBody, principal: SdkWriter, service: Service) -> DocReply:
    check_scope_owner(principal, body.scope)
    try:
        return _doc(
            await service.register_doc(
                principal.tenant(),
                body.scope,
                body.entry_id,
                body.kind,
                summary=body.summary,
                bot_onboarding=body.bot_onboarding,
                priority=body.priority,
            )
        )
    except _HANDLED as error:
        _fail(error)


@router.patch("/docs/{doc_id}", openapi_extra=_WRITE, responses=_ERRORS)
async def update_doc(
    doc_id: UUID, body: DocPatch, principal: SdkWriter, service: Service
) -> DocReply:
    try:
        return _doc(
            await service.update_doc(
                principal.tenant(),
                doc_id,
                body.version,
                **body.model_dump(exclude_unset=True, exclude={"version"}),
            )
        )
    except _HANDLED as error:
        _fail(error)


class OnboardingReply(_Body):
    doc_id: UUID
    code: str
    kind: str
    title: str
    revision: int
    changed: bool
    text: str | None
    summary: str


@router.get("/onboarding", responses=_ERRORS)
async def onboarding(
    principal: CurrentPrincipal,
    service: Service,
    scope: Scope,
    bot_id: UUID,
    request: Request,
    response: Response,
) -> list[OnboardingReply]:
    """The project manual and onboarding docs for a bot (m32 §0.4, §4.14), marked as read.

    Local agents read this at the start of a project chat (`mantle_sdk docs onboarding`).
    """
    await authorize_research_project(request, principal, GrantOperation.EXPERIMENTS_READ, scope)
    response.headers["Cache-Control"] = "private, no-store"
    try:
        items = await service.onboarding(principal.tenant(), bot_id, scope)
    except _HANDLED as error:
        _fail(error)
    return [
        OnboardingReply(
            doc_id=item.doc.id,
            code=item.doc.code,
            kind=item.doc.kind,
            title=item.title,
            revision=item.doc.revision,
            changed=changed,
            text=item.text,
            summary=item.doc.summary,
        )
        for item, changed in items
    ]


@router.get("/bots/{bot_id}/knowledge", responses=_ERRORS)
async def bot_knowledge(
    bot_id: UUID, principal: BrowserPrincipal, service: Service, scope: Scope
) -> list[dict[str, Any]]:
    check_scope_owner(principal, scope)
    try:
        return await service.knowledge(principal.tenant(), bot_id, scope)
    except _HANDLED as error:
        _fail(error)

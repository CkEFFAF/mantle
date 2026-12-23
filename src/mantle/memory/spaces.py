"""W-07 sharing and submission of publishable group memories."""

import re
import unicodedata
from dataclasses import dataclass
from uuid import UUID

from mantle.core.protocol import Clock
from mantle.core.redaction import redact_text
from mantle.core.sensitivity import classify
from mantle.core.tenancy import TenantContext
from mantle.substrate.memory_protocol import (
    MEMORY_KINDS,
    InvalidMemory,
    MemoryConflict,
    MemoryForbidden,
    MemoryKind,
    MemoryNotFound,
    MemoryStore,
    Sensitivity,
)
from mantle.substrate.memory_spaces_protocol import (
    Decision,
    MemorySpaceStore,
    Proposal,
    ProposalState,
    Space,
    SpaceRules,
    Submission,
    Submit,
)
from mantle.substrate.protocol import Owner

_MARKER = "[REDACTED]"
_MAX_TEXT = 500
_MAX_REASON = 200
_SENSITIVITIES = frozenset({"normal", "personal", "sensitive"})
_EMAIL = re.compile(r"[\w.!#$%&'*+/=?^{}`|~-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\da-zA-Z])\+?\(?\d(?:[ ()\t.-]*\d){6,}(?![\da-zA-Z])")
_NAME_LABEL = re.compile(
    r"(?:(?<!\w)(?:my name is\b|(?:full |first |last )?name\s*[:=]|contact\s*[:=])|"
    r"(?:姓名|联系人|名字)\s*[:=]|(?:我叫|他叫|她叫))"
    r"[ \t]*[^\r\n,;|，；。！？]+",
    re.IGNORECASE,
)
_HONORIFIC = re.compile(
    r"\b(?:Mr|Mrs|Ms|Miss|Dr)\.?[ \t]+[A-Z][a-z]+(?:[ \t]+[A-Z][a-z]+){0,2}\b"
    r"|[\u3400-\u9fff]{1,3}(?:先生|女士|小姐)"
)


def _normalized(text: str) -> str:
    visible = "".join(
        char
        for char in text
        if unicodedata.category(char) != "Cf"
        and char != "\u034f"
        and not "\ufe00" <= char <= "\ufe0f"
        and not "\U000e0100" <= char <= "\U000e01ef"
    )
    return unicodedata.normalize("NFKC", visible)


def _publishable(text: str, *, redact: bool, limit: int) -> str:
    if not text.strip() or "\x00" in text:
        raise InvalidMemory
    public = redact_text(_normalized(text))
    if redact:
        for pattern in (_EMAIL, _PHONE, _NAME_LABEL, _HONORIFIC):
            public = pattern.sub(_MARKER, public)
    public = public.strip()
    if not public or len(public) > limit:
        raise InvalidMemory
    return public


def _check_policy(kind: MemoryKind, sensitivity: Sensitivity, rules: SpaceRules) -> None:
    if kind not in MEMORY_KINDS or kind == "knowledge":
        raise InvalidMemory
    if sensitivity == "sensitive" or sensitivity in rules.forbidden_sensitivity:
        raise MemoryForbidden


@dataclass(frozen=True, slots=True)
class SharePreview:
    group_id: UUID
    text: str
    approval: Submit
    source_version: int
    rules_version: int


class MemorySpaceService:
    def __init__(
        self,
        store: MemorySpaceStore,
        memory: MemoryStore,
        clock: Clock,
        *,
        trusted_bot_id: UUID | None = None,
    ) -> None:
        self._store = store
        self._memory = memory
        self._clock = clock
        self._trusted_bot_id = trusted_bot_id

    def _require_user(self) -> None:
        if self._trusted_bot_id is not None:
            raise MemoryForbidden

    async def spaces(self, ctx: TenantContext) -> list[Space]:
        self._require_user()
        return await self._store.spaces(ctx, self._clock.now())

    async def rules(self, ctx: TenantContext, group_id: UUID) -> SpaceRules:
        self._require_user()
        return await self._store.rules(ctx, group_id)

    async def put_rules(self, ctx: TenantContext, group_id: UUID, rules: SpaceRules) -> SpaceRules:
        self._require_user()
        await self._store.rules(ctx, group_id)
        if (
            rules.submit not in ("direct", "self_confirm", "admin_approval")
            or rules.reader_policy not in ("members_bots", "members_only")
            or rules.version < 0
            or any(kind not in MEMORY_KINDS for kind in rules.admin_kinds)
            or len(set(rules.admin_kinds)) != len(rules.admin_kinds)
            or any(item not in _SENSITIVITIES for item in rules.forbidden_sensitivity)
            or len(set(rules.forbidden_sensitivity)) != len(rules.forbidden_sensitivity)
        ):
            raise InvalidMemory
        return await self._store.put_rules(ctx, group_id, rules, self._clock.now())

    async def _prepare_share(
        self, ctx: TenantContext, memory_id: UUID, group_id: UUID, redact: bool
    ) -> tuple[Submission, SharePreview]:
        self._require_user()
        rules = await self._store.rules(ctx, group_id)
        now = self._clock.now()
        source = await self._memory.get(ctx, memory_id)
        if source is None or source.owner != Owner.user(ctx.user_id):
            raise MemoryNotFound
        if group_id not in ctx.group_write_ids:
            raise MemoryForbidden
        if source.status != "active" or (
            source.valid_until is not None and source.valid_until <= now
        ):
            raise MemoryNotFound
        _check_policy(source.kind, source.sensitivity, rules)
        if classify(source.content, source.summary) == "sensitive":
            raise MemoryForbidden
        redact = redact or rules.redact
        text = _publishable(source.content, redact=redact, limit=_MAX_TEXT)
        draft = Submission(
            group_id,
            text,
            source.kind,
            source.sensitivity,
            source.tier,
            rules.version,
            redacted=redact,
            source_memory_id=source.id,
            source_version=source.version,
        )
        return draft, SharePreview(
            group_id, text, rules.approval(source.kind), source.version, rules.version
        )

    async def preview_share(
        self, ctx: TenantContext, memory_id: UUID, group_id: UUID
    ) -> SharePreview:
        _, preview = await self._prepare_share(ctx, memory_id, group_id, True)
        return preview

    async def share(
        self,
        ctx: TenantContext,
        memory_id: UUID,
        group_id: UUID,
        redact: bool = True,
        *,
        source_version: int | None = None,
        rules_version: int | None = None,
    ) -> Proposal:
        if (source_version is None) != (rules_version is None):
            raise InvalidMemory
        draft, current = await self._prepare_share(
            ctx, memory_id, group_id, redact or source_version is not None
        )
        if source_version is not None:
            if source_version != current.source_version:
                raise MemoryConflict(current.source_version)
            if rules_version != current.rules_version:
                raise MemoryConflict(current.rules_version)
        return await self._store.submit(ctx, draft, self._clock.now())

    async def propose(
        self,
        ctx: TenantContext,
        group_id: UUID,
        kind: MemoryKind,
        text: str,
        *,
        bot_id: UUID | None = None,
    ) -> Proposal:
        if bot_id != self._trusted_bot_id:
            raise MemoryForbidden
        rules = await self._store.rules(ctx, group_id)
        sensitivity = classify(text)
        _check_policy(kind, sensitivity, rules)
        return await self._store.submit(
            ctx,
            Submission(
                group_id,
                _publishable(text, redact=True, limit=_MAX_TEXT),
                kind,
                sensitivity,
                "observed",
                rules.version,
                bot_id=bot_id,
            ),
            self._clock.now(),
        )

    async def proposals(
        self, ctx: TenantContext, group_id: UUID, state: ProposalState | None = None
    ) -> list[Proposal]:
        self._require_user()
        return await self._store.proposals(ctx, group_id, state, self._clock.now())

    async def decide(
        self, ctx: TenantContext, proposal_id: UUID, decision: Decision, reason: str | None = None
    ) -> Proposal:
        self._require_user()
        if reason is not None:
            if classify(reason) == "sensitive":
                raise MemoryForbidden
            reason = _publishable(reason, redact=True, limit=_MAX_REASON)
        return await self._store.decide(ctx, proposal_id, decision, reason, self._clock.now())

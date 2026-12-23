"""In-memory stop rules, research documents and bot reads with the Postgres behaviour."""

from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from mantle.core.tenancy import TenantContext

from .protocol import UnitOfWork
from .research_rules_protocol import (
    BotRead,
    InvalidRule,
    OnboardingDoc,
    ResearchDoc,
    RuleConflict,
    RuleNotFound,
    StopRule,
    check_rule,
)


class InMemoryRuleStore:
    def __init__(self) -> None:
        self._rules: dict[tuple[UUID, UUID], StopRule] = {}
        self._docs: dict[tuple[UUID, UUID], ResearchDoc] = {}
        self._reads: dict[tuple[UUID, UUID, UUID], BotRead] = {}
        # (owner, entry) -> (title, extracted text or None, trust)
        self.texts: dict[tuple[UUID, UUID], tuple[str, str | None, str]] = {}
        self.entries: set[tuple[UUID, UUID]] = set()
        self.bots: set[tuple[UUID, UUID]] = set()

    async def get_rule(self, ctx: TenantContext, rule_id: UUID) -> StopRule:
        try:
            return self._rules[ctx.user_id, rule_id]
        except KeyError:
            raise RuleNotFound from None

    async def rules(self, ctx: TenantContext, scope_id: str) -> list[StopRule]:
        return sorted(
            (r for (o, _), r in self._rules.items() if o == ctx.user_id and r.scope_id == scope_id),
            key=lambda r: r.code,
        )

    async def save_rule(
        self, ctx: TenantContext, rule: StopRule, now: datetime, *, expected: int | None = None
    ) -> StopRule:
        check_rule(rule)
        if rule.doc_id is not None and (ctx.user_id, rule.doc_id) not in self._docs:
            raise InvalidRule("doc_id")
        key = (ctx.user_id, rule.id)
        old = self._rules.get(key)
        if expected is None:
            if old is not None or any(
                r.scope_id == rule.scope_id and r.code == rule.code
                for (o, _), r in self._rules.items()
                if o == ctx.user_id
            ):
                raise RuleConflict(0)
            saved = replace(rule, version=1, updated_at=now)
        else:
            if old is None:
                raise RuleNotFound
            if old.version != expected:
                raise RuleConflict(old.version)
            saved = replace(
                rule, scope_id=old.scope_id, code=old.code, version=old.version + 1, updated_at=now
            )
        self._rules[key] = saved
        return saved

    async def delete_rule(
        self, ctx: TenantContext, rule_id: UUID, *, expected: int | None = None
    ) -> None:
        old = self._rules.get((ctx.user_id, rule_id))
        if old is None:
            raise RuleNotFound
        if expected is not None and old.version != expected:
            raise RuleConflict(old.version)
        del self._rules[ctx.user_id, rule_id]

    async def docs(self, ctx: TenantContext, scope_id: str) -> list[ResearchDoc]:
        rows = [
            d for (o, _), d in self._docs.items() if o == ctx.user_id and d.scope_id == scope_id
        ]
        return sorted(rows, key=lambda d: (not d.bot_onboarding, d.priority, d.code))

    async def get_doc(self, ctx: TenantContext, doc_id: UUID) -> ResearchDoc:
        try:
            return self._docs[(ctx.user_id, doc_id)]
        except KeyError:
            raise RuleNotFound from None

    async def save_doc(
        self, ctx: TenantContext, doc: ResearchDoc, now: datetime, *, expected: int | None = None
    ) -> ResearchDoc:
        if len(doc.summary) > 1000:
            raise InvalidRule("summary")
        key = (ctx.user_id, doc.id)
        old = self._docs.get(key)
        if expected is None:
            if (ctx.user_id, doc.entry_id) not in self.entries:
                raise RuleNotFound
            if old is not None or any(
                d.scope_id == doc.scope_id and d.code == doc.code
                for (o, _), d in self._docs.items()
                if o == ctx.user_id
            ):
                raise RuleConflict(0)
            saved = replace(doc, revision=1, version=1, revised_at=now)
        else:
            if old is None:
                raise RuleNotFound
            if old.version != expected:
                raise RuleConflict(old.version)
            saved = replace(
                old,
                bot_onboarding=doc.bot_onboarding,
                priority=doc.priority,
                summary=doc.summary,
                version=old.version + 1,
            )
        self._docs[key] = saved
        return saved

    async def bump_revision(
        self,
        ctx: TenantContext,
        entry_id: UUID,
        now: datetime,
        debounce_s: int = 30,
        *,
        changed_at: datetime | None = None,
        work: UnitOfWork | None = None,
    ) -> list[ResearchDoc]:
        cutoff = now - timedelta(seconds=debounce_s)
        if changed_at is not None and changed_at > cutoff:
            return []
        bumped: list[ResearchDoc] = []
        for key, doc in list(self._docs.items()):
            if (
                key[0] == ctx.user_id
                and doc.entry_id == entry_id
                and (doc.revised_at is None or doc.revised_at <= (changed_at or cutoff))
            ):
                self._docs[key] = replace(doc, revision=doc.revision + 1, revised_at=now)
                bumped.append(self._docs[key])
        return bumped

    async def mark_read(self, ctx: TenantContext, read: BotRead) -> BotRead:
        if (ctx.user_id, read.doc_id) not in self._docs or (
            ctx.user_id,
            read.bot_id,
        ) not in self.bots:
            raise RuleNotFound
        key = (ctx.user_id, read.bot_id, read.doc_id)
        if (
            recorded := self._reads.get(key)
        ) is not None and recorded.revision_read >= read.revision_read:
            return recorded
        self._reads[key] = read
        return read

    async def onboarding(self, ctx: TenantContext, scope_id: str) -> list[OnboardingDoc]:
        docs = sorted(
            (
                d
                for (o, _), d in self._docs.items()
                if o == ctx.user_id and d.scope_id == scope_id and d.bot_onboarding
            ),
            key=lambda d: (d.priority, d.code),
        )[:20]
        out = []
        for d in docs:
            title, text, trust = self.texts.get((ctx.user_id, d.entry_id), ("", None, "untrusted"))
            out.append(
                OnboardingDoc(
                    d,
                    title,
                    text[:20000] if text is not None else None,
                    "trusted" if trust == "trusted" else "untrusted",
                )
            )
        return out

    async def reads(self, ctx: TenantContext, bot_id: UUID) -> list[BotRead]:
        return [r for (o, b, _), r in self._reads.items() if o == ctx.user_id and b == bot_id]

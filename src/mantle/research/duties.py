"""Read-only diagnostic duties. Never interpret a suggestion as an experiment action."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import BotStore
from mantle.substrate.duties_protocol import (
    DIAGNOSE,
    DutyBudgetExceeded,
    DutyDuplicate,
    DutyStore,
    DutyTask,
)
from mantle.substrate.research_events_protocol import ERROR_CLASSES, EVENT_KINDS, Event

INSTRUCTION = (
    "仅根据本次实验事件的可信分类和统计给出未验证的诊断建议。"
    "不能调用工具、写代码、启动实验或宣称已执行任何操作。证据不足要明确说明。"
)
MAX_OUTPUT = 1024
RESERVATION = 5000


class Diagnosis(BaseModel):
    model_config = ConfigDict(
        extra="forbid", strict=True, allow_inf_nan=False, hide_input_in_errors=True
    )
    diagnosis: str = Field(min_length=1, max_length=300, pattern=r"\S")
    confidence: float = Field(ge=0, le=1)
    proposed_actions: list[
        Literal["notify", "requeue", "mark_outcome", "stop_run", "draft_finding"]
    ] = Field(max_length=5)


def validate(raw: JsonObject) -> None:
    result = Diagnosis.model_validate(raw)
    if len(set(result.proposed_actions)) != len(result.proposed_actions):
        raise ValueError("Repeated advice")


async def draft(raw: JsonObject, author: str) -> JsonObject:
    validate(raw)
    return {**raw, "verified": False}


def event_copy(event: Event, seen: int) -> JsonObject:
    """No stderr, raw exception, free text, source, command line or configuration."""
    result: JsonObject = {
        "version": 1,
        "reserved_tokens": RESERVATION,
        "kind": event.kind if event.kind in EVENT_KINDS else "unknown",
        "class": event.err_class if event.err_class in ERROR_CLASSES else "unknown",
        "origin": event.source if event.source in ("server", "sdk", "supervisor") else "unknown",
        "seen": max(0, seen),
    }
    for key in ("signal", "exit_code"):
        value = event.payload.get(key)
        if type(value) is int and -255 <= value <= 255:
            result[key] = value
    return result


class Experimenter:
    def __init__(self, store: DutyStore, bots: BotStore, clock: Clock, ids: IdSource) -> None:
        self.store, self.bots, self.clock, self.ids = store, bots, clock, ids

    async def enqueue(self, ctx: TenantContext, target: str, event: Event, seen: int) -> JsonObject:
        assigned = (await self.store.assignments(ctx)).get(DIAGNOSE)
        bot = await self.bots.get(ctx, assigned) if assigned else None
        if (
            not bot
            or bot.status != "active"
            or event.scope_id not in bot.projects
            or target not in ("experimenter", bot.slug, str(bot.id))
        ):
            return {"do": "escalate_to_bot", "ok": False, "reason": "no matching project bot"}
        task = DutyTask(
            self.ids(),
            bot.id,
            DIAGNOSE,
            {
                "event_id": str(event.id),
                "project": event.scope_id,
                "run_id": str(event.run_id) if event.run_id else None,
                "fingerprint": event.fingerprint,
            },
            event_copy(event, seen),
            self.clock.now(),
            scope_id=bot.scope_id,
            description="实验员诊断 · 待核验",
        )
        try:
            await self.store.create(ctx, task)
        except DutyDuplicate:
            return {"do": "escalate_to_bot", "ok": False, "reason": "duplicate diagnosis"}
        except DutyBudgetExceeded:
            return {"do": "notify", "ok": True, "text": "本项目诊断预算已用完，实验事件待查看。"}
        return {
            "do": "escalate_to_bot",
            "ok": True,
            "task_id": str(task.id),
            "fingerprint": event.fingerprint,
        }

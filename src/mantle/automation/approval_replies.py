"""A classifier can veto a one-time reply, never broaden or redirect it."""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from mantle.substrate.device_access_protocol import Approval

type Decision = Literal["once", "deny"]
type Classifier = Callable[[UUID, str, str], Awaitable[str]]
_TIMEOUT = 2.0

# Whole utterances only. In particular, don't strip question marks, quotes,
# negations or conditions. Missing subjects are safe only for a singleton.
_ALLOW = frozenset(
    (
        "可以",
        "好的",
        "好",
        "行",
        "同意",
        "同意一次",
        "只同意这次",
        "允许",
        "允许一次",
        "允许这次",
        "本次允许",
        "仅本次允许",
        "这次可以",
        "就这一次",
        "批准",
        "批准一次",
        "批准这次",
        "确认批准",
        "确认同意",
        "通过",
        "准许",
        "可以执行",
        "同意执行",
        "可以继续",
        "请继续",
        "继续吧",
        "yes",
        "yes please",
        "ok",
        "okay",
        "go ahead",
        "approve",
        "approved",
        "allow",
        "allow once",
        "approve once",
        "just this once",
        "allow this time",
        "approve this request",
        "yes this time",
        "please proceed",
    )
)
_DENY = frozenset(
    (
        "不要",
        "不",
        "不行",
        "不可以",
        "不同意",
        "不允许",
        "拒绝",
        "拒绝这次",
        "本次拒绝",
        "拒绝执行",
        "不批准",
        "不通过",
        "不准",
        "别执行",
        "不要执行",
        "不要继续",
        "禁止",
        "不准执行",
        "驳回",
        "拒绝本次",
        "这次不行",
        "这次拒绝",
        "取消这次请求",
        "no",
        "no thanks",
        "no thank you",
        "deny",
        "denied",
        "reject",
        "do not allow",
        "do not approve",
        "don't approve",
        "don't allow",
        "do not proceed",
        "deny this request",
        "reject this request",
        "please deny",
        "do not execute",
    )
)
_NUMBERS = {
    "一": 1,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
    "first": 1,
    "second": 2,
    "third": 3,
    "fourth": 4,
    "fifth": 5,
    "sixth": 6,
    "seventh": 7,
    "eighth": 8,
    "ninth": 9,
    "tenth": 10,
}
_ZH = re.compile(
    r"(?:只|仅)?(同意|批准|允许|通过|拒绝|驳回|否决)第([一二三四五六七八九十]|[1-9][0-9]{0,2})(?:个|条|项|份)(?:请求|申请)?"
)
_EN = re.compile(
    r"(?:please )?(approve|allow|deny|reject) (?:only )?(?:the )?(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|#[1-9][0-9]{0,2})(?: one| request)?"
)
_PROMPT = (
    "Classify the owner's reply to {count} numbered approval requests. "
    "Return one JSON object with exactly decision ('once' for one-time approval, "
    "'deny' for rejection, or 'clarify'), target (one-based integer), and confidence "
    "(number 0 to 1). Never infer an unspecified target when there is more than one. "
    "Conditions, questions, multiple decisions and standing grants require clarification."
)


@dataclass(frozen=True, slots=True)
class Intent:
    target: int
    decision: Decision


def explicit_reply(text: str, count: int) -> Intent | None:
    """Find a single unambiguous, bounded candidate before contacting a model."""
    value = text.strip().lower().removesuffix("。").removesuffix(".")
    if not 1 <= count <= 200:
        return None
    if count == 1:
        if value in _ALLOW:
            return Intent(1, "once")
        if value in _DENY:
            return Intent(1, "deny")
    match = _ZH.fullmatch(value) or _EN.fullmatch(value)
    if not match:
        return None
    verb, number = match.groups()
    number = number.removeprefix("#")
    index = int(number) if number.isdecimal() else _NUMBERS[number]
    if index > count:
        return None
    return Intent(index, "deny" if verb in ("拒绝", "驳回", "否决", "deny", "reject") else "once")


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate classifier field")
    return data


async def interpret(text: str, requests: list[Approval], classify: Classifier) -> Intent | None:
    candidate = explicit_reply(text, len(requests))
    if not candidate:
        return None
    selected = requests[candidate.target - 1]
    # No request identifiers, arguments, bot output, summaries or chat history
    # are sent to the model. The output never provides an object identifier.
    try:
        answer = await asyncio.wait_for(
            classify(selected.bot_id, _PROMPT.format(count=len(requests)), text.strip()), _TIMEOUT
        )
        if len(answer) > 1024:
            return None
        data = json.loads(answer, object_pairs_hook=_object)
    except Exception:  # noqa: BLE001 - a failed classifier must leave the request pending.
        return None
    if not isinstance(data, dict) or set(data) != {"decision", "target", "confidence"}:
        return None
    score = data["confidence"]
    if (
        type(data["target"]) is not int
        or data["target"] != candidate.target
        or data["decision"] != candidate.decision
        or type(score) not in (int, float)
        or not 0.9 <= score <= 1
    ):
        return None
    return candidate

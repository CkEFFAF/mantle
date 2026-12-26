"""What one viewpoint may answer, and how its quotes are found in the text (0018 §4)."""

from collections.abc import Mapping, Sequence
from itertools import count
from typing import cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from mantle.core.protocol import JsonObject

VERSION = 2
MAX_OPINIONS = 10
INSTRUCTION = """你受邀从一个指定的视角审阅一份内容，内容的所有者会逐条决定采纳哪些意见。
- 只从 input.viewpoint 这个视角看。input.others 里的视角同时另有人看：属于它们的问题，即使你看见了也不写，免得所有者读到几遍同样的话。input.focus 是所有者这次特别想看的，优先回应。
- input.purpose 是起草这份内容时的要求；没有就按内容本身的用途判断。
- 每条意见说清一个问题：quote 从 input.content 里原样抄一句（或一小段）最能说明问题的原文，不改字；缺了东西就引用应当补在旁边的那句。problem 用一两句话说哪里不对、会造成什么后果。suggestion 用一两句话说具体改成什么，能直接照着改，不罗列备选方案。
- importance：3 会让人得出错误结论或做错事；2 明显影响质量；1 可改可不改。
- 只写你能从内容里指出依据的问题。拿不准的写明需要核实什么。不客套，不复述内容，不凑数。没有值得改的，opinions 就交空数组。
- input.again 存在时，这是按所有者采纳的意见改过的一版，只审改动：again.asked 是上次的要求，逐条看做到了没有；again.changes 是改动前后的文字，看有没有改出新问题。没做到的、改错的才写成意见，quote 抄现在这一版里的原文；做到了就不写，没动过的地方不审。again.places 供系统核对，不用管。
- 所有者要逐条读：只写值得花时间看的，通常 1 到 4 条，确实都要紧才更多，最多 10 条。不同问题分开写，先写重要的。用内容所用的语言写。"""
MAX_OUTPUT = 16_384
"""Enough for a model that thinks before it answers; a cut-off answer is no answer."""
# Marks a model tends to drop when it copies a sentence out of Markdown.
_SKIP = frozenset("*_`#>|~")


class _Opinion(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    quote: str = Field(min_length=1, max_length=600)
    problem: str = Field(min_length=1, max_length=1200)
    suggestion: str = Field(min_length=1, max_length=2000)
    importance: int = Field(strict=True, ge=1, le=3)


class _Answer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    opinions: list[_Opinion] = Field(max_length=MAX_OPINIONS)


SCHEMA: JsonObject = _Answer.model_json_schema()


def _bare(text: str) -> tuple[str, list[int]]:
    kept = [(c, i) for i, c in enumerate(text) if not c.isspace() and c not in _SKIP]
    return "".join(c for c, _ in kept), [i for _, i in kept]


def located(content: str, opinions: Sequence[_Opinion]) -> list[JsonObject]:
    """Where each quote stands. An opinion about a sentence that is not there is dropped."""
    bare, places = _bare(content)
    found: list[JsonObject] = []
    for item in opinions:
        quote = _bare(item.quote)[0]
        at = bare.find(quote) if quote else -1
        if at < 0:
            continue
        start, end = places[at], places[at + len(quote) - 1] + 1
        found.append({**item.model_dump(), "quote": content[start:end], "start": start, "end": end})
    return found


def read(data: JsonObject, raw: JsonObject) -> list[JsonObject]:
    content = data.get("content")
    if not isinstance(content, str):
        raise ValueError("No content")
    try:
        answer = _Answer.model_validate(raw)
    except ValidationError:
        raise ValueError("Invalid opinions") from None
    found = located(content, answer.opinions)
    if answer.opinions and not found:
        # Every sentence was made up or rewritten: worth one more try.
        raise ValueError("No quote is in the content")
    again = data.get("again")
    if isinstance(again, dict):
        # Only the changes were asked about. The rest was read before.
        places = [
            (int(str(place[0])), int(str(place[1])))
            for place in cast(list[list[int]], again["places"])
        ]
        found = [
            item
            for item in found
            if any(
                int(str(item["start"])) < end and int(str(item["end"])) > start
                for start, end in places
            )
        ]
    return sorted(found, key=lambda item: -int(str(item["importance"])))


def check(data: JsonObject, raw: JsonObject) -> None:
    read(data, raw)


def grouped(spans: Mapping[str, tuple[int, int]]) -> dict[str, int]:
    """Opinions about the same place get one number. The same place: half of the shorter quote."""
    numbers, groups = count(), list[tuple[int, int, int]]()
    out: dict[str, int] = {}
    for key, (start, end) in sorted(spans.items(), key=lambda item: item[1]):
        for number, first, last in reversed(groups):
            shared = min(end, last) - max(start, first)
            if 2 * shared >= min(end - start, last - first):
                out[key] = number
                break
        else:
            out[key] = next(numbers)
            groups.append((out[key], start, end))
    return out

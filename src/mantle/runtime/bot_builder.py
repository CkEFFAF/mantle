"""Turn a plain description into a bot the owner can check and create (0011 §13)."""

import json
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from mantle.core.tenancy import TenantContext

from .model import Message, ModelCall, ModelCaller, ModelUnavailable

type Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]


class BotPlan(BaseModel):
    """A proposal. Nothing exists until the owner creates it."""

    model_config = ConfigDict(extra="ignore")

    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
    summary: Short = ""
    """One line: what it does for the owner."""
    template: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,31}$")]
    instructions: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=8000)
    ]
    style: Short = ""
    workspace: Annotated[str, StringConstraints(max_length=32)] | None = None
    starters: list[Short] = Field(default_factory=list, max_length=6)
    """Things to say to it first."""
    questions: list[Short] = Field(default_factory=list, max_length=6)
    """What the description left open."""


class Choice(BaseModel):
    """Something the model may pick, by id."""

    id: str
    name: str
    about: str = ""


class PlanUnusable(RuntimeError):
    """The model answered twice without a usable plan."""


_PROMPT = """你负责替用户设计一个 Bot（长期做固定工作的 AI 助手）。用户用几句话说想要什么，你给出完整方案。

只输出一个 JSON 对象，字段如下，除 id 外都用用户所用的语言：
- name：两到八个字的名字，像同事的岗位名，不要和已有 Bot 重名。
- summary：一句话说明它替用户做什么。
- template：从「角色」里选一个 id，决定它能用哪些工具。
- instructions：给这个 Bot 的工作说明，直接对它说话。写清楚：负责什么、输入从哪里来、按什么步骤和标准做、\
交付成什么样、哪些情况必须先问用户、不做什么。要具体可执行，不要空话，200 到 800 字。
- style：它和用户说话的方式，一句话。
- workspace：从「工作面」里选一个最合适的 id，都不合适就给 null。
- starters：两到三句用户可以直接发给它的话。
- questions：用户没说清、而且会影响结果的问题，最多三个；没有就给空数组。

Bot 能在用户指定的设备上自己查看文件、运行命令。工作涉及服务器、电脑或文件时，说明里让它自己去看、自己动手，\
要先问用户的只写真正有风险的操作；不要写「你看不到机器」或「数据由用户贴给你」。
只写用户的要求和常识能支持的内容。不要声称它能用角色里没有的工具，也不要编造用户的设备、账号或文件。
用户给出「修改意见」时，在「当前方案」上改，没提到的部分保持不变。"""


def _options(title: str, choices: list[Choice]) -> str:
    rows = "\n".join(f"- {c.id}：{c.name}{'。' + c.about if c.about else ''}" for c in choices)
    return f"{title}\n{rows or '（无）'}"


def _parse(text: str) -> object:
    """Some models wrap JSON in a code fence even when asked for JSON only."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise ValueError("No object")
    return json.loads(text[start : end + 1])


async def plan_bot(
    caller: ModelCaller,
    ctx: TenantContext,
    request: str,
    *,
    templates: list[Choice],
    workspaces: list[Choice],
    taken: list[str],
    current: BotPlan | None = None,
    feedback: str = "",
) -> BotPlan:
    parts = [
        _options("角色", templates),
        _options("工作面", workspaces),
        "已有 Bot：" + ("、".join(taken) or "无"),
        "用户的要求：\n" + request,
    ]
    if current is not None:
        parts.append("当前方案：\n" + current.model_dump_json())
        parts.append("修改意见：\n" + (feedback or "重新给一版"))
    messages = [Message("system", _PROMPT), Message("user", "\n\n".join(parts))]
    known = {t.id for t in templates}
    for _ in range(2):
        text = ""
        call = ModelCall(
            profile="chat",
            messages=tuple(messages),
            max_output_tokens=8192,
            response_format="json_object",
        )
        async for piece in caller.stream(ctx, call):
            if piece.kind == "done" and piece.reply is not None:
                text = piece.reply.content
        if not text:
            raise ModelUnavailable
        try:
            plan = BotPlan.model_validate(_parse(text))
            if plan.template not in known:
                raise ValueError("Unknown role")
        except (ValueError, ValidationError, RecursionError):
            messages += [
                Message("assistant", text[:8000]),
                Message(
                    "user", "这份输出不能用。只输出一个完整的 JSON 对象，template 必须是给出的 id。"
                ),
            ]
            continue
        if plan.workspace not in {w.id for w in workspaces}:
            plan.workspace = None
        return plan
    raise PlanUnusable

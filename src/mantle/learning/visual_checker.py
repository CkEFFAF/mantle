"""Bounded, offline execution of the shared V-03 checker in a private JS worker."""

import asyncio
import json
import os
import re
import shutil
from dataclasses import asdict, dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Literal, cast

from mantle.core.protocol import JsonObject
from mantle.substrate.learning_protocol import InvalidLearning

_SLOTS = asyncio.Semaphore(2)
_DEADLINE = 4.0
_STILLS_LIMIT = 8_000_000


@dataclass(frozen=True, slots=True)
class Issue:
    level: Literal["error", "warn"]
    path: str
    code: str
    message: str
    hint: str


class InvalidVisual(InvalidLearning):
    def __init__(self, issues: tuple[Issue, ...], ids: tuple[str, ...] = ()) -> None:
        super().__init__("visual")
        self.issues = issues
        self.ids = ids
        """What the steps of this diagram may point to."""


class CheckerUnavailable(InvalidLearning):
    """Never save an unchecked draft when the worker is unavailable."""


@cache
def _sources() -> tuple[str, str, str]:
    package = files("mantle.learning")
    worker = package.joinpath("visual_worker.mjs").read_text(encoding="utf-8")
    if not package.joinpath("visuals.js").is_file():
        # Same files as the wheel, in a development checkout. No lookup from cwd.
        src = Path(__file__).resolve().parents[2]
        if src.name != "src" or not (src.parent / "pyproject.toml").is_file():
            raise FileNotFoundError
        package = src.parent / "packages/mantle-visuals/src"
    return (
        worker,
        package.joinpath("visuals.js").read_text(encoding="utf-8"),
        package.joinpath("check.js").read_text(encoding="utf-8"),
    )


async def _run(payload: str, *, frames: bool = False) -> bytes:
    worker, renderer, checker = _sources()
    node = shutil.which("node")
    if not node:
        raise CheckerUnavailable
    # Never pass deployment settings, credentials, NODE_OPTIONS, or a caller-supplied path.
    env = {"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {}
    process = await asyncio.create_subprocess_exec(
        node,
        "--permission",
        "--no-addons",
        "--experimental-vm-modules",
        "--disable-proto=throw",
        "--disallow-code-generation-from-strings",
        "--max-old-space-size=64",
        "--input-type=module",
        "--eval",
        worker,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env=env,
    )
    try:
        data = json.dumps([renderer, checker, payload, frames], ensure_ascii=False).encode()
        output, _ = await process.communicate(data)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
    if process.returncode or len(output) > (_STILLS_LIMIT if frames else 32768):
        raise CheckerUnavailable
    return output


_MESSAGES = {
    "missing_id": ("引用的图元不存在", "只能引用画面里有的元素 id"),
    "dup_id": ("组件标识重复", "为每个组件指定独立标识"),
    "id": ("组件标识不合法", "字母开头，只用字母、数字、_ 和 -，不超过 32 个"),
    "type": ("没有这种组件", "换成说明里列出的组件，或用 svg 手画"),
    "required": ("组件缺少必填字段", "补上说明里这个组件的主要字段"),
    "unknown_field": ("组件不认识这个字段", "删掉它，或换成说明里的字段"),
    "step_field": (
        "步骤不认识这个字段",
        "只用 say narrate show hi path o x dim hide grow scan send move morph camera ask cues",
    ),
    "at": ("at 的格式不对", "写成 [x,y] 或 [x,y,宽,高]，或用 layout 自动排版"),
    "role": ("颜色名不存在", "用 q k v o x hi teal mut fg"),
    "pictogram": ("没有这个图标", "换成说明里列出的图标，或用 svg 手画"),
    "component": (
        "这个组件画不出来",
        "检查 {} 里的写法和字段类型：只能用参数名、step、数字、'文字'、?: 和四则运算；"
        "引号里的字不能有 < > & 和引号",
    ),
    "expr": ("表达式无法计算", "检查 {} 里的参数名和函数名"),
    "param_id": ("参数标识不合法", "字母开头，只用字母、数字、_ 和 -"),
    "param_choice": ("选择参数需要 2–6 个选项", "补齐 options"),
    "param_range": ("数值参数的范围不对", "写 min 和 max，且 min 不大于 max"),
    "params": ("可调参数太多", "只留一两个"),
    "too_many": ("组件太多", "最多 24 个；一张图只讲一件事"),
    "too_many_steps": ("步数太多", "最多 12 步，建议 4–6 步"),
    "many_steps": ("超过 8 步", "合并或删掉次要的步骤，建议 4–6 步"),
    "steps": ("没有步骤", "至少写一步，建议 4–6 步"),
    "out_of_frame": ("有元素超出 640×360 的画面", "缩小或移动它"),
    "overlap": ("两处文字重叠", "移开其中一个，或改用 layout"),
    "text_too_long": ("文字比框长", "缩短文字，或把框加宽"),
    "svg_text_out": ("手画图里有文字超出画面", "移进 viewBox，或缩短"),
    "svg_text_overlap": ("手画图里有文字互相重叠", "重新核对每段文字的 x、y 和宽度"),
    "long_caption": ("字幕太长", "say 不超过 60 字，细节写进讲解"),
    "long_narration": ("这一步的配音太长", "narrate 不超过 140 字"),
    "board_prose": ("图里的文字太长", "不超过 16 字，只写名字、数字或短状态"),
    "many_new": ("这一步同时出现几组新东西", "拆开，每步只加一组"),
    "many_focus": ("这一步有几个焦点", "hi 只留一组"),
    "final_dim": ("最后一步有淡化的元素", "最后一步要单独能讲清全部内容，去掉 dim"),
    "panels": ("并排的面板太多", "最多两个"),
    "emoji": ("表情符号太多", "数量用图形或数字表示"),
    "emoji_repeat": ("表情符号重复", "重复的东西画出来"),
    "repeated_icon": ("同一个图标重复太多", "数量用柱状或数字表示"),
    "ask_q": ("图中提问缺少问题", "补上 q"),
    "ask_answer": ("图中提问缺少答案", "answer 写可以点选的元素 id"),
    "ask_explain": ("图中提问没有解释", "补一句为什么"),
    "tip_missing": ("提示指向的元素不存在", "只能引用画面里有的元素 id"),
    "explanation": ("讲解缺少一部分", "六部分都要写：what legend steps myths remember quiz"),
    "steps_mismatch": ("讲解的步数和图不一致", "explanation.steps 与 steps 一一对应"),
    "myths": ("常见误区建议 2 条", "补齐或删减到 2 条"),
    "explain_ref": ("讲解引用的元素不在图里", "只能引用画面里有的元素 id"),
    "cue_word": ("提示词不在配音里", "使用这一步配音原文中的词"),
    "needs_generation": ("图片待生成", "当前只显示占位图"),
    "render": ("无法渲染图解", "检查字段类型和参数表达式"),
    "render_warning": ("步骤无法准确渲染", "核对引用、scan 的目标与参数范围"),
    "motion": (
        "动作写得不完整",
        "send 写 [{from,to,text}]，move 写 [{id,to}] 或 [{id,by:[dx,dy]}]，morph 写 [{from,to}]，"
        "camera 写元素 id、[x,y,宽,高] 或 all",
    ),
    "no_change": ("这一步画面没有任何变化", "让讲到的东西动起来，或并进上一步"),
    "told_not_shown": (
        "字幕说发生了变化，画面只换了高亮",
        "用 send、move、morph、hide，或让数值随 {step} 改变，把这个动作演出来",
    ),
    "jump": ("有元素这一步突然换了位置", "用 move 让它走过去，或固定它的位置"),
    "too_busy": ("这一步同时动的东西太多", "眼睛只跟得上一两处，分成两步"),
    "final_camera": ("最后一步镜头还停在局部", '最后一步写 "camera":"all"'),
    "slideshow": (
        "全程只有出现和高亮，像幻灯片",
        "挑最关键的一步真正演出来：谁把什么送到哪里、什么变成了什么",
    ),
    "story": (
        "分镜没有写全",
        "spec 最前面写 story：{idea, example, beats:[{who, does, change}]}",
    ),
    "story_steps": ("分镜的拍数和步数不一致", "一拍对应一步"),
    "small_text": ("手画图里有太小的字", "手机上看不清，字号用 12–15"),
    "sanitized": ("SVG 含不安全的内容", "移除脚本、事件属性与外部链接"),
}


_NAME = re.compile(r"[\w.\[\] -]{1,60}")


def _report(raw: bytes) -> tuple[tuple[Issue, ...], tuple[str, ...]]:
    report = json.loads(raw)
    if not isinstance(report, list) or len(report) != 2:
        raise CheckerUnavailable
    rows, ids = report
    if (
        not isinstance(rows, list)
        or len(rows) > 32
        or not isinstance(ids, list)
        or len(ids) > 120
        or any(not isinstance(name, str) or not _NAME.fullmatch(name) for name in ids)
    ):
        raise CheckerUnavailable
    result = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise CheckerUnavailable
        level, code, path = row
        if level not in ("error", "warn") or not re.fullmatch("[a-z_]{1,40}", code):
            raise CheckerUnavailable
        if path not in ids and not re.fullmatch(r"[a-z0-9_.\[\]]{1,80}", path):
            raise CheckerUnavailable
        # Never persist active markup even when the renderer can strip it at display time.
        if code == "sanitized":
            level = "error"
        message, hint = _MESSAGES.get(
            code,
            ("图解校验未通过" if level == "error" else "图解改进建议", "对照说明里的字段和规则"),
        )
        result.append(Issue(level, path, code, message, hint))
    return tuple(result), tuple(ids)


async def check_frames(spec: JsonObject, explanation: JsonObject) -> tuple[Issue, ...]:
    """Run after preflight. Errors take priority over warnings in the capped report."""
    try:
        async with asyncio.timeout(_DEADLINE), _SLOTS:
            payload = json.dumps([spec, explanation], ensure_ascii=False, allow_nan=False)
            issues, ids = _report(await _run(payload))
    except (TimeoutError, OSError, TypeError, ValueError, RecursionError):
        raise CheckerUnavailable from None
    if any(issue.level == "error" for issue in issues):
        raise InvalidVisual(issues, ids)
    return issues


_MINOR = frozenset({"needs_generation", "unknown_field", "myths", "ask_explain", "emoji"})


def worth_a_round(issues: tuple[Issue, ...]) -> list[JsonObject]:
    """What is worth another version of a diagram that already draws."""
    return [cast(JsonObject, asdict(i)) for i in issues if i.code not in _MINOR][:12]


async def draw_stills(specs: list[JsonObject]) -> list[list[str]]:
    """Every step of approved visuals as an SVG document. For pages without scripts.

    One that no longer draws gives no steps.
    """
    if not specs:
        return []
    try:
        async with asyncio.timeout(_DEADLINE), _SLOTS:
            payload = json.dumps(specs, ensure_ascii=False, allow_nan=False)
            drawn = json.loads(await _run(payload, frames=True))
    except (TimeoutError, OSError, TypeError, ValueError, RecursionError):
        raise CheckerUnavailable from None
    if (
        not isinstance(drawn, list)
        or len(drawn) != len(specs)
        or not all(
            isinstance(steps, list)
            and all(isinstance(svg, str) and svg.startswith("<svg ") for svg in steps)
            for steps in drawn
        )
    ):
        raise CheckerUnavailable
    return drawn

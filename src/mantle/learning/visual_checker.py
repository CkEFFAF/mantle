"""Bounded, offline execution of the shared V-03 checker in a private JS worker."""

import asyncio
import json
import os
import re
import shutil
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Literal

from mantle.core.protocol import JsonObject
from mantle.substrate.learning_protocol import InvalidLearning

_SLOTS = asyncio.Semaphore(2)
_DEADLINE = 4.0


@dataclass(frozen=True, slots=True)
class Issue:
    level: Literal["error", "warn"]
    path: str
    code: str
    message: str
    hint: str


class InvalidVisual(InvalidLearning):
    def __init__(self, issues: tuple[Issue, ...]) -> None:
        super().__init__("visual")
        self.issues = issues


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


async def _run(payload: str) -> bytes:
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
        data = json.dumps([renderer, checker, payload], ensure_ascii=False).encode()
        output, _ = await process.communicate(data)
    finally:
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
            await process.wait()
    if process.returncode or len(output) > 8192:
        raise CheckerUnavailable
    return output


_MESSAGES = {
    "missing_id": ("引用的图元不存在", "用 ids 检查步骤里的目标"),
    "dup_id": ("组件标识重复", "为每个组件指定独立标识"),
    "cue_word": ("提示词不在配音里", "使用这一步配音原文中的词"),
    "needs_generation": ("图片待生成", "当前只显示占位图"),
    "render": ("无法渲染图解", "检查字段类型和参数表达式"),
    "render_warning": ("步骤无法准确渲染", "核对引用与参数范围"),
    "sanitized": ("SVG 含不安全的内容", "移除脚本、事件属性与外部链接"),
}


def _report(raw: bytes) -> tuple[Issue, ...]:
    rows = json.loads(raw)
    if not isinstance(rows, list) or len(rows) > 32:
        raise CheckerUnavailable
    result = []
    for row in rows:
        if not isinstance(row, list) or len(row) != 3:
            raise CheckerUnavailable
        level, code, path = row
        if level not in ("error", "warn") or not re.fullmatch("[a-z_]{1,40}", code):
            raise CheckerUnavailable
        if not re.fullmatch(r"[a-z0-9_.\[\]]{1,80}", path):
            raise CheckerUnavailable
        # Never persist active markup even when the renderer can strip it at display time.
        if code == "sanitized":
            level = "error"
        message, hint = _MESSAGES.get(
            code,
            ("图解校验未通过" if level == "error" else "图解改进建议", "用 check 查看对应规则"),
        )
        result.append(Issue(level, path, code, message, hint))
    return tuple(result)


async def check_frames(spec: JsonObject, explanation: JsonObject) -> tuple[Issue, ...]:
    """Run after preflight. Errors take priority over warnings in the capped report."""
    try:
        async with asyncio.timeout(_DEADLINE), _SLOTS:
            payload = json.dumps([spec, explanation], ensure_ascii=False, allow_nan=False)
            issues = _report(await _run(payload))
    except (TimeoutError, OSError, TypeError, ValueError, RecursionError):
        raise CheckerUnavailable from None
    if any(issue.level == "error" for issue in issues):
        raise InvalidVisual(issues)
    return issues

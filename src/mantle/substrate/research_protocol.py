"""Research workbench core: ideas, variants, repos, links, counters (m32 §2.1, R-01).

Everything lives in a project scope of the owner (``user:<id>/…/project:<name>``). Links connect
any two research objects of the same owner and give backlinks. Rows of other accounts raise
``ResearchNotFound``.
"""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol
from uuid import UUID

from mantle.core.grants import grant_scope
from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

type IdeaStatus = Literal["idea", "active", "concluded", "abandoned"]
type VariantStatus = Literal["idea", "ready", "queued", "running", "done", "abandoned"]
type LinkOrigin = Literal["field", "mention", "manual"]
type CounterKind = Literal["F", "C", "B", "T", "G", "D", "M"]

KINDS = (
    "idea",
    "variant",
    "run",
    "finding",
    "claim",
    "baseline",
    "snapshot",
    "board",
    "report",
    "doc",
    "paper",
    "code",
    "queue_item",
    "message",
    "asset",
)
RELS = (
    "source",
    "evidence",
    "derived_from",
    "uses_code",
    "baseline_of",
    "resolves",
    "embeds",
    "mentions",
)
IDEA_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,47}")
VARIANT_SLUG = re.compile(r"[a-z0-9][a-z0-9.-]{0,47}")


class ResearchNotFound(LookupError):
    """The row does not exist or belongs to someone else."""


class ResearchConflict(ValueError):
    def __init__(self, current: int) -> None:
        super().__init__("The item changed since it was read, or the slug is taken")
        self.current = current


class ResearchInUse(ValueError):
    """Something still depends on it: ``running``, ``queued`` or ``test_eval``."""


class InvalidResearch(ValueError):
    """A value is out of range; the message names the field."""


@dataclass(frozen=True, slots=True)
class Idea:
    id: UUID
    scope_id: str
    slug: str
    title: str
    origin: str = ""
    status: IdeaStatus = "idea"
    tags: tuple[str, ...] = ()
    conclusion: str = ""
    created_by: JsonObject = field(default_factory=dict)
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None


SIDE_TAG = "运维"
# How many variants a list holds: of an idea, of an idea of side jobs, and with the archived ones.
LISTED, SIDE_LISTED, ALL_LISTED = 500, 100, 5000
"""An idea with this tag holds side jobs (reading logs, offline analysis), not experiments."""

BRIEF = {
    "origin": 600,
    "conclusion": 1000,
    "change_summary": 400,
    "result_summary": 200,
    "analysis": 3000,
}
"""How long a bot or a token may write these. What a finding, document or paper already says is
cited with ``[[F-01]]`` and not copied (0023 §2). The owner's own texts have the wider limits."""

ANALYSIS_PARTS = ("设计", "优点", "缺点", "梯度与模块", "还不知道", "下一步")
"""The parts of a written analysis, each under its own 【heading】 (0025 §5.1)."""
SOURCED_PARTS = ("优点", "缺点")
"""Where every point says what it comes from and how sure that is."""
SUMMARY_NUMBERS = 4
"""How many measured numbers a conclusion may quote. The page shows them all beside it."""
ANALYSIS_RULE = (
    "result_summary 就是页面上的「结论」：一两句人话，说这个设计成不成立、为什么、要付什么代价，200 字以内，"
    f"最多引用 {SUMMARY_NUMBERS} 个数。指标页面上都有，不要抄；导入、看门狗、退出码等操作过程不写进记录。\n"
    "analysis 说明为什么，同样不复述指标，只引用用来说理的那一两个。按六段写，标题单独一行：\n"
    "【设计】要解决什么问题，改了哪个模块，凭什么机制会有用；和父变体、和已有方法差在哪。\n"
    "【优点】【缺点】每条一行，写成「- 现象。来源（把握）：哪个模块、哪类样本、什么机制造成的。依据：哪项检测或对照。」"
    "把握只有三种：已验证（单独改动、消融或打乱后确实变了）、有迹象（量到了相符的现象）、推测（没有量过）。"
    "缺点的来源要分清是设计本身的代价、和别的损失冲突、过拟合、数据不够，还是实现问题。"
    "现象用一句话说，不列指标；每条都要有依据。指标涨跌和同轮对照只说明有没有变，不说明为什么："
    "只有它们时只能标推测。没有就写「没有」和理由。一个种子的涨跌不算已验证。\n"
    "【梯度与模块】每条一行：各损失在关键模块里的梯度占比和方向冲突，训练和验证的梯度方向是否一致，"
    "特征逐级（编码、融合、图网络、分类头）变好还是变差，新模块有没有被用上；说明这意味着什么。\n"
    "【还不知道】哪些原因没有验证，缺哪项检测。\n"
    "【下一步】针对上面某个来源的改法，和能推翻它的检验。"
)
"""What a bot is told wherever it is asked for an analysis (0025 §5.1)."""
EVIDENCE_FIRST = (
    "写之前先拿证据：看专项检测（分组、打乱、梯度）和逐类结果；没有登记的，用留下的检查点离线量一次"
    "（device.run，not_experiment=true，不占训练的卡），量不了的写进【还不知道】，不要编原因。"
)

_PART = re.compile(r"^[ \t]*【([^】\n]{1,20})】", re.MULTILINE)
_SOURCE = re.compile(r"来源（(?:已验证|有迹象|推测)）：")
_MEASURED = re.compile(r"\d+\.\d+|\d+\s*[%％]")
POINT_NUMBERS = 2
"""How many measured numbers may stand in a point before its source is named."""
STILL_RUNNING = "训练还没停，分析等它停下后再写；途中的数字曲线里已经有。"


def analysis_parts(text: str) -> dict[str, str]:
    """What stands under each heading. A text without headings has no parts."""
    found = list(_PART.finditer(text))
    ends = [m.start() for m in found[1:]] + [len(text)] * bool(found)
    return {m[1].strip(): text[m.end() : end].strip() for m, end in zip(found, ends, strict=True)}


def analysis_gaps(text: str) -> list[str]:
    """What a written analysis still lacks, in words its writer can act on."""
    parts = analysis_parts(text)
    gaps = [f"【{name}】" for name in ANALYSIS_PARTS if not parts.get(name)]
    for name in SOURCED_PARTS:
        said = parts.get(name, "")
        if not said:
            continue
        points = [line.strip() for line in said.splitlines() if line.strip()]
        # The reason may stand on the lines below a bare 没有.
        bare = not any(ch.isalnum() for ch in points[0][2:])
        listed = any(line.startswith("- ") for line in points)
        if said.startswith("没有") and (len(points) == 1 or (bare and not listed)):
            reason = said[2:].replace("依据：", "").replace("理由：", "")
            if not any(ch.isalnum() for ch in reason):
                gaps.append(f"【{name}】写「没有」时要给出理由")
            continue
        for line in points:
            source = _SOURCE.search(line)
            if (
                not line.startswith("- ")
                or not source
                or not any(ch.isalnum() for ch in line[2 : source.start()])
            ):
                gaps.append(f"【{name}】每条写明现象和「来源（已验证、有迹象或推测）：」")
                break
            cause, _, evidence = line[source.end() :].partition("依据：")
            if not any(ch.isalnum() for ch in cause) or not any(ch.isalnum() for ch in evidence):
                gaps.append(f"【{name}】每条的「来源」和「依据：」都要写内容")
                break
            if len(_MEASURED.findall(line[: source.start()])) > POINT_NUMBERS:
                gaps.append(f"【{name}】的现象改成一句话，不要列指标")
                break
    return gaps


def summary_gaps(text: str) -> list[str]:
    """A conclusion is a judgement, not a list of metrics."""
    many = len(_MEASURED.findall(text))
    return [f"结论引用了 {many} 个数，最多 {SUMMARY_NUMBERS} 个"] if many > SUMMARY_NUMBERS else []


@dataclass(frozen=True, slots=True)
class Variant:
    id: UUID
    idea_id: UUID
    slug: str
    title: str
    parent_id: UUID | None = None
    change_summary: str = ""
    config: JsonObject = field(default_factory=dict)
    code_refs: tuple[JsonObject, ...] = ()
    status: VariantStatus = "idea"
    result_summary: str = ""
    key_metric: JsonObject | None = None
    created_by: JsonObject = field(default_factory=dict)
    version: int = 1
    created_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class Repo:
    id: UUID
    scope_id: str
    name: str
    device_id: UUID | None
    path: str
    remote_url: str | None = None
    version: int = 1


@dataclass(frozen=True, slots=True)
class Link:
    id: UUID
    src_kind: str
    src_id: UUID
    dst_kind: str
    rel: str
    dst_id: UUID | None = None
    dst_key: str | None = None
    origin: LinkOrigin = "manual"
    created_by: JsonObject = field(default_factory=dict)
    created_at: datetime | None = None


def check_scope(ctx: TenantContext, scope_id: str) -> None:
    try:
        canonical = grant_scope(scope_id)
    except ValueError:
        raise InvalidResearch("scope_id") from None
    if (
        not scope_id.startswith(f"user:{ctx.user_id}/")
        or "/project:" not in scope_id
        or scope_id != canonical
    ):
        raise InvalidResearch("scope_id")


def check_idea(idea: Idea) -> None:
    if IDEA_SLUG.fullmatch(idea.slug) is None:
        raise InvalidResearch("slug")
    if (
        not idea.title.strip()
        or len(idea.title) > 120
        or len(idea.origin) > 8000
        or len(idea.conclusion) > 8000
    ):
        raise InvalidResearch("title")
    if len(idea.tags) > 16 or any(not t.strip() or len(t) > 40 for t in idea.tags):
        raise InvalidResearch("tags")


def check_variant(variant: Variant) -> None:
    if VARIANT_SLUG.fullmatch(variant.slug) is None:
        raise InvalidResearch("slug")
    if (
        not variant.title.strip()
        or len(variant.title) > 120
        or len(variant.change_summary) > 2000
        or len(variant.result_summary) > 4000
    ):
        raise InvalidResearch("title")
    if len(variant.code_refs) > 32:
        raise InvalidResearch("code_refs")
    for ref in variant.code_refs:
        commit = ref.get("commit")
        if (
            not isinstance(commit, str)
            or re.fullmatch(r"[0-9a-f]{40}", commit) is None
            or not isinstance(ref.get("path"), str)
        ):
            raise InvalidResearch("code_refs")


def check_link(link: Link) -> None:
    if link.src_kind not in KINDS or link.dst_kind not in KINDS or link.rel not in RELS:
        raise InvalidResearch("kind")
    if (link.dst_id is None) == (link.dst_key is None):
        raise InvalidResearch("dst")
    if link.dst_key is not None and len(link.dst_key) > 400:
        raise InvalidResearch("dst_key")


class ResearchStore(Protocol):
    async def ideas(self, ctx: TenantContext, scope_id: str | None = None) -> list[Idea]: ...

    async def get_idea(self, ctx: TenantContext, idea_id: UUID) -> Idea: ...

    async def save_idea(
        self, ctx: TenantContext, idea: Idea, now: datetime, *, expected: int | None = None
    ) -> Idea: ...

    async def delete_idea(self, ctx: TenantContext, idea_id: UUID, expected: int) -> None:
        """With its variants, its notes and every link to them. Runs stay, without a variant.
        ``ResearchInUse`` while one of them is queued or runs, or has a test evaluation."""
        ...

    async def variants(
        self, ctx: TenantContext, idea_id: UUID, *, archived: bool = False
    ) -> list[Variant]:
        """Oldest first. An idea of side jobs (``SIDE_TAG``) lists the ``SIDE_LISTED`` used last;
        the older ones are archived by that alone: nothing is stored or lost, and one that is used
        again is back. ``archived`` lists those too. What waits or runs is never archived."""
        ...

    async def find_variant(self, ctx: TenantContext, idea_id: UUID, slug: str) -> Variant | None:
        """By its name, archived or not: a list is cut off, a name is not."""
        ...

    async def count_variants(self, ctx: TenantContext, idea_id: UUID) -> int: ...

    async def get_variant(self, ctx: TenantContext, variant_id: UUID) -> Variant: ...

    async def save_variant(
        self, ctx: TenantContext, variant: Variant, now: datetime, *, expected: int | None = None
    ) -> Variant: ...

    async def delete_variant(self, ctx: TenantContext, variant_id: UUID, expected: int) -> None:
        """As ``delete_idea``, for one variant. Those derived from it lose their parent."""
        ...

    async def repos(self, ctx: TenantContext, scope_id: str | None = None) -> list[Repo]: ...

    async def save_repo(
        self, ctx: TenantContext, repo: Repo, now: datetime, *, expected: int | None = None
    ) -> Repo: ...

    async def links(
        self,
        ctx: TenantContext,
        *,
        src_id: UUID | None = None,
        dst_id: UUID | None = None,
        dst_key: str | None = None,
    ) -> list[Link]: ...

    async def add_link(self, ctx: TenantContext, link: Link, now: datetime) -> Link:
        """Idempotent: the same link returns the stored one."""
        ...

    async def delete_link(self, ctx: TenantContext, link_id: UUID) -> None: ...

    async def next_code(self, ctx: TenantContext, scope_id: str, kind: CounterKind) -> int:
        """Allocate the next number of a kind in a project (F-01, C-01, …)."""
        ...

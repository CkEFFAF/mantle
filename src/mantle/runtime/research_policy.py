"""Research tools: policy names and the sole project a task may address."""

from collections.abc import Collection, Mapping
from datetime import datetime
from types import MappingProxyType
from uuid import UUID

from mantle.core.grants import grant_scope
from mantle.core.permissions import RESEARCH_ACTIONS, ActionClass, ResearchAction
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.reminders_protocol import REMIND

from .permissions import ActionRequest, evaluate

DOC_DRAFT = "research.doc.draft"
CITE = "research.cite"
"""Reads the source and keeps the checked quote. Nothing the owner sees changes (0019 §4)."""
QUEUE = "research.queue"
PLAN = "research.queue.plan"
WEEKLY = "research.weekly"
WEEKLY_WRITE = "research.weekly.write"
RESEARCH_READS = frozenset(
    {
        "research.ideas",
        "research.idea",
        "research.variant",
        "research.search",
        "research.backlinks",
        "research.codebase",
        "research.read",
        QUEUE,
        WEEKLY,
    }
)
DIRECT = frozenset({REMIND, PLAN, WEEKLY_WRITE})
"""Writes that take effect at once instead of waiting as a suggestion."""
RESEARCH_WRITES: Mapping[str, ResearchAction] = MappingProxyType(
    {
        REMIND: ResearchAction.ARCHIVE_WRITE,
        PLAN: ResearchAction.ARCHIVE_WRITE,
        # Texts of a report the owner reads, nothing of the archive.
        WEEKLY_WRITE: ResearchAction.ARCHIVE_WRITE,
        "research.idea.create": ResearchAction.ARCHIVE_WRITE,
        "research.idea.update": ResearchAction.ARCHIVE_WRITE,
        "research.variant.derive": ResearchAction.ARCHIVE_WRITE,
        "research.variant.update": ResearchAction.ARCHIVE_WRITE,
        "research.finding.add": ResearchAction.FINDING_WRITE,
        "research.finding.update": ResearchAction.FINDING_WRITE,
        "research.claim.update": ResearchAction.FINDING_WRITE,
        "research.queue.submit": ResearchAction.QUEUE_SUBMIT,
        "research.queue.reorder": ResearchAction.QUEUE_REORDER,
        "research.run.stop": ResearchAction.RUN_STOP,
        "research.baseline.register": ResearchAction.BASELINE_WRITE,
        "research.test_eval.request": ResearchAction.TEST_EVAL_REQUEST,
        "research.board.design": ResearchAction.ARCHIVE_WRITE,
        "research.snapshot.create": ResearchAction.ARCHIVE_WRITE,
        # A draft waits for the owner; editing a document that exists stays DOC_EDIT.
        DOC_DRAFT: ResearchAction.ARCHIVE_WRITE,
    }
)

REVIEWED = frozenset(
    {
        DOC_DRAFT,
        "research.idea.create",
        "research.idea.update",
        "research.variant.derive",
        "research.variant.update",
        "research.finding.add",
        "research.finding.update",
        "research.claim.update",
        "research.baseline.register",
        "research.board.design",
        "research.snapshot.create",
    }
)
"""Suggestions about the archive and nothing else. The owner reads each before it is kept, so
every bot of a research project may make them (0023 §4)."""


def is_research_tool(name: str) -> bool:
    return name == REMIND or name.startswith("research.")


def research_category(name: str) -> ActionClass | None:
    if name in RESEARCH_READS or name == CITE:
        return "read"
    action = RESEARCH_WRITES.get(name)
    return RESEARCH_ACTIONS[action] if action is not None else None


def from_own_device(bot: Bot, trust: str, tainted_by: Collection[str]) -> bool:
    """A local agent's call, marked by the server as coming from the bot's own device."""
    device = bot.runtime.get("device_id")
    return (
        bot.runtime.get("kind") in ("acp", "local_agent")
        and isinstance(device, str)
        and trust == "untrusted"
        and f"device:{device}" in tainted_by
    )


def research_project(bot: Bot, scope: str | None, owner: UUID, *, acp: bool = False) -> str | None:
    """Don't fall back to a bot scope or infer a target from another project."""
    allowed_kinds = ("acp", "local_agent") if acp else ("native",)
    if not scope or bot.runtime.get("kind") not in allowed_kinds or bot.status != "active":
        return None
    try:
        if grant_scope(scope) != scope:
            return None
    except ValueError:
        return None
    parts = scope.split("/")
    if parts[0] != f"user:{owner}":
        return None
    index = 2 if parts[1:2] == ["domain:research"] else 1
    if len(parts) <= index or not parts[index].startswith("project:"):
        return None
    if any(
        p.startswith(("project:", "domain:", "user:", "group:", "global:"))
        for p in parts[index + 1 :]
    ):
        return None
    project = "/".join(parts[: index + 1])
    return project if project in bot.projects else None


def research_granted(bot: Bot, project: str, name: str) -> bool:
    # Explicit grants for the queue, runs, test evaluations and legacy projects. Dedicated
    # research projects automatically get the inspection tools (0011 §2), bot.remind, what the
    # owner reviews before it is kept (0023 §4) and the quotes that go into it.
    if name in RESEARCH_READS or name in REVIEWED or name in (REMIND, PLAN, CITE, WEEKLY_WRITE):
        # How a waiting run uses a machine is the bots' to decide (m32 Q-02).
        # Self-reminders drive the bot-led loop (m32 §0.4), so they come with the project.
        return "/domain:research/" in project or name in bot.tools
    return name in RESEARCH_WRITES and name in bot.tools


def offered_research_tools(
    bot: Bot, project: str | None, now: datetime, *, permissions: bool
) -> set[str]:
    """Only advertise usable tools. The live policy is still checked on each call."""
    if not project:
        return set()
    allowed = set[str]()
    for name in RESEARCH_READS | RESEARCH_WRITES.keys() | {CITE}:
        category = research_category(name)
        if category is None or not research_granted(bot, project, name):
            continue
        request = ActionRequest(
            bot.id,
            None,
            category,
            project,
            action=RESEARCH_WRITES.get(name),
            read_roots=((project, True),) if category == "read" else (),
        )
        decision = evaluate(bot, request, now)
        if decision.result == "deny":
            continue
        if not permissions and (name == CITE or category != "read" or decision.result != "allow"):
            continue
        allowed.add(name)
    return allowed

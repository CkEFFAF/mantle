"""Bind the standard learning tool handlers to a private task snapshot and one draft."""

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.bots_protocol import Bot
from mantle.substrate.learning_protocol import InvalidLearning

from .learning_tools import LearningCall, LearningHandler, build_learning_tools
from .tools import Handler, Tool, ToolError, ToolResult, check_arguments

SUBMIT_PLAN = "learning.plan.submit"
SUBMIT_SECTION = "learning.section.submit"
VISUAL_TRIES = 6


class DutyTools:
    """No access to live workspace services. Publication never happens during a tool call."""

    def __init__(
        self,
        ctx: TenantContext,
        bot: Bot,
        snapshot: JsonObject,
        allowed: tuple[str, ...],
        validate: Callable[[JsonObject], None],
        *,
        inspect_visual: Callable[[JsonObject], Awaitable[Sequence[Mapping[str, JsonValue]]]],
        library: Sequence[Tool] = (),
        submit: tuple[str, Callable[[JsonObject], Awaitable[None]]] | None = None,
    ) -> None:
        """``library`` holds live read-only tools of this duty. ``submit`` is one tool that takes
        the whole draft, and the check behind it."""
        self._context = LearningCall(ctx, bot)
        self._snapshot = snapshot
        self._validate = validate
        self._inspect_visual = inspect_visual
        self._visual_attempts = 0
        self._advised: list[JsonObject] = []
        self.draft: JsonObject | None = None
        self._handlers: dict[str, LearningHandler] = {}
        tools = build_learning_tools(
            suggest=self._suggest,
            graph_text=self._graph,
            chapter_text=self._chapter,
            write_section=self._section,
            write_question=self._stage,
            suggest_edit=self._stage,
            write_visual=self._stage,
            explain_from_known=self._explain,
            duty_handlers=self._handlers,
        )
        self._catalog = {"mantle." + tool.name: tool for tool in tools if tool.name in allowed}
        for tool in library:
            self._catalog["mantle." + tool.name] = tool
            self._handlers[tool.name] = cast(LearningHandler, tool.handler)
        if submit is not None:
            name, self._accept = submit
            self._catalog["mantle." + name] = Tool(
                name,
                "Hand in the whole draft. The answer says which part is wrong, if any.",
                {
                    "type": "object",
                    "properties": {"draft": {"type": "object"}},
                    "required": ["draft"],
                    "additionalProperties": False,
                },
                "record.write",
                cast(Handler, self._whole),
            )
            self._handlers[name] = self._whole

    @property
    def visual_submitted(self) -> bool:
        return self._visual_attempts > 0

    async def call(self, name: str, args: JsonObject) -> str:
        if name == "mantle.tools" and not args:
            return json.dumps(
                [
                    {
                        "name": key,
                        "description": (
                            "Read only the task snapshot."
                            if tool.action_class == "read"
                            else "Return one candidate for validation and user review. No changes are published."
                        ),
                        "inputSchema": tool.parameters,
                    }
                    for key, tool in self._catalog.items()
                ]
            )
        tool = self._catalog.get(name)
        if tool is None or check_arguments(tool.parameters, args):
            raise ToolError("Unavailable duty tool or arguments")
        if tool.name == "learning.visual.write":
            if self.draft is not None or self._visual_attempts >= VISUAL_TRIES:
                raise ToolError("Visual submission unavailable")
            self._visual_attempts += 1
            # Validate the snapshot binding before doing any expensive work.
            # The normal staging guard also resolves concurrent valid submissions.
            args = deepcopy(args)
            self._validate(args)
            advice = await self._inspect_visual(args)
            if (
                advice
                and self.draft is None
                and len(self._advised) < 2
                and args not in self._advised
                and self._visual_attempts < VISUAL_TRIES
            ):
                # Twice, while it is cheap to change. The same diagram handed in again is taken.
                self._advised.append(deepcopy(args))
                return json.dumps(
                    {
                        "status": "还没有收下：画得出来，但这些地方会影响看懂。改好再交一次；确认不用改就原样再交。",
                        "advice": list(advice),
                    },
                    ensure_ascii=False,
                )
        result = await self._handlers[tool.name](self._context, args)
        return result.content

    async def _whole(self, _call: object, args: Mapping[str, JsonValue]) -> ToolResult:
        draft = deepcopy(args["draft"])
        if self.draft is not None:
            raise ToolError("The draft is already handed in")
        assert isinstance(draft, dict)
        try:
            await self._accept(draft)
        except InvalidLearning as error:
            # Only the place, never the text: the agent knows what it wrote there.
            return ToolResult(f"没有收下，请改好再交：{error}", ok=False)
        self.draft = draft
        return ToolResult("已收下，等用户查看。最后回复“已提交”即可。")

    def _records(self, key: str) -> list[JsonObject]:
        rows = self._snapshot.get(key)
        return [item for item in rows if isinstance(item, dict)] if isinstance(rows, list) else []

    async def _graph(self, _ctx: TenantContext, space: UUID | None, query: str | None) -> str:
        if space is not None and str(space) != self._snapshot.get("space_id"):
            raise ToolError("Unavailable space")
        nodes = [
            n
            for n in self._records("nodes")
            if not query or query.casefold() in str(n.get("label", "")).casefold()
        ]
        ids = {str(n["id"]) for n in nodes}
        links = [
            link
            for link in self._records("links")
            if str(link["src"]) in ids and str(link["dst"]) in ids
        ]
        return json.dumps({"nodes": nodes, "links": links}, ensure_ascii=False)

    async def _explain(self, _ctx: TenantContext, space: UUID | None, query: str | None) -> str:
        if space is not None and str(space) != self._snapshot.get("space_id"):
            raise ToolError("Unavailable space")
        nodes = self._records("nodes")
        wanted = (query or "").strip().casefold()
        targets = [n for n in nodes if str(n.get("label", "")).casefold() == wanted]
        if len(targets) != 1:
            return "[]"
        target = targets[0]["id"]
        known = {
            str(n["id"]): n
            for n in nodes
            if n["id"] != target and n.get("known_state") == "confirmed"
        }
        matches = []
        for link in self._records("links"):
            # Existing task snapshots contain accepted links only and omit status.
            if (
                link.get("status", "accepted") != "accepted"
                or link.get("type") == "undecided"
                or link.get("verified") is not True
                or target not in (link["src"], link["dst"])
            ):
                continue
            other = link["dst"] if link["src"] == target else link["src"]
            if str(other) in known:
                matches.append({"node": known[str(other)], "link": link})
        return json.dumps(matches[:5], ensure_ascii=False)

    async def _chapter(self, _ctx: TenantContext, chapter: UUID) -> str:
        if str(chapter) != self._snapshot.get("chapter_id"):
            raise ToolError("Unavailable chapter")
        return json.dumps(self._snapshot, ensure_ascii=False)

    async def _stage(self, _ctx: TenantContext, draft: JsonObject, _author: str) -> str:
        if self.draft is not None:
            raise ToolError("A draft is already staged")
        self._validate(draft)
        self.draft = draft
        return "Draft received for review."

    async def _section(
        self,
        ctx: TenantContext,
        chapter: UUID,
        idx: int,
        title: str,
        blocks: JsonValue,
        author: str,
    ) -> str:
        return await self._stage(
            ctx, {"chapter_id": str(chapter), "idx": idx, "title": title, "blocks": blocks}, author
        )

    async def _suggest(
        self,
        ctx: TenantContext,
        source: UUID | None,
        space: UUID | None,
        nodes: list[JsonValue],
        links: list[JsonValue],
        trust: str,
    ) -> str:
        if source is None:
            raise ToolError("Source required")
        draft: JsonObject = {"source_id": str(source), "nodes": nodes, "links": links}
        if space is not None:
            draft["space_id"] = str(space)
        return await self._stage(ctx, draft, trust)

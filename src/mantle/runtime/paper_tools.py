"""Paper tools for bots: find, read, propose key points and write translations (m33 §3.4).

Text from a paper is untrusted. A key point is always a proposal the reader confirms.
"""

from collections.abc import Awaitable, Callable, Mapping
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.substrate.papers_protocol import (
    CATEGORIES,
    Block,
    InvalidPaper,
    PaperConflict,
    PaperNotFound,
    PaperStore,
)

from .tools import Tool, ToolContext, ToolError, ToolResult

type Propose = Callable[
    [TenantContext, UUID, list[JsonObject], JsonObject], Awaitable[tuple[int, list[str]]]
]
type Translate = Callable[
    [TenantContext, UUID, str, dict[str, str], str], Awaitable[tuple[int, list[str]]]
]
type Untranslated = Callable[[TenantContext, UUID, str, int], Awaitable[list[Block]]]
# Bytes. Longer results go through the isolated reader, which returns facts instead of the exact
# text that quoting and translating need (m13; ``trust.reader``).
_BATCH = 5_400


def _paper(args: Mapping[str, JsonValue]) -> UUID:
    try:
        return UUID(str(args.get("paper_id", "")))
    except ValueError:
        raise ToolError("Expected a paper id") from None


def _line(b: Block) -> str:
    text = b.latex or b.text
    if b.kind in ("figure", "table"):
        text = f"{b.kind} {b.number or ''}: {b.caption}" + (f"\n{b.text}" if b.text else "")
    elif b.kind == "heading":
        text = "#" * max(1, b.level) + f" {b.section_no} {b.text}"
    return f"[{b.anchor}] {text}"


def paper_reading(store: PaperStore) -> list[Tool]:
    """Only finding and reading, for work that has no chat (0020)."""

    async def nothing(*_: object) -> tuple[int, list[str]]:
        raise ToolError("Unavailable")

    async def no_blocks(*_: object) -> list[Block]:
        raise ToolError("Unavailable")

    tools = build_paper_tools(store, propose=nothing, translate=nothing, untranslated=no_blocks)
    return [tool for tool in tools if tool.name in ("paper.search", "paper.read")]


def build_paper_tools(
    store: PaperStore, *, propose: Propose, translate: Translate, untranslated: Untranslated
) -> list[Tool]:
    async def search(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        query = str(args.get("query") or "")
        rows = await store.papers(call.tenant, query=query, limit=20)
        lines = [
            f"{r.paper.id} · {r.paper.title} · {r.paper.parse_status} · {r.paper.reading_status}"
            for r in rows
        ]
        for hit in await store.search(call.tenant, query, limit=15):
            lines.append(f"{hit.paper_id} [{hit.anchor}] {hit.excerpt}")
        return ToolResult("\n".join(lines) or "No papers found.", trust="untrusted")

    async def read(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        key = _paper(args)
        try:
            paper = await store.get(call.tenant, key)
            if paper.parse_status != "ready" and not paper.structure_version:
                raise ToolError("This paper is not parsed yet.")
            if args.get("outline"):
                outline = await store.outline(call.tenant, key)
                rows = [*outline.headings, *outline.artifacts]
                head = f"{paper.title} — {', '.join(paper.authors[:8])}\n"
                head += f"{outline.blocks} blocks, {outline.text_chars} characters\n"
                return ToolResult(
                    head + "\n".join(f"{b.seq} {_line(b)[:200]}" for b in rows), trust="untrusted"
                )
            if args.get("untranslated"):
                blocks = await untranslated(call.tenant, key, "zh", 20)
                if not blocks:
                    return ToolResult("Every paragraph is translated.")
            elif anchors := args.get("anchors"):
                names = tuple(str(a) for a in cast(list[JsonValue], anchors))
                blocks = await store.find_blocks(call.tenant, key, names)
            else:
                blocks = await store.blocks(
                    call.tenant, key, start=int(cast(int, args.get("start") or 0)), limit=120
                )
        except PaperNotFound:
            raise ToolError("No such paper") from None
        lines: list[str] = []
        size, last = 0, None
        for b in blocks:
            line = _line(b)
            if size + len(line.encode()) > _BATCH and lines:
                break
            lines.append(line)
            size += len(line.encode()) + 1
            last = b
        if not lines:
            return ToolResult("No more blocks.")
        more = f"\n(next: start={last.seq + 1})" if last and "start" in args else ""
        return ToolResult("\n".join(lines) + more, trust="untrusted")

    async def key_points(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        try:
            marks = await store.marks(call.tenant, _paper(args))
        except PaperNotFound:
            raise ToolError("No such paper") from None
        lines = [
            f"[{m.anchor}] {m.kind} {m.category or ''} {m.status}: {m.summary or m.body} "
            f"「{m.quote[:200]}」"
            for m in marks
        ]
        return ToolResult("\n".join(lines) or "No marks yet.", trust="untrusted")

    async def mark(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        items = [dict(i) for i in cast(list[JsonObject], args.get("items") or [])]
        author: JsonObject = {"kind": "bot", "id": str(call.bot.id), "name": call.bot.name[:80]}
        try:
            done, refused = await propose(call.tenant, _paper(args), items, author)
        except PaperNotFound:
            raise ToolError("No such paper") from None
        except PaperConflict:
            raise ToolError("This paper has too many marks") from None
        note = f"{done} key points proposed; the user decides which to keep."
        return ToolResult("\n".join([note, *refused]), ok=bool(done or not refused))

    async def write(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        rows = cast(list[JsonObject], args.get("items") or [])
        items = {str(r["anchor"]): str(r["text"]) for r in rows}
        try:
            done, refused = await translate(
                call.tenant, _paper(args), str(args.get("lang") or "zh"), items, call.bot.name
            )
        except PaperNotFound:
            raise ToolError("No such paper") from None
        except InvalidPaper:
            raise ToolError("Only Chinese (zh) translations are supported") from None
        return ToolResult("\n".join([f"{done} paragraphs saved.", *refused]), ok=bool(done))

    paper_id: dict[str, JsonValue] = {"type": "string", "maxLength": 36}

    def schema(required: list[JsonValue], **properties: JsonValue) -> dict[str, JsonValue]:
        return {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }

    return [
        Tool(
            "paper.search",
            "List the user's papers and find passages containing the query text.",
            schema([], query={"type": "string", "maxLength": 200}),
            "read",
            search,
        ),
        Tool(
            "paper.read",
            "Read a paper. outline=true gives headings, figures and tables; start=N reads blocks "
            "from N on; anchors reads named blocks; untranslated=true gives paragraphs without a "
            "Chinese translation. Each block starts with its [anchor].",
            schema(
                ["paper_id"],
                paper_id=paper_id,
                outline={"type": "boolean"},
                start={"type": "integer", "minimum": 0, "maximum": 5000},
                anchors={
                    "type": "array",
                    "items": {"type": "string", "maxLength": 80},
                    "maxItems": 60,
                },
                untranslated={"type": "boolean"},
            ),
            "read",
            read,
        ),
        Tool(
            "paper.key_points",
            "Read the key points, highlights and comments on a paper.",
            schema(["paper_id"], paper_id=paper_id),
            "read",
            key_points,
        ),
        Tool(
            "paper.mark",
            "Propose key points. quote must copy one passage of the block exactly; summary is one "
            "Chinese sentence. The user confirms or rejects each.",
            schema(
                ["paper_id", "items"],
                paper_id=paper_id,
                items={
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 30,
                    "items": schema(
                        ["anchor", "category", "summary"],
                        anchor={"type": "string", "maxLength": 80},
                        category={"type": "string", "enum": cast(JsonValue, list(CATEGORIES))},
                        quote={"type": "string", "maxLength": 2000},
                        summary={"type": "string", "minLength": 1, "maxLength": 300},
                    ),
                },
            ),
            "record.write",
            mark,
        ),
        Tool(
            "paper.translate",
            "Save Chinese translations of paragraphs. Keep $…$ formulas and [12] citations as is.",
            schema(
                ["paper_id", "items"],
                paper_id=paper_id,
                lang={"type": "string", "enum": ["zh"]},
                items={
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 40,
                    "items": schema(
                        ["anchor", "text"],
                        anchor={"type": "string", "maxLength": 80},
                        text={"type": "string", "minLength": 1, "maxLength": 20000},
                    ),
                },
            ),
            "record.write",
            write,
        ),
    ]

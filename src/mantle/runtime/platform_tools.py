"""Tools that let a bot run Mantle itself for its owner: bots and group chats (0011 §13).

Looking and arranging chats follow the bot's ordinary rules. Creating or changing a bot is an
``agent`` action, so the default policy asks the owner first.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol
from uuid import UUID

from pydantic import JsonValue

from mantle.core.tenancy import TenantContext

from .tools import ActionClass, Tool, ToolContext, ToolError, ToolResult

PLATFORM_TOOLS = frozenset(
    {"bots.list", "bots.create", "bots.update", "chats.list", "chats.create", "chats.update"}
)


class PlatformError(ValueError):
    """A refusal whose message is safe to show the model."""


@dataclass(frozen=True, slots=True)
class BotCard:
    id: UUID
    name: str
    status: str
    about: str
    workspaces: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ChatCard:
    id: UUID
    title: str
    bots: tuple[str, ...]
    people: int
    workspace: str | None


@dataclass(frozen=True, slots=True)
class NewBot:
    name: str
    role: str
    instructions: str
    style: str = ""
    workspace: str | None = None


class Platform(Protocol):
    async def bots(self, ctx: TenantContext) -> list[BotCard]: ...
    async def chats(self, ctx: TenantContext) -> list[ChatCard]: ...
    async def create_bot(self, ctx: TenantContext, new: NewBot) -> BotCard: ...
    async def update_bot(
        self,
        ctx: TenantContext,
        bot: UUID,
        name: str | None,
        instructions: str | None,
        style: str | None,
    ) -> BotCard: ...
    async def create_chat(
        self, ctx: TenantContext, title: str, bots: tuple[UUID, ...], workspace: str | None
    ) -> ChatCard: ...
    async def update_chat(
        self,
        ctx: TenantContext,
        chat: UUID,
        title: str | None,
        add: tuple[UUID, ...],
        remove: tuple[UUID, ...],
    ) -> ChatCard: ...


def _names(value: JsonValue | None) -> list[str]:
    return [str(v).strip().lstrip("@") for v in value] if isinstance(value, list) else []


def _find(bots: Sequence[BotCard], name: str) -> BotCard:
    """Bots are named by the people using them, so names work as well as ids."""
    found = [b for b in bots if str(b.id) == name] or [b for b in bots if b.name == name]
    if len(found) != 1:
        known = "、".join(b.name for b in bots[:40])
        raise ToolError(
            f"{'Several bots are' if found else 'No bot is'} called {name[:80]}. Known bots: {known}"
        )
    return found[0]


def _optional(value: JsonValue | None) -> str | None:
    return str(value).strip() or None if value is not None else None


def _bot_line(bot: BotCard) -> str:
    places = "、".join(bot.workspaces) or "none"
    return f"- {bot.name} (id {bot.id}; {bot.status}; workspaces: {places}) {bot.about}".rstrip()


def _chat_line(chat: ChatCard) -> str:
    where = f"; workspace: {chat.workspace}" if chat.workspace else ""
    return f"- {chat.title} (id {chat.id}; people: {chat.people}{where}) bots: {'、'.join(chat.bots) or 'none'}"


def build_platform_tools(platform: Platform) -> list[Tool]:
    async def list_bots(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        rows = await platform.bots(call.tenant)
        return ToolResult("\n".join(map(_bot_line, rows)) or "The user has no bots.")

    async def list_chats(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        rows = await platform.chats(call.tenant)
        return ToolResult("\n".join(map(_chat_line, rows)) or "The user has no group chats.")

    async def create_bot(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        made = await platform.create_bot(
            call.tenant,
            NewBot(
                str(args["name"]).strip(),
                str(args["role"]),
                str(args["instructions"]).strip(),
                str(args.get("style") or "").strip(),
                _optional(args.get("workspace")),
            ),
        )
        return ToolResult("Created.\n" + _bot_line(made))

    async def update_bot(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        target = _find(await platform.bots(call.tenant), str(args["bot"]).strip().lstrip("@"))
        saved = await platform.update_bot(
            call.tenant,
            target.id,
            _optional(args.get("name")),
            _optional(args.get("instructions")),
            _optional(args.get("style")),
        )
        return ToolResult("Updated.\n" + _bot_line(saved))

    async def create_chat(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        names = _names(args.get("bots"))
        known = await platform.bots(call.tenant) if names else []
        made = await platform.create_chat(
            call.tenant,
            str(args["title"]).strip(),
            tuple(dict.fromkeys(_find(known, n).id for n in names)),
            _optional(args.get("workspace")),
        )
        return ToolResult("Created.\n" + _chat_line(made))

    async def update_chat(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        wanted = str(args["chat"]).strip()
        chats = await platform.chats(call.tenant)
        found = [c for c in chats if str(c.id) == wanted] or [c for c in chats if c.title == wanted]
        if len(found) != 1:
            raise ToolError("Name one existing group chat. Use chats.list to see them.")
        add, remove = _names(args.get("add_bots")), _names(args.get("remove_bots"))
        title = _optional(args.get("title"))
        if title is None and not add and not remove:
            raise ToolError("Say what to change: title, add_bots or remove_bots.")
        known = await platform.bots(call.tenant)
        saved = await platform.update_chat(
            call.tenant,
            found[0].id,
            title,
            tuple(_find(known, n).id for n in add),
            tuple(_find(known, n).id for n in remove),
        )
        return ToolResult("Updated.\n" + _chat_line(saved))

    def tool(
        name: str,
        about: str,
        properties: dict[str, JsonValue],
        required: list[JsonValue],
        action: ActionClass,
        run: Callable[[ToolContext, Mapping[str, JsonValue]], Awaitable[ToolResult]],
    ) -> Tool:
        async def handler(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
            try:
                return await run(call, args)
            except PlatformError as error:
                raise ToolError(str(error)) from None

        schema: dict[str, JsonValue] = {
            "type": "object",
            "properties": properties,
            "required": required,
            "additionalProperties": False,
        }
        return Tool(name, about, schema, action, handler)

    def text(longest: int, about: str) -> dict[str, JsonValue]:
        return {"type": "string", "minLength": 1, "maxLength": longest, "description": about}

    def bot_names(about: str) -> dict[str, JsonValue]:
        return {
            "type": "array",
            "items": text(80, "Bot name"),
            "maxItems": 20,
            "description": about,
        }

    workspace = text(32, "Workspace key, such as research, learning or daily")
    return [
        tool(
            "bots.list", "List the user's bots and what each one does.", {}, [], "read", list_bots
        ),
        tool(
            "chats.list",
            "List the user's group chats and the bots in them.",
            {},
            [],
            "read",
            list_chats,
        ),
        tool(
            "bots.create",
            "Create a new bot for the user. Agree on its job with the user first; "
            "they approve the creation.",
            {
                "name": text(80, "Short name, like a job title"),
                "role": text(
                    32,
                    "Tool set: general, research, library, lab, coding, writing, schedule or ops",
                ),
                "instructions": text(
                    8000,
                    "What it is responsible for, steps, standards, when to ask, what not to do",
                ),
                "style": text(300, "How it talks to the user"),
                "workspace": workspace,
            },
            ["name", "role", "instructions"],
            "agent",
            create_bot,
        ),
        tool(
            "bots.update",
            "Change a bot's name, instructions or style. The user approves it.",
            {
                "bot": text(80, "Bot name or id"),
                "name": text(80, "New name"),
                "instructions": text(8000, "Complete new instructions; replaces the old ones"),
                "style": text(300, "How it talks to the user"),
            },
            ["bot"],
            "agent",
            update_bot,
        ),
        tool(
            "chats.create",
            "Open a group chat with some of the user's bots.",
            {
                "title": text(80, "Chat name"),
                "bots": bot_names("Names of the bots to bring in"),
                "workspace": workspace,
            },
            ["title"],
            "record.write",
            create_chat,
        ),
        tool(
            "chats.update",
            "Rename a group chat, or bring bots in and take them out.",
            {
                "chat": text(200, "Chat name or id"),
                "title": text(80, "New name"),
                "add_bots": bot_names("Bots to bring in"),
                "remove_bots": bot_names("Bots to take out"),
            },
            ["chat"],
            "record.write",
            update_chat,
        ),
    ]

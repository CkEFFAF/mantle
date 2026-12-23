"""Which models a local agent offers, and choosing one for a session.

Agents list them when a session opens: current ones as ``configOptions`` with the categories
``model`` and ``thought_level``, older ones as ``models``. No prompt is sent to read them.
"""

import asyncio
from dataclasses import dataclass
from pathlib import Path

from pydantic import JsonValue

from .acp import AgentError, _Client
from .quota import QUOTA_WAIT_S, asking

type JsonObject = dict[str, JsonValue]
MAX_MODELS = 60
_EFFORTS_S = 15.0
"""Time for asking which thinking levels each model has."""


@dataclass(frozen=True, slots=True)
class Select:
    config: str | None
    """The option's id, or None for agents that only know ``session/set_model``."""
    current: str
    items: tuple[tuple[str, str, str], ...]
    """Value, name and description."""

    def has(self, value: str) -> bool:
        return any(value == item[0] for item in self.items)

    def listed(self) -> list[JsonValue]:
        return [{"id": v, "name": name, "about": about} for v, name, about in self.items]


def _items(raw: object, key: str) -> tuple[tuple[str, str, str], ...]:
    found: dict[str, tuple[str, str, str]] = {}
    for row in raw if isinstance(raw, list) else []:
        if not isinstance(row, dict):
            continue
        if isinstance(row.get("options"), list):  # a named group of options
            found |= {item[0]: item for item in _items(row["options"], key)}
        elif isinstance(value := row.get(key), str) and 0 < len(value) <= 120:
            name, about = row.get("name"), row.get("description")
            found[value] = (
                value,
                name[:80] if isinstance(name, str) and name else value[:80],
                about[:200] if isinstance(about, str) else "",
            )
    return tuple(found.values())[:MAX_MODELS]


def select(reply: object, category: str) -> Select | None:
    if not isinstance(reply, dict):
        return None
    options = reply.get("configOptions")
    for option in options if isinstance(options, list) else []:
        if (
            isinstance(option, dict)
            and option.get("category") == category
            and isinstance(option.get("id"), str)
            and (items := _items(option.get("options"), "value"))
        ):
            return Select(option["id"], str(option.get("currentValue") or ""), items)
    old = reply.get("models")
    if category == "model" and isinstance(old, dict):
        items = _items(old.get("availableModels"), "modelId")
        if items:
            return Select(None, str(old.get("currentModelId") or ""), items)
    return None


async def _set(client: _Client, session: str, found: Select, value: str, reply: object) -> object:
    if found.config is None:
        await client.request("session/set_model", {"sessionId": session, "modelId": value})
        return reply
    after = await client.request(
        "session/set_config_option",
        {"sessionId": session, "configId": found.config, "value": value},
    )
    return after if isinstance(after, dict) and after.get("configOptions") else reply


async def choose(
    client: _Client, session: str, reply: object, model: str | None, effort: str | None
) -> None:
    """Use the owner's model. An agent that cannot must say so rather than use another one."""
    if model:
        found = select(reply, "model")
        if found is None:
            raise AgentError(
                "model_unavailable", "这个 Agent 不支持选择模型，请在 Bot 设置里改回默认模型。"
            )
        if found.current != model:
            try:
                reply = await _set(client, session, found, model, reply)
            except AgentError as error:
                if error.code != "agent_error":
                    raise
                raise AgentError(
                    "model_unavailable",
                    f"这个 Agent 没有模型 {model}，请在 Bot 设置里换一个。",
                ) from None
    if effort:
        # Levels differ between models; one this model does not have means its default.
        levels = select(reply, "thought_level")
        if levels is not None and levels.has(effort) and levels.current != effort:
            await _set(client, session, levels, effort, reply)


async def read_models(
    command: list[str], *, timeout: float = QUOTA_WAIT_S, folder: Path | None = None
) -> JsonObject:
    late = "The agent did not list its models in time"
    async with asking(command, timeout, late, folder) as agent:
        reply: object = await agent.client.request(
            "session/new", {"cwd": agent.folder, "mcpServers": []}
        )
        session = reply.get("sessionId") if isinstance(reply, dict) else None
        models, efforts = select(reply, "model"), select(reply, "thought_level")
        if models is None or not isinstance(session, str):
            return {"supported": False, "models": []}
        listed = models.listed()
        levels: dict[str, list[JsonValue]] = {}
        if efforts is not None:
            levels[models.current] = efforts.listed()
            try:
                async with asyncio.timeout(_EFFORTS_S):
                    for value, _, _ in models.items if models.config else ():
                        if value in levels:
                            continue
                        try:
                            reply = await _set(agent.client, session, models, value, reply)
                        except AgentError as error:
                            if error.code != "agent_error":
                                raise
                            continue
                        own = select(reply, "thought_level")
                        levels[value] = own.listed() if own else []
            except TimeoutError:
                pass  # The rest are shown without their levels.
        return {
            "supported": True,
            "current": models.current,
            "effort": efforts.current if efforts else "",
            "models": [
                {**row, "efforts": levels.get(str(row["id"]))}
                for row in listed
                if isinstance(row, dict)
            ],
        }

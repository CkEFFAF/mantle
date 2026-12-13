"""A data-only CEL subset for evaluating typed event metadata."""

import re
from functools import lru_cache
from uuid import UUID

import celpy
from celpy import celtypes
from celpy.adapter import json_to_cel
from celpy.celparser import CELParseError
from celpy.evaluation import CELEvalError

from mantle.core.protocol import JsonObject
from mantle.substrate.events_protocol import Event

_NODES = frozenset(
    """
expr conditionalor conditionaland relation relation_eq relation_ne relation_le relation_lt
relation_ge relation_gt relation_in addition multiplication unary unary_not member member_dot
primary literal ident list_lit exprlist paren_expr
""".split()
)
_ALIASES = {"and": "&&", "or": "||", "not": "!", "$self": "self"}
_WORDS = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|\$self\b|\b(?:and|or|not)\b""")


@lru_cache(maxsize=512)
def compile_condition(condition: str) -> celpy.Runner:
    if not 1 <= len(condition) <= 512 or any(x in condition for x in ('"""', "'''", "//")):
        raise ValueError("Invalid trigger condition")
    source = _WORDS.sub(lambda item: _ALIASES.get(item[0], item[0]), condition)
    try:
        env = celpy.Environment()
        tree = env.compile(source)
        nodes = list(tree.iter_subtrees())
        if len(nodes) > 160 or any(
            node.data not in _NODES or (node.data == "expr" and len(node.children) != 1)
            for node in nodes
        ):
            raise ValueError("Unsupported condition")
        return env.program(tree)
    except (CELParseError, RecursionError) as err:
        raise ValueError("Invalid trigger condition") from err


def event_context(event: Event) -> JsonObject:
    return {
        "event_id": str(event.id),
        "type": event.type,
        "scope": event.scope_id,
        "timestamp": event.ts.isoformat(),
        "payload": dict(event.payload),
    }


def matches(condition: str, event: Event, bot_id: UUID) -> bool:
    data: JsonObject = {
        **event.payload,
        **event_context(event),
        "bot": event.payload.get("bot_id"),
        "self": str(bot_id),
    }
    return evaluate(condition, data)


def evaluate(condition: str, data: JsonObject) -> bool:
    try:
        result = compile_condition(condition).evaluate(
            {key: json_to_cel(value) for key, value in data.items()}
        )
    except (
        CELEvalError,
        TypeError,
        ValueError,
        OverflowError,
        RecursionError,
        KeyError,
    ) as err:
        raise ValueError("Condition evaluation failed") from err
    if not isinstance(result, celtypes.BoolType):
        raise ValueError("Condition must return a boolean")
    return bool(result)

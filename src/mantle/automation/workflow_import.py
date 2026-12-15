"""Bounded conversion to a reviewable Mantle definition, without executing source."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from typing import Any, Literal
from uuid import UUID

import yaml  # type: ignore[import-untyped]
from pydantic import Field, SecretStr, ValidationError

from .graph import Model, WorkflowDefinition, WorkflowGraph
from .models import TriggerTemplate

type IssueCode = Literal[
    "syntax",
    "limit",
    "shape",
    "unsupported",
    "expression",
    "connections",
    "parameters",
    "bot",
    "empty",
    "trigger",
]
type Object = dict[str, Any]


class ImportSource(Model):
    format: Literal["n8n", "github_actions"]
    source: SecretStr = Field(min_length=1, max_length=131072, repr=False)
    bot_id: UUID | None = None


class ConfirmImport(ImportSource):
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class ImportIssue(Model):
    at: str
    code: IssueCode


class ImportPreview(Model):
    digest: str | None
    definition: WorkflowDefinition | None
    issues: list[ImportIssue]


class Invalid(ValueError):
    def __init__(self, code: IssueCode = "syntax"):
        self.code = code


def _unique(pairs: list[tuple[str, Any]]) -> Object:
    result: Object = {}
    for k, v in pairs:
        if k in result:
            raise Invalid
        result[k] = v
    return result


def _reject_float(text: str) -> None:
    raise Invalid


def _yaml(text: str) -> object:
    # The event stream retains "on" as text. No implicit conversions, constructors,
    # references or merges. Bounds apply before building each nested container.
    events: Iterator[Any] = iter(yaml.parse(text, Loader=yaml.BaseLoader))
    remaining = 4096

    def take() -> Any:
        nonlocal remaining
        remaining -= 1
        if remaining < 0:
            raise Invalid("limit")
        event = next(events)
        if getattr(event, "anchor", None) is not None or getattr(event, "tag", None) is not None:
            raise Invalid
        return event

    def read(event: Any, depth: int = 0) -> object:
        if depth > 20:
            raise Invalid("limit")
        if isinstance(event, yaml.events.ScalarEvent):
            return str(event.value)
        if isinstance(event, yaml.events.SequenceStartEvent):
            seq: list[object] = []
            while not isinstance((item := take()), yaml.events.SequenceEndEvent):
                seq.append(read(item, depth + 1))
            return seq
        if isinstance(event, yaml.events.MappingStartEvent):
            obj: Object = {}
            while not isinstance((entry := take()), yaml.events.MappingEndEvent):
                key = read(entry, depth + 1)
                if not isinstance(key, str) or not key or key == "<<" or key in obj:
                    raise Invalid
                obj[key] = read(take(), depth + 1)
            return obj
        raise Invalid

    if not isinstance(take(), yaml.events.StreamStartEvent) or not isinstance(
        take(), yaml.events.DocumentStartEvent
    ):
        raise Invalid
    data = read(take())
    if not isinstance(take(), yaml.events.DocumentEndEvent) or not isinstance(
        take(), yaml.events.StreamEndEvent
    ):
        raise Invalid
    return data


def _check_tree(value: object) -> None:
    stack = [(value, 0)]
    count = 0
    while stack:
        item, level = stack.pop()
        count += 1
        if count > 4096 or level > 20:
            raise Invalid("limit")
        if isinstance(item, dict):
            stack.extend((v, level + 1) for v in [*item.keys(), *item.values()])
        elif isinstance(item, list):
            stack.extend((v, level + 1) for v in item)
        elif isinstance(item, str) and ("\x00" in item or len(item.encode()) > 16384):
            raise Invalid("limit")


def _literal(value: object, maximum: int = 500) -> str:
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise Invalid("parameters")
    if any(x in value for x in ("{{", "}}", "$(", chr(96))) or value.startswith("="):
        raise Invalid("expression")
    if any(ord(c) < 32 and c not in "\n\t\r" for c in value):
        raise Invalid("parameters")
    return value.strip()


def _seconds(amount: object, unit: object = "seconds") -> int:
    scale = {"seconds": 1, "minutes": 60, "hours": 3600, "days": 86400}
    if (
        not isinstance(unit, str)
        or unit not in scale
        or type(amount) not in (int, str)
        or not re.fullmatch(r"[1-9][0-9]{0,7}", str(amount))
    ):
        raise Invalid("parameters")
    seconds = int(str(amount)) * scale[unit]
    if seconds > 31622400:
        raise Invalid("parameters")
    return seconds


def _action(kind: str, args: object, bot: UUID | None) -> Object:
    if not isinstance(args, dict):
        raise Invalid("parameters")
    if kind == "notify" and args.keys() == {"text"}:
        return {"kind": "notify", "text": _literal(args["text"])}
    if kind == "wait" and args.keys() == {"seconds"}:
        return {"kind": "wait", "seconds": _seconds(args["seconds"])}
    if kind in ("task", "approval") and not bot:
        raise Invalid("bot")
    if kind == "task" and args.keys() <= {"title", "description"}:
        template = TriggerTemplate(
            title=_literal(args.get("title"), 200),
            description=_literal(args["description"], 8000) if "description" in args else "",
        )
        return {"kind": "task", "bot_id": bot, "task_template": template.model_dump()}
    if kind == "approval" and args.keys() == {"summary"}:
        return {"kind": "approval", "bot_id": bot, "summary": _literal(args["summary"])}
    raise Invalid("parameters")


def _step(data: object, bot: UUID | None) -> Object:
    if not isinstance(data, dict):
        raise Invalid("shape")
    if data.keys() - {"name", "id", "uses", "with", "run"}:
        raise Invalid("unsupported")
    if "run" in data:
        if "uses" in data or "with" in data:
            raise Invalid("shape")
        command = _literal(data["run"], 550)
        if m := re.fullmatch(r"sleep +([0-9]+)s?", command):
            return {"kind": "wait", "seconds": _seconds(m[1])}
        # Map only a single static echo to an inbox notice. Never interpret shell.
        if m := re.fullmatch(
            r"""echo +(?:"([^"$\x60\\\r\n]+)"|'([^'\r\n]+)'|([\w .,:!/-]+))""", command
        ):
            literal = next(group for group in m.groups() if group)
            if not literal.startswith("-"):
                return {"kind": "notify", "text": _literal(literal)}
        raise Invalid("unsupported")
    name = data.get("uses")
    if not isinstance(name, str) or not (
        m := re.fullmatch(r"mantle/(task|notify|wait|approval)@v1", name)
    ):
        raise Invalid("unsupported")
    return _action(m[1], data.get("with"), bot)


def _actions(root: Object, bot: UUID | None, issues: list[ImportIssue]) -> list[Object]:
    def issue(at: str, code: IssueCode) -> None:
        issues.append(ImportIssue(at=at, code=code))

    if root.keys() - {"name", "on", "jobs"}:
        issue("workflow", "unsupported")
    if "on" in root and root["on"] not in (
        "workflow_dispatch",
        ["workflow_dispatch"],
        {"workflow_dispatch": ""},
        {"workflow_dispatch": {}},
    ):
        issue("on", "trigger")
    jobs = root.get("jobs")
    if not isinstance(jobs, dict) or not jobs:
        raise Invalid("shape")
    if len(jobs) > 128:
        raise Invalid("limit")
    deps: dict[str, set[str]] = {}
    parts: dict[str, list[Object]] = {}
    count = 0
    for i, (name, job) in enumerate(jobs.items(), 1):
        at = f"jobs[{i}]"
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9-]{0,99}", name) or not isinstance(job, dict):
            issue(at, "shape")
            continue
        if job.keys() - {"name", "runs-on", "needs", "steps"} or job.get(
            "runs-on", "ubuntu-latest"
        ) not in ("ubuntu-latest", "mantle"):
            issue(at, "unsupported")
        needs = job.get("needs", [])
        if isinstance(needs, str):
            needs = [needs]
        if (
            not isinstance(needs, list)
            or not all(isinstance(x, str) and x in jobs and x != name for x in needs)
            or len(set(needs)) != len(needs)
        ):
            issue(at + ".needs", "connections")
            needs = []
        deps[name] = set(needs)
        steps = job.get("steps")
        if not isinstance(steps, list) or not steps:
            issue(at + ".steps", "shape")
            continue
        parts[name] = []
        for j, step in enumerate(steps, 1):
            count += 1
            if count > 128:
                raise Invalid("limit")
            try:
                parts[name].append({"id": f"j{i}_s{j}", **_step(step, bot)})
            except Invalid as e:
                issue(f"{at}.steps[{j}]", e.code)
    if issues:
        return []
    # A parallel layer must be joined by the complete next layer. Partial joins
    # cannot be represented without silently changing scheduling.
    nodes: list[Object] = []
    done: set[str] = set()
    previous: set[str] = set()
    while len(done) < len(jobs):
        group = [key for key, d in deps.items() if key not in done and d <= done]
        if not group or len(group) > 12 or any(not previous <= deps[k] for k in group):
            issue("jobs.needs", "connections")
            return []
        if len(group) == 1:
            nodes.extend(parts[group[0]])
        else:
            nodes.extend(
                [
                    {
                        "id": f"fork{len(done)}",
                        "kind": "parallel",
                        "branches": [parts[k] for k in group],
                    },
                    {"id": f"join{len(done)}", "kind": "join"},
                ]
            )
        previous = set(group)
        done.update(group)
    return nodes


def _n8n_step(data: Object, bot: UUID | None) -> Object | None:
    kind = data.get("type")
    if not isinstance(kind, str):
        raise Invalid("shape")
    if (
        data.keys()
        - {
            "id",
            "name",
            "type",
            "typeVersion",
            "position",
            "parameters",
            "notes",
            "notesInFlow",
            "webhookId",
            "disabled",
        }
        or data.get("disabled", False) is not False
    ):
        raise Invalid("unsupported")
    args = data.get("parameters", {})
    if not isinstance(args, dict):
        raise Invalid("parameters")
    if kind == "n8n-nodes-base.stickyNote":
        return None
    if kind in ("n8n-nodes-base.manualTrigger", "n8n-nodes-base.noOp"):
        if args:
            raise Invalid("parameters")
        return None
    if kind == "n8n-nodes-base.wait":
        if (
            args.keys() - {"resume", "amount", "unit", "options"}
            or args.get("resume", "timeInterval") != "timeInterval"
            or args.get("options", {}) != {}
        ):
            raise Invalid("parameters")
        return {"kind": "wait", "seconds": _seconds(args.get("amount"), args.get("unit"))}
    if m := re.fullmatch(r"mantle\.(task|approval|notify|wait)", kind):
        return _action(m[1], args, bot)
    raise Invalid("unsupported")


def _n8n(root: Object, bot: UUID | None, issues: list[ImportIssue]) -> list[Object]:
    def issue(at: str, code: IssueCode) -> None:
        issues.append(ImportIssue(at=at, code=code))

    if root.keys() - {
        "id",
        "name",
        "nodes",
        "connections",
        "active",
        "settings",
        "versionId",
        "tags",
        "meta",
        "pinData",
        "createdAt",
        "updatedAt",
        "versionCounter",
        "description",
        "staticData",
        "isArchived",
        "triggerCount",
    }:
        issue("workflow", "unsupported")
    if (
        root.get("pinData")
        or root.get("staticData")
        or root.get("settings", {}) not in ({}, {"executionOrder": "v1"})
    ):
        issue("settings", "unsupported")
    raw = root.get("nodes")
    edges = root.get("connections")
    if not isinstance(raw, list) or not isinstance(edges, dict):
        raise Invalid("shape")
    if len(raw) > 128:
        raise Invalid("limit")
    graph: dict[str, Object | None] = {}
    starts: list[str] = []
    seen: set[str] = set()
    for i, node in enumerate(raw, 1):
        at = f"nodes[{i}]"
        if (
            not isinstance(node, dict)
            or not isinstance(node.get("name"), str)
            or not node["name"].strip()
        ):
            issue(at, "shape")
            continue
        name = node["name"]
        if name in seen:
            issue(at, "connections")
            continue
        try:
            seen.add(name)
            value = _n8n_step(node, bot)
        except Invalid as e:
            issue(at, e.code)
            continue
        if node["type"] == "n8n-nodes-base.stickyNote":
            continue
        if node["type"] == "n8n-nodes-base.manualTrigger":
            starts.append(name)
        graph[name] = {"id": f"n{i}", **value} if value else None
    if issues:
        return []
    following: dict[str, str] = {}
    for index, (key, links) in enumerate(edges.items(), 1):
        path = f"connections[{index}]"
        if key not in graph or not isinstance(links, dict) or links.keys() - {"main"}:
            issue(path, "connections")
            continue
        main = links.get("main", [])
        if main in ([], [[]]):
            continue
        if (
            not isinstance(main, list)
            or len(main) != 1
            or not isinstance(main[0], list)
            or len(main[0]) != 1
        ):
            issue(path, "connections")
            continue
        link = main[0][0]
        if (
            not isinstance(link, dict)
            or link.keys() != {"node", "type", "index"}
            or link["type"] != "main"
            or type(link["index"]) is not int
            or link["index"] != 0
            or not isinstance(link["node"], str)
            or link["node"] not in graph
        ):
            issue(path, "connections")
            continue
        following[key] = link["node"]
    if len(starts) != 1:
        issue("nodes", "trigger")
        return []
    ordered: list[Object] = []
    current: str | None = starts[0]
    visited: set[str] = set()
    while current and current not in visited:
        visited.add(current)
        step = graph[current]
        if step:
            ordered.append(step)
        current = following.get(current)
    if current or len(visited) != len(graph):
        issue("connections", "connections")
    return ordered


def convert(source: ImportSource) -> ImportPreview:
    issues: list[ImportIssue] = []
    try:
        text = source.source.get_secret_value().removeprefix("\ufeff")
        if len(text.encode()) > 131072:
            raise Invalid("limit")
        if source.format == "n8n":
            data = json.loads(text, object_pairs_hook=_unique, parse_constant=_reject_float)
        else:
            data = _yaml(text)
        _check_tree(data)
        if not isinstance(data, dict):
            raise Invalid("shape")
        convert_nodes = _n8n if source.format == "n8n" else _actions
        nodes = convert_nodes(data, source.bot_id, issues)
        if not issues:
            if not nodes:
                raise Invalid("empty")
            graph = WorkflowGraph.model_validate({"nodes": nodes})
            name = _literal(data.get("name", "Imported workflow"), 120)
            definition = WorkflowDefinition(name=name, graph=graph)
            data_bytes = json.dumps(
                definition.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
            ).encode()
            digest = hashlib.sha256(
                source.format.encode()
                + b"\0"
                + text.encode()
                + b"\0"
                + str(source.bot_id).encode()
                + b"\0"
                + data_bytes
            ).hexdigest()
            return ImportPreview(definition=definition, digest=digest, issues=[])
    except Invalid as error:
        issues.append(ImportIssue(at="workflow", code=error.code))
    except ValidationError:
        issues.append(ImportIssue(at="workflow", code="limit"))
    except (ValueError, RecursionError, StopIteration, yaml.YAMLError):
        issues.append(ImportIssue(at="workflow", code="syntax"))
    return ImportPreview(definition=None, digest=None, issues=issues)

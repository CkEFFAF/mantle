"""A structured workflow graph. Only bounded loop nodes introduce back edges."""

import json
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from mantle.core.protocol import JsonObject

from .conditions import compile_condition
from .models import TriggerTemplate

type Label = Annotated[str, StringConstraints(min_length=1, max_length=120, strip_whitespace=True)]
type NodeId = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z][a-zA-Z0-9_]{0,47}$")]
type Predicate = Annotated[str, StringConstraints(min_length=1, max_length=512)]
type Seconds = Annotated[int, Field(ge=1, le=31622400, strict=True)]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


def bounded(value: JsonObject, limit: int = 16384) -> JsonObject:
    data = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(data) > limit or b"\\u0000" in data:
        raise ValueError("Invalid or oversized workflow data")
    return value


class RecordField(Model):
    record_id: UUID
    field: Label


class Metric(RecordField):
    op: Literal["gte", "lte", "gt", "lt", "eq"]
    value: float = Field(strict=True)


class StopRules(Model):
    deadline: AwareDatetime | None = None
    max_tokens: int | None = Field(default=None, gt=0, le=10**12, strict=True)
    metric: Metric | None = None


class Node(Model):
    id: NodeId


class TaskNode(Node):
    kind: Literal["task"]
    bot_id: UUID
    task_template: TriggerTemplate


class ToolNode(Node):
    kind: Literal["tool"]
    tool: Literal["records.get"]
    args: RecordField


class WaitNode(Node):
    kind: Literal["wait"]
    seconds: Seconds | None = None
    signal: NodeId | None = None
    condition: Predicate | None = None
    metric: Metric | None = None
    timeout_seconds: Seconds | None = None

    @model_validator(mode="after")
    def valid(self) -> Self:
        if sum(x is not None for x in (self.seconds, self.signal, self.metric)) != 1:
            raise ValueError("Select one wait mode")
        if (self.seconds and self.timeout_seconds) or (self.condition and not self.signal):
            raise ValueError("Invalid wait policy")
        return self


class ApprovalNode(Node):
    kind: Literal["approval"]
    bot_id: UUID
    summary: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    timeout_seconds: Seconds = 86400


class NotifyNode(Node):
    kind: Literal["notify"]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class BranchNode(Node):
    kind: Literal["branch"]
    condition: Predicate
    if_true: list["WorkflowNode"]
    if_false: list["WorkflowNode"] = Field(default_factory=list)


class ParallelNode(Node):
    kind: Literal["parallel"]
    branches: list[list["WorkflowNode"]] = Field(min_length=2, max_length=12)


class JoinNode(Node):
    kind: Literal["join"]


class LoopNode(Node):
    kind: Literal["loop"]
    max_iterations: int = Field(ge=1, le=100, strict=True)
    until: Predicate | None = None
    metric: Metric | None = None
    body: list["WorkflowNode"] = Field(min_length=1)


type WorkflowNode = Annotated[
    TaskNode
    | ToolNode
    | WaitNode
    | ApprovalNode
    | NotifyNode
    | BranchNode
    | ParallelNode
    | JoinNode
    | LoopNode,
    Field(discriminator="kind"),
]


def _cost(nodes: list[WorkflowNode], seen: set[str], depth: int) -> int:
    if depth > 8:
        raise ValueError("Workflow nesting limit exceeded")
    total = 0
    for i, node in enumerate(nodes):
        if node.id in seen:
            raise ValueError("Repeated node id")
        seen.add(node.id)
        total += 1
        if isinstance(node, (BranchNode, WaitNode)) and node.condition:
            compile_condition(node.condition)
        if isinstance(node, BranchNode):
            total += max(
                _cost(node.if_true, seen, depth + 1), _cost(node.if_false, seen, depth + 1)
            )
        if isinstance(node, LoopNode):
            if node.until:
                compile_condition(node.until)
            total += node.max_iterations * (1 + _cost(node.body, seen, depth + 1))
        if isinstance(node, ParallelNode):
            if (
                i + 1 == len(nodes)
                or not isinstance(nodes[i + 1], JoinNode)
                or not all(node.branches)
            ):
                raise ValueError("Parallel branches require a following join")
            total += sum(_cost(part, seen, depth + 1) for part in node.branches)
        if isinstance(node, JoinNode) and (i == 0 or not isinstance(nodes[i - 1], ParallelNode)):
            raise ValueError("Join without parallel")
    return total


class WorkflowGraph(Model):
    nodes: list[WorkflowNode] = Field(min_length=1, max_length=128)
    stop: StopRules = Field(default_factory=StopRules)

    @model_validator(mode="after")
    def check_graph(self) -> Self:
        seen: set[str] = set()
        if _cost(self.nodes, seen, 0) > 512 or len(seen) > 128:
            raise ValueError("Workflow expansion limit exceeded")
        bounded(self.model_dump(mode="json", exclude_none=True), 65536)
        return self


class WorkflowDefinition(Model):
    name: Label
    graph: WorkflowGraph
    enabled: StrictBool = True


class WorkflowChanges(Model):
    version: int = Field(ge=1, strict=True)
    name: Label | None = None
    graph: WorkflowGraph | None = None
    enabled: StrictBool | None = None


class WorkflowSignal(Model):
    node_id: NodeId
    attempt: int = Field(ge=1, le=512, strict=True)
    name: NodeId
    payload: JsonObject = Field(default_factory=dict)

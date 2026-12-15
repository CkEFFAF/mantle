"""Build a deterministic wake packet without a model call or tool replay."""

from mantle.core.protocol import JsonObject
from mantle.substrate.tasks_protocol import Run, Task
from mantle.substrate.wake_protocol import WakeFacts, WakePacket


def _progress(checkpoint: JsonObject) -> str:
    fields = []
    for key in ("turn", "next_step"):
        number = checkpoint.get(key)
        if type(number) is int and 0 <= number <= 1_000_000:
            fields.append(f"{key}={number}")
    completed = checkpoint.get("completed_tools")
    if isinstance(completed, list):
        fields.append(f"completed_tools={len(completed)}")
    if checkpoint.get("in_flight_tool") or checkpoint.get("in_flight"):
        fields.append("verify unfinished work before retrying")
    return ", ".join(fields)


def _changes(facts: WakeFacts) -> tuple[str, ...]:
    rows = sorted(facts.changes)
    keep = 19 if len(rows) > 20 else 20
    result = [
        f"{label}: {n}" + (" [untrusted]" if untrusted else "")
        for label, untrusted, n in rows[:keep]
    ]
    if len(rows) > keep:
        tail = rows[keep:]
        result.append(
            f"{sum(n for _, _, n in tail)} more events; use records.query for records"
            + (" [untrusted]" if any(u for _, u, _ in tail) else "")
        )
    return tuple(result)


class WakeBuilder:
    def build(
        self, task: Task, run: Run, facts: WakeFacts, constraints: tuple[str, ...]
    ) -> WakePacket:
        prompt_cause = None
        pending = run.checkpoint.get("_wake_pending")
        if isinstance(pending, dict):
            cause = f"resumed after {pending.get('reason')}"
            if pending.get("reason") == "approval" and facts.approval_result:
                cause += f" ({facts.approval_result})"
        elif run.attempt > 1:
            cause = f"retry {run.attempt}"
        elif task.trigger_id:
            cause = f"trigger {facts.trigger or task.trigger_id}"
            kind = (facts.trigger or "").partition(" ")[0]
            prompt_cause = (
                f"{kind} trigger"
                if kind in {"schedule", "event", "manual", "absence", "webhook"}
                else "trigger"
            )
        else:
            prompt_cause = "workflow node"
            cause = f"workflow node {task.created_by.get('node_id', '')}"

        stop = "stop on completion or cancellation"
        rules = task.created_by.get("stop")
        if task.workflow_run_id and isinstance(rules, dict):
            if rules.get("metric") is True:
                stop += " or metric target"
            if isinstance(deadline := rules.get("deadline"), str):
                stop += f" or deadline {deadline}"
        if facts.remaining_tokens is not None:
            stop += " or budget exhaustion"
            constraints = (f"workflow tokens left: {facts.remaining_tokens}", *constraints)
        previous = facts.previous
        continuation = ""
        state = []
        if previous:
            state.append(f"{previous.status} run:{previous.id}")
            if progress := _progress(previous.checkpoint):
                state.append(progress)
            if (
                task.untrusted_handoff
                and (task.trigger_id or task.workflow_run_id)
                and previous.summary
            ):
                # Stay below the local reader's 2,000-token inline threshold.
                # The store excludes sources which always require isolation.
                text = previous.summary
                continuation = text if len(text) <= 800 else text[:399] + "…" + text[-400:]
        if progress := _progress(run.checkpoint):
            state.append("current " + progress)
        return WakePacket(
            task.id,
            cause,
            f"{task.title} ({stop})",
            ", ".join(state) or "first run",
            _changes(facts),
            (*constraints, f"pending approvals: {facts.approvals}"),
            (
                *[f"awaiting user task:{item}" for item in facts.waiting_tasks],
                *[f"unanswered message:{item}" for item in facts.questions],
            ),
            continuation,
            prompt_cause,
            f"follow the current task, {stop}",
        )

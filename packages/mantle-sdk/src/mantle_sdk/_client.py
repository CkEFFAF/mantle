"""Research workbench client (m32 §7): every experiment step as a plain, deterministic call.

    from mantle_sdk import research
    r = research.connect(scope="user:<id>/domain:research/project:3dssg")
    idea = r.idea_create("edge-pool", "Edge pooling")
    v2 = r.variant_derive("edge-pool", "v2", "Pool edges", parent="v1", change="pool size 4")
    r.finding_add("result", "v2 beats v1 by 1.2", evidence=[("variant", v2["id"])])

Standard library only. Errors raise ``MantleError`` (or a subclass) with the HTTP status.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any
from urllib.parse import quote, urlencode
from uuid import UUID

from . import _lookup, _records
from ._run import MantleError, Transport, _message, http_transport


class VariantNotFound(MantleError):
    pass


class TestEvalRejected(MantleError):
    pass


class QueueChanged(MantleError):
    def __init__(self, message: str, latest: Any = None) -> None:
        super().__init__(message)
        self.latest = latest


class StopRequested(Exception):  # noqa: N818 - public name from the spec
    """A stop rule matched; the run has been ended with ``stopped_by_rule``."""

    def __init__(self, rule: Mapping[str, Any]) -> None:
        super().__init__(f"Stop rule {rule.get('name') or rule.get('id')} matched")
        self.rule = dict(rule)


def _q(**params: Any) -> str:
    clean = {k: v for k, v in params.items() if v is not None}
    return ("?" + urlencode(clean)) if clean else ""


_CANDIDATE_STATES = ("pending", "accepted", "rejected")
_CANDIDATE_FIELDS = frozenset(
    {
        "id",
        "scope_id",
        "bot_id",
        "run_id",
        "tool",
        "created_at",
        "status",
        "version",
        "decided_at",
    }
)
_AUDIT_ACTORS = ("user", "bot", "sdk", "rule", "system")
_AUDIT_FIELDS = frozenset(
    {
        "id",
        "scope_id",
        "target_owner_id",
        "action",
        "target_id",
        "actor",
        "actor_id",
        "run_id",
        "before_version",
        "after_version",
        "undoable",
        "sensitive",
        "created_at",
        "undone_at",
    }
)
_SUGGESTIONS = frozenset({"notify", "requeue", "mark_outcome", "stop_run", "draft_finding"})


def _research_id(value: object) -> str:
    if isinstance(value, str):
        try:
            return str(UUID(value))
        except ValueError:
            pass
    raise MantleError("Expected a UUID for the research resource")


def _check_diagnosis(row: dict[str, Any], run_id: str | None) -> None:
    if set(row) != {"task_id", "event_id", "run_id", "status", "draft"}:
        raise MantleError("Invalid diagnosis record")
    _research_id(row["task_id"])
    _research_id(row["event_id"])
    linked = _research_id(row["run_id"]) if row["run_id"] is not None else None
    if run_id is not None and linked != run_id:
        raise MantleError("Unexpected diagnosis run")
    if row["status"] not in ("queued", "running", "waiting", "failed", "cancelled", "done"):
        raise MantleError("Invalid diagnosis status")
    draft = row["draft"]
    if draft is None:
        return
    if not isinstance(draft, dict) or set(draft) != {
        "diagnosis",
        "confidence",
        "proposed_actions",
        "verified",
    }:
        raise MantleError("Invalid diagnosis draft")
    text, score, actions = draft["diagnosis"], draft["confidence"], draft["proposed_actions"]
    if (
        row["status"] != "done"
        or draft["verified"] is not False
        or not isinstance(text, str)
        or not text.strip()
        or len(text) > 300
        or type(score) not in (int, float)
        or not 0 <= score <= 1
        or not isinstance(actions, list)
        or len(actions) > len(_SUGGESTIONS)
        or any(not isinstance(a, str) or a not in _SUGGESTIONS for a in actions)
        or len(set(actions)) != len(actions)
    ):
        raise MantleError("Invalid diagnosis draft")


def _check_action(row: Any, scope: str, actor: str | None) -> None:
    if (
        not isinstance(row, dict)
        or set(row) != _AUDIT_FIELDS
        or row["scope_id"] != scope
        or "user:" + _research_id(row["target_owner_id"]) != scope.partition("/")[0]
        or row["actor"] not in _AUDIT_ACTORS
        or (actor is not None and row["actor"] != actor)
        or not isinstance(row["action"], str)
        or not row["action"].startswith("research.")
        or not isinstance(row["undoable"], bool)
        or not isinstance(row["sensitive"], bool)
        or not isinstance(row["created_at"], str)
        or (
            row["undone_at"] is not None
            and (not isinstance(row["undone_at"], str) or row["undoable"])
        )
        or type(row["before_version"]) is not int
        or type(row["after_version"]) is not int
    ):
        raise MantleError("Invalid research action")
    for field in ("id", "target_id", "actor_id", "run_id"):
        if field in ("id", "target_id") or row[field] is not None:
            _research_id(row[field])


_REMINDER_FIELDS = frozenset(
    {
        "id",
        "scope_id",
        "bot_id",
        "run_id",
        "created_at",
        "due_at",
        "status",
        "version",
        "task_id",
        "origin",
    }
)
_REMINDER_STATES = ("pending", "scheduled", "cancelled", "dispatched", "budget_exceeded", "failed")


def _check_reminder(row: dict[str, Any], scope: str, bot_id: str) -> None:
    if (
        set(row) != _REMINDER_FIELDS
        or row["scope_id"] != scope
        or row["bot_id"] != bot_id
        or row["status"] not in _REMINDER_STATES
        or (row["task_id"] is not None) != (row["status"] == "dispatched")
        or type(row["version"]) is not int
        or row["version"] < 1
        or row["origin"] not in ("tool", "sdk")
        or (row["run_id"] is None) != (row["origin"] == "sdk")
    ):
        raise MantleError("Invalid reminder summary")
    _research_id(row["id"])
    if row["run_id"] is not None:
        _research_id(row["run_id"])
    if row["task_id"] is not None:
        _research_id(row["task_id"])
    for field in ("created_at", "due_at"):
        stamp = row[field]
        if isinstance(stamp, str):
            try:
                if datetime.fromisoformat(stamp.replace("Z", "+00:00")).tzinfo is not None:
                    continue
            except ValueError:
                pass
        raise MantleError("Invalid reminder time")


def _check_candidate(
    row: dict[str, Any],
    scope: str,
    *,
    candidate_id: str | None = None,
    status: str | None = None,
) -> None:
    if (
        set(row) - {"target"} != _CANDIDATE_FIELDS
        or not isinstance(row.get("target", ""), str)  # Newer servers say what it is about.
        or row["scope_id"] != scope
        or (candidate_id is not None and row["id"] != candidate_id)
        or row["status"] not in _CANDIDATE_STATES
        or (status is not None and row["status"] != status)
        or not isinstance(row["tool"], str)
        or not row["tool"].startswith("research.")
        or not isinstance(row["created_at"], str)
        or type(row["version"]) is not int
        or row["version"] < 1
    ):
        raise MantleError("Invalid research candidate summary")
    for field in ("id", "bot_id", "run_id"):
        _research_id(row[field])
    if row["status"] == "pending":
        if row["decided_at"] is not None:
            raise MantleError("Invalid pending candidate")
    elif not isinstance(row["decided_at"], str):
        raise MantleError("Invalid candidate decision")


class Client:
    def __init__(self, transport: Transport, scope: str | None = None) -> None:
        self._send = transport
        self.scope = scope

    # --- plumbing ---------------------------------------------------------------------------
    def call(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        ok: tuple[int, ...] = (200, 201, 204),
    ) -> Any:
        try:
            status, reply = self._send(method, path, None if body is None else dict(body))
        except OSError:
            raise MantleError("Mantle is unreachable") from None
        if status in ok:
            return reply
        error = reply.get("error") if isinstance(reply, dict) else None
        detail = error.get("details", {}) if isinstance(error, dict) else {}
        reason = detail.get("reason") if isinstance(detail, dict) else None
        message = f"{method} {path.split('?')[0]} failed ({status}): {_message(status)}"
        if reason == "queue_changed":
            raise QueueChanged(message, detail.get("queue"))
        if status == 404 and "/resolve" in path:
            raise VariantNotFound(message)
        raise MantleError(message)

    def _object(
        self, method: str, path: str, body: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        reply = self.call(method, path, body)
        if not isinstance(reply, dict):
            raise MantleError("Expected a JSON object from Mantle")
        return reply

    def _objects(self, method: str, path: str) -> list[dict[str, Any]]:
        reply = self.call(method, path)
        if not isinstance(reply, list) or not all(isinstance(item, dict) for item in reply):
            raise MantleError("Expected a list of JSON objects from Mantle")
        return reply

    def _scope(self, scope: str | None) -> str:
        found = scope or self.scope or os.environ.get("MANTLE_SCOPE")
        if not found:
            raise MantleError("Give scope= or set MANTLE_SCOPE (user:<id>/…/project:<name>)")
        return found

    # --- ideas and variants -----------------------------------------------------------------
    def ideas(
        self, *, q: str | None = None, status: str | None = None, scope: str | None = None
    ) -> list[dict[str, Any]]:
        return self._objects(
            "GET", "/v1/research/ideas" + _q(scope=self._scope(scope), q=q, status=status)
        )

    def idea(self, idea_id: str) -> dict[str, Any]:
        return self._object("GET", f"/v1/research/ideas/{quote(idea_id)}")

    def idea_create(
        self,
        slug: str,
        title: str,
        *,
        origin: str = "",
        tags: list[str] | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        return self._object(
            "POST",
            "/v1/research/ideas",
            {
                "scope": self._scope(scope),
                "slug": slug,
                "title": title,
                "origin": origin,
                "tags": tags or [],
            },
        )

    def idea_update(self, idea_id: str, version: int, **changes: Any) -> dict[str, Any]:
        return self._object(
            "PATCH", f"/v1/research/ideas/{quote(idea_id)}", {"version": version, **changes}
        )

    def resolve(self, ref: str, *, scope: str | None = None) -> dict[str, Any]:
        return self._object(
            "GET",
            "/v1/research/resolve"
            + _q(ref=ref, scope=scope or self.scope or os.environ.get("MANTLE_SCOPE")),
        )

    def variant(self, variant_id: str) -> dict[str, Any]:
        return self._object("GET", f"/v1/research/variants/{quote(variant_id)}")

    def variant_derive(
        self,
        idea: str,
        slug: str,
        title: str,
        *,
        parent: str | None = None,
        change: str = "",
        config: Mapping[str, Any] | None = None,
        code_refs: list[Mapping[str, Any]] | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """``idea`` is a slug; ``parent`` the variant the change was made on: a slug of the same idea,
        or ``idea/variant`` (config is copied unless given). Scores count what is gained over it."""
        idea_id = self.resolve(idea, scope=scope)["idea_id"]
        ref = parent if parent and "/" in parent else f"{idea}/{parent}"
        parent_id = self.resolve(ref, scope=scope)["variant_id"] if parent else None
        body: dict[str, Any] = {
            "idea_id": idea_id,
            "slug": slug,
            "title": title,
            "parent_id": parent_id,
            "change_summary": change,
        }
        if config is not None:
            body["config"] = dict(config)
        if code_refs is not None:
            body["code_refs"] = [dict(r) for r in code_refs]
        return self._object("POST", "/v1/research/variants", body)

    def variant_code_ref(
        self,
        variant_id: str,
        repo: str,
        commit: str,
        path: str,
        *,
        lines: tuple[int, int] | None = None,
        role: str | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Link a committed file (optionally a line range) to a variant; same file+commit replaces."""
        if role not in (None, "impl", "config", "data"):
            raise MantleError("Expected role impl, config or data")
        repo_id = self.repo_id(repo, scope=scope)
        current = self.variant(_research_id(variant_id))
        ref: dict[str, Any] = {"repo_id": repo_id, "commit": commit, "path": path}
        if lines:
            ref["lines"] = [int(lines[0]), int(lines[1])]
        if role:
            ref["role"] = role
        refs = [
            r
            for r in current.get("code_refs") or []
            if (r.get("repo_id") or r.get("repo"), r.get("commit"), r.get("path"))
            != (repo_id, commit, path)
        ]
        return self.variant_update(
            str(current["id"]), int(current["version"]), code_refs=[*refs, ref][-32:]
        )

    def variant_update(self, variant_id: str, version: int, **changes: Any) -> dict[str, Any]:
        return self._object(
            "PATCH", f"/v1/research/variants/{quote(variant_id)}", {"version": version, **changes}
        )

    # --- runs and events --------------------------------------------------------------------
    def run(self, run_id: str) -> dict[str, Any]:
        return self._object("GET", f"/v1/research/runs/{quote(run_id)}")

    def mark_run(self, run_id: str, outcome: str | None, note: str = "") -> dict[str, Any]:
        """``outcome``: ``poor``, ``invalid`` or None to clear."""
        return self._object(
            "POST", f"/v1/research/runs/{quote(run_id)}/outcome", {"outcome": outcome, "note": note}
        )

    def summary(
        self, run_id: str, *, metric: str | None = None, direction: str = "max"
    ) -> dict[str, Any]:
        return self._object(
            "GET",
            f"/v1/research/runs/{quote(run_id)}/summary" + _q(metric=metric, direction=direction),
        )

    def research_notifications(
        self, *, scope: str | None = None, days: int = 1
    ) -> list[dict[str, Any]]:
        """Return rule-approved notices for this project, without changing read receipts."""
        if type(days) is not int or not 1 <= days <= 30:
            raise MantleError("Expected 1 to 30 days")
        project = self._scope(scope)
        rows = self._objects(
            "GET", "/v1/research/auto/notifications" + _q(scope=project, days=days)
        )
        seen: set[str] = set()
        for row in rows:
            if (
                set(row) != {"scope_id", "firing_id", "rule_id", "run_id", "at", "text"}
                or row["scope_id"] != project
                or row["text"] not in ("科研规则触发了通知", "可以登记为基线候选")
            ):
                raise MantleError("Invalid research notification")
            _research_id(row["rule_id"])
            if row["run_id"] is not None:
                _research_id(row["run_id"])
            key = _research_id(row["firing_id"])
            try:
                stamp = datetime.fromisoformat(row["at"].replace("Z", "+00:00"))
            except (ValueError, TypeError, AttributeError):
                raise MantleError("Invalid research notification date") from None
            if key in seen or stamp.tzinfo is None:
                raise MantleError("Invalid research notification")
            seen.add(key)
        return rows

    def diagnoses(
        self, run_id: str | None = None, *, scope: str | None = None
    ) -> list[dict[str, Any]]:
        """Read rule-triggered, unverified suggestions. Never start work or execute actions."""
        target = _research_id(run_id) if run_id is not None else None
        rows = self._objects(
            "GET", "/v1/research/auto/diagnoses" + _q(scope=self._scope(scope), run_id=target)
        )
        for row in rows:
            _check_diagnosis(row, target)
        return rows

    def events(
        self,
        *,
        run_id: str | None = None,
        kind: str | None = None,
        limit: int = 200,
        scope: str | None = None,
    ) -> list[dict[str, Any]]:
        return self._objects(
            "GET",
            "/v1/research/events"
            + _q(
                run_id=run_id, scope=None if run_id else self._scope(scope), kind=kind, limit=limit
            ),
        )

    def reference(self, variant_id: str, metric: str, step: int) -> float | None:
        reply = self._object(
            "GET",
            f"/v1/research/variants/{quote(variant_id)}/reference" + _q(metric=metric, step=step),
        )
        if "value" not in reply:
            raise MantleError("Missing reference value from Mantle")
        value = reply["value"]
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise MantleError("Invalid reference value from Mantle")
        return float(value)

    def error_class_add(
        self, err_class: str, pattern: str, field: str = "message", *, scope: str | None = None
    ) -> dict[str, Any]:
        return self._object(
            "POST",
            "/v1/research/error-classes",
            {
                "scope": self._scope(scope),
                "err_class": err_class,
                "pattern": pattern,
                "field": field,
            },
        )

    # --- findings, claims, baselines --------------------------------------------------------
    def findings(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        return self._objects("GET", "/v1/research/findings" + _q(scope=self._scope(scope)))

    def finding_add(
        self,
        kind: str,
        title: str,
        body: str = "",
        *,
        evidence: list[tuple[str, str]] | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        return self._object(
            "POST",
            "/v1/research/findings",
            {
                "scope": self._scope(scope),
                "kind": kind,
                "title": title,
                "body": body,
                "evidence": [{"kind": k, "id": i} for k, i in evidence or []],
            },
        )

    def finding_update(self, finding_id: str, version: int, **changes: Any) -> dict[str, Any]:
        return self._object(
            "PATCH", f"/v1/research/findings/{quote(finding_id)}", {"version": version, **changes}
        )

    def claims(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        return self._objects("GET", "/v1/research/claims" + _q(scope=self._scope(scope)))

    def claim_add(
        self,
        paper_id: str,
        statement: str,
        *,
        anchor: str = "",
        paper_kind: str = "record",
        scope: str | None = None,
    ) -> dict[str, Any]:
        return self._object(
            "POST",
            "/v1/research/claims",
            {
                "scope": self._scope(scope),
                "paper_kind": paper_kind,
                "paper_id": paper_id,
                "anchor": anchor,
                "statement": statement,
            },
        )

    def claim_check(
        self, claim_id: str, version: int, status: str, note: str = ""
    ) -> dict[str, Any]:
        return self._object(
            "PATCH",
            f"/v1/research/claims/{quote(claim_id)}",
            {"version": version, "status": status, "note": note},
        )

    def baselines(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        return self._objects("GET", "/v1/research/baselines" + _q(scope=self._scope(scope)))

    def baseline_reported(
        self,
        method: str,
        metrics: Mapping[str, float],
        citation: str,
        *,
        split: str = "",
        eval_set: str = "test",
        scope: str | None = None,
    ) -> dict[str, Any]:
        return self._object(
            "POST",
            "/v1/research/baselines",
            {
                "scope": self._scope(scope),
                "method": method,
                "source": "reported",
                "metrics": dict(metrics),
                "citation": citation,
                "split": split,
                "eval_set": eval_set,
            },
        )

    def baseline_reproduced(
        self,
        method: str,
        *,
        run_id: str | None = None,
        rule: str = "final",
        step: int | None = None,
        metrics: list[str] | None = None,
        test_eval_id: str | None = None,
        split: str = "",
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Numbers come from the run (val) or a completed test evaluation (test), never from you."""
        return self._object(
            "POST",
            "/v1/research/baselines",
            {
                "scope": self._scope(scope),
                "method": method,
                "source": "reproduced",
                "split": split,
                "eval_set": "test" if test_eval_id else "val",
                "checkpoint_rule": rule,
                "step": step,
                "metrics": dict.fromkeys(metrics or [], 0.0),
                "run_id": run_id,
                "test_eval_id": test_eval_id,
            },
        )

    # --- boards, frozen tables and figures --------------------------------------------------
    def boards(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        return self._objects("GET", "/v1/research/boards" + _q(scope=self._scope(scope)))

    def board(self, board_id: str) -> dict[str, Any]:
        return self._object("GET", f"/v1/research/boards/{_research_id(board_id)}")

    def board_create(
        self,
        name: str,
        definition: Mapping[str, Any],
        *,
        baseline_id: str | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        return self._object(
            "POST",
            "/v1/research/boards",
            {
                "scope": self._scope(scope),
                "name": name,
                "definition": dict(definition),
                "baseline_id": _research_id(baseline_id) if baseline_id is not None else None,
            },
        )

    def board_update(
        self,
        board_id: str,
        version: int,
        name: str,
        definition: Mapping[str, Any],
        *,
        baseline_id: str | None = None,
    ) -> dict[str, Any]:
        """Replace a board at the version you read. Omitting baseline_id clears the baseline."""
        if type(version) is not int or version < 1:
            raise MantleError("Expected a positive board version")
        return self._object(
            "PUT",
            f"/v1/research/boards/{_research_id(board_id)}",
            {
                "version": version,
                "name": name,
                "definition": dict(definition),
                "baseline_id": _research_id(baseline_id) if baseline_id is not None else None,
            },
        )

    def board_refresh(self, board_id: str) -> dict[str, Any]:
        return self._object("POST", f"/v1/research/boards/{_research_id(board_id)}/refresh", {})

    def snapshots(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        return self._objects("GET", "/v1/research/snapshots" + _q(scope=self._scope(scope)))

    def snapshot_create(
        self, spec: Mapping[str, Any], *, kind: str = "table", scope: str | None = None
    ) -> dict[str, Any]:
        """Resolve sources on the server and freeze a table or figure."""
        if kind not in ("table", "figure"):
            raise MantleError("Expected a table or figure")
        return self._object(
            "POST",
            "/v1/research/snapshots",
            {
                "scope": self._scope(scope),
                "kind": kind,
                "spec": dict(spec),
            },
        )

    def snapshot(self, snapshot_id: str) -> dict[str, Any]:
        return self._object("GET", f"/v1/research/snapshots/{_research_id(snapshot_id)}")

    def snapshot_status(self, snapshot_id: str) -> dict[str, Any]:
        return self._object("GET", f"/v1/research/snapshots/{_research_id(snapshot_id)}/status")

    def snapshot_version(self, snapshot_id: str) -> dict[str, Any]:
        """Freeze another version without overwriting an earlier snapshot."""
        return self._object(
            "POST", f"/v1/research/snapshots/{_research_id(snapshot_id)}/versions", {}
        )

    def export_table(
        self,
        spec: Mapping[str, Any],
        *,
        format: str = "markdown",
        options: Mapping[str, Any] | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        if format not in ("latex", "markdown", "csv"):
            raise MantleError("Expected latex, markdown or csv")
        result = self._object(
            "POST",
            "/v1/research/exports/table",
            {
                "scope": self._scope(scope),
                "spec": dict(spec),
                "format": format,
                "options": dict(options or {}),
            },
        )
        warnings = result.get("warnings")
        if (
            not isinstance(result.get("text"), str)
            or not isinstance(warnings, list)
            or not all(isinstance(w, str) for w in warnings)
        ):
            raise MantleError("Invalid comparison table response")
        return {"text": result["text"], "warnings": warnings}

    def _read_archive(
        self, operation: str, scope: str | None, **arguments: Any
    ) -> list[dict[str, Any]]:
        project = self._scope(None) if scope is None else scope
        _lookup.validate(project, operation, arguments)
        reply = self._object(
            "POST", "/v1/research/lookup", {"scope": project, "operation": operation, **arguments}
        )
        return _lookup.entries(reply, project, operation, arguments.get("id"))

    def research_ideas(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        """Read at most 30 compact idea summaries, excluding configuration and raw files."""
        return self._read_archive("research.ideas", scope)

    def research_idea(self, idea_id: str, *, scope: str | None = None) -> list[dict[str, Any]]:
        """Return the idea followed by its visible variants, at most 30 rows in all."""
        return self._read_archive("research.idea", scope, id=idea_id)

    def research_variant(self, variant_id: str, *, scope: str | None = None) -> dict[str, Any]:
        return self._read_archive("research.variant", scope, id=variant_id)[0]

    def research_search(self, q: str, *, scope: str | None = None) -> list[dict[str, Any]]:
        """Search visible summaries without putting search terms in URLs."""
        return self._read_archive("research.search", scope, q=q)

    def research_backlinks(
        self, entry_id: str, *, kind: str | None = None, scope: str | None = None
    ) -> list[dict[str, Any]]:
        """Read inbound links within the selected project. Supply kind to disambiguate IDs."""
        if kind is None:
            return self._read_archive("research.backlinks", scope, id=entry_id)
        return self._read_archive("research.backlinks", scope, id=entry_id, kind=kind)

    def onboarding(
        self, *, bot_id: str | None = None, scope: str | None = None
    ) -> list[dict[str, Any]]:
        """The project's manual and onboarding docs for this bot, in priority order, and mark
        them read (m32 §4.14). Items with ``changed`` are new or revised since the last read."""
        bot = bot_id or os.environ.get("MANTLE_BOT_ID")
        if not bot:
            raise MantleError("Set MANTLE_BOT_ID (or pass bot_id=)")
        project = self._scope(scope)
        rows = self._objects(
            "GET", "/v1/research/onboarding" + _q(scope=project, bot_id=_research_id(bot))
        )
        if len(rows) > 20:
            raise MantleError("Invalid onboarding list")
        for row in rows:
            if (
                not isinstance(row.get("code"), str)
                or not isinstance(row.get("title"), str)
                or not isinstance(row.get("summary"), str)
                or not (row.get("text") is None or isinstance(row.get("text"), str))
                or type(row.get("revision")) is not int
                or type(row.get("changed")) is not bool
            ):
                raise MantleError("Invalid onboarding document")
        return rows

    def set_reminder(
        self,
        note: str,
        *,
        after: int | None = None,
        at: str | None = None,
        runs: Sequence[str] = (),
        bot_id: str | None = None,
        conversation_id: str | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Set a reminder for this bot (m32 §0.4). At the due time Mantle posts a wake-up into the
        chat and gives the bot a task there, so it continues. ``after`` is seconds, ``at`` an ISO
        time with offset (exactly one). The chat and bot default to ``MANTLE_CONVERSATION_ID`` /
        ``MANTLE_BOT_ID``, which Mantle sets for local agents in a research chat."""
        if (after is None) == (at is None):
            raise MantleError("Give exactly one of after= or at=")
        if not isinstance(note, str) or not note.strip() or len(note) > 600:
            raise MantleError("The note must be 1–600 characters")
        bot = bot_id or os.environ.get("MANTLE_BOT_ID")
        chat = conversation_id or os.environ.get("MANTLE_CONVERSATION_ID")
        if not bot or not chat:
            raise MantleError("Set MANTLE_BOT_ID and MANTLE_CONVERSATION_ID (or pass them)")
        project, key = self._scope(scope), _research_id(bot)
        body: dict[str, Any] = {
            "scope": project,
            "bot_id": key,
            "conversation_id": _research_id(chat),
            "note": note,
            "context_refs": [_research_id(run) for run in runs],
        }
        if after is not None:
            if type(after) is not int or not 1 <= after <= 2592000:
                raise MantleError("after= must be 1 s to 30 days")
            body["after"] = after
        else:
            body["at"] = at
        row = self._object("POST", "/v1/research/reminders", body)
        _check_reminder(row, project, key)
        return row

    def reminders(self, bot_id: str, *, scope: str | None = None) -> list[dict[str, Any]]:
        """List up to 100 self-reminder summaries. Only the owner can cancel, in Studio."""
        project, key = self._scope(scope), _research_id(bot_id)
        query = _q(scope=project, bot_id=key)
        rows = self._objects("GET", "/v1/research/reminders" + query)
        if len(rows) > 100:
            raise MantleError("Invalid reminder list")
        for row in rows:
            _check_reminder(row, project, key)
        return rows

    def candidates(
        self, *, status: str | None = None, scope: str | None = None
    ) -> list[dict[str, Any]]:
        """Read up to 100 project candidate summaries. Review proposals in the browser."""
        if status is not None and status not in _CANDIDATE_STATES:
            raise MantleError("Invalid candidate status")
        project = self._scope(scope)
        rows = self._objects("GET", "/v1/research/candidates" + _q(scope=project, status=status))
        if len(rows) > 100:
            raise MantleError("Invalid research candidate list")
        for row in rows:
            _check_candidate(row, project, status=status)
        return rows

    def candidate(self, candidate_id: str, *, scope: str | None = None) -> dict[str, Any]:
        """Return a summary. Acceptance designates a draft and never executes its tool."""
        key = _research_id(candidate_id)
        project = self._scope(scope)
        row = self._object("GET", f"/v1/research/candidates/{key}" + _q(scope=project))
        _check_candidate(row, project, candidate_id=key)
        return row

    def actions(
        self,
        *,
        actor: str | None = None,
        cursor: str | None = None,
        limit: int = 40,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Read a project audit page. Undoable actions require confirmation in the browser."""
        project = self._scope(scope)
        if actor is not None and actor not in _AUDIT_ACTORS:
            raise MantleError("Invalid research actor")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise MantleError("Expected a page size from 1 to 100")
        if cursor is not None and (not isinstance(cursor, str) or not 1 <= len(cursor) <= 96):
            raise MantleError("Invalid research cursor")
        result = self._object(
            "GET",
            "/v1/research/actions" + _q(scope=project, actor=actor, cursor=cursor, limit=limit),
        )
        items, after = result.get("items"), result.get("next_cursor")
        if (
            set(result) != {"items", "next_cursor"}
            or not isinstance(items, list)
            or len(items) > limit
            or (after is not None and (not isinstance(after, str) or not 1 <= len(after) <= 96))
        ):
            raise MantleError("Invalid research audit page")
        for row in items:
            _check_action(row, project, actor)
        return result

    # --- experiment records and config inheritance -------------------------------------------
    def record(self, idea_id: str, *, variant_id: str | None = None) -> dict[str, Any]:
        """Retrieve one idea's record, optionally focused on a specific variant."""
        idea = _research_id(idea_id)
        selected = _research_id(variant_id) if variant_id is not None else None
        row = self._object("GET", f"/v1/research/ideas/{idea}/record" + _q(variant_id=selected))
        if (
            not isinstance(row.get("idea"), dict)
            or row["idea"].get("id") != idea
            or (selected is not None and row.get("variant") != selected)
            or not isinstance(row.get("lineage"), list)
        ):
            raise MantleError("Invalid experiment record response")
        return row

    def variant_config(self, variant_id: str) -> dict[str, Any]:
        """Read the effective configuration and the origin of each key."""
        row = self._object("GET", f"/v1/research/variants/{_research_id(variant_id)}/config")
        if set(row) != {"config", "set_in"} or not all(isinstance(v, dict) for v in row.values()):
            raise MantleError("Invalid variant config response")
        return row

    def record_derive(
        self,
        idea_id: str,
        parent_id: str,
        slug: str,
        title: str,
        *,
        change: str = "",
        overrides: Mapping[str, Any] | None = None,
        config: Mapping[str, Any] | None = None,
        notes: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Inherit a parent's config. Supply overrides or a full config, never both."""
        if config is not None and overrides is not None:
            raise MantleError("Specify either config or overrides")
        body: dict[str, Any] = {
            "idea_id": _research_id(idea_id),
            "parent_id": _research_id(parent_id),
            "slug": _records.text(slug, 48, required=True),
            "title": _records.text(title, 120, required=True),
            "change_summary": _records.text(change, 2000),
        }
        if overrides is not None:
            body["overrides"] = _records.object_body(overrides)
        if config is not None:
            body["config"] = _records.object_body(config)
        if notes is not None:
            body.update(_records.notes_body(notes, derive=True))
        result = self._object("POST", "/v1/research/variants/derive", body)
        _research_id(result.get("id"))
        if result.get("slug") != slug or not isinstance(result.get("overrides"), dict):
            raise MantleError("Invalid record derivation response")
        return result

    def variant_inherit(self, variant_id: str) -> dict[str, Any]:
        """Convert a full-copy variant to config inheritance."""
        key = _research_id(variant_id)
        row = self._object("POST", f"/v1/research/variants/{key}/inherit", {})
        if row.get("id") != key or not isinstance(row.get("overrides"), dict):
            raise MantleError("Invalid record inheritance response")
        return row

    def _record_template_path(self, scope: str | None) -> str:
        project = self._scope(scope)
        _lookup.validate_scope(project)
        return "/v1/research/record-template" + _q(scope=project)

    def record_template(
        self, *, scope: str | None = None, idea_id: str | None = None, variant_id: str | None = None
    ) -> dict[str, Any]:
        """Read a project template or the local overrides and notes of one subject."""
        if idea_id is None and variant_id is None:
            row = self._object("GET", self._record_template_path(scope))
            return _records.check_update(row, "spec", allow_empty=True)
        if idea_id is not None and variant_id is not None:
            raise MantleError("Expected only one record template target")
        project = self._scope(scope)
        _lookup.validate_scope(project)
        kind = "ideas" if idea_id is not None else "variants"
        target = _research_id(idea_id if idea_id is not None else variant_id)
        path = f"/v1/research/{kind}/{target}/record-template" + _q(scope=project)
        result = self._object("GET", path)
        if (
            set(result) != {"scope_id", "subject_id", "version", "notes", "spec"}
            or result["scope_id"] != project
            or result["subject_id"] != target
            or not isinstance(result["notes"], dict)
            or (result["version"] is None and (result["spec"] or result["notes"]))
        ):
            raise MantleError("Invalid record template response")
        _records.check_update(
            {"spec": result["spec"], "version": result["version"]}, "spec", allow_empty=True
        )
        return result

    def record_set_template(
        self,
        spec: Mapping[str, Any],
        *,
        version: int | None = None,
        create_only: bool = False,
        scope: str | None = None,
        idea_id: str | None = None,
        variant_id: str | None = None,
    ) -> dict[str, Any]:
        """Update one template. Without a subject UUID the target is the project."""
        if sum(v is not None for v in (scope, idea_id, variant_id)) > 1:
            raise MantleError("Expected only one record template target")
        if idea_id is not None:
            path = f"/v1/research/ideas/{_research_id(idea_id)}/record-template"
        elif variant_id is not None:
            path = f"/v1/research/variants/{_research_id(variant_id)}/record-template"
        else:
            path = self._record_template_path(scope)
        body = _records.versioned({"spec": _records.spec_body(spec)}, version, create_only)
        return _records.check_update(self._object("PUT", path, body), "spec")

    def record_notes(
        self,
        variant_id: str,
        notes: Mapping[str, Any],
        *,
        version: int | None = None,
        create_only: bool = False,
    ) -> dict[str, Any]:
        """Update the specified rationale, hypothesis, sources, expectations or analysis only."""
        path = f"/v1/research/variants/{_research_id(variant_id)}/notes"
        body = _records.versioned(_records.notes_body(notes), version, create_only)
        return _records.check_update(self._object("PUT", path, body), "notes")

    def record_attach(self, subject: str, subject_id: str, asset_id: str) -> dict[str, Any]:
        if subject not in ("idea", "variant"):
            raise MantleError("Expected an idea or variant")
        path = f"/v1/research/{subject}s/{_research_id(subject_id)}/attachments"
        row = self._object("POST", path, {"asset_id": _research_id(asset_id)})
        return {"id": _research_id(row.get("id"))}

    def record_board(self, idea_id: str, *, name: str | None = None) -> dict[str, Any]:
        path = f"/v1/research/ideas/{_research_id(idea_id)}/record/board"
        body = {"name": _records.text(name, 120, required=True)} if name is not None else {}
        reply = self._object("POST", path, body)
        if not isinstance(reply.get("name"), str):
            raise MantleError("Invalid record board response")
        return {"id": _research_id(reply.get("id")), "name": reply["name"]}

    def record_freeze(
        self, idea_id: str, kind: str, *, variant_id: str | None = None
    ) -> dict[str, Any]:
        if kind not in ("table", "figure"):
            raise MantleError("Expected a table or figure")
        path = f"/v1/research/ideas/{_research_id(idea_id)}/record/freeze"
        body = {"kind": kind}
        if variant_id is not None:
            body["variant_id"] = _research_id(variant_id)
        row = self._object("POST", path, body)
        code = row.get("code")
        prefix = "T-" if kind == "table" else "G-"
        if (
            not isinstance(code, str)
            or not code.startswith(prefix)
            or not code[2:].isdecimal()
            or row.get("cite") != f"[[{code}]]"
        ):
            raise MantleError("Invalid record snapshot response")
        return {"id": _research_id(row.get("id")), "code": code, "cite": row["cite"]}

    @staticmethod
    def record_discussion_draft(
        idea_id: str,
        question: str,
        *,
        bot_id: str,
        conversation_id: str,
        variant_id: str | None = None,
    ) -> dict[str, Any]:
        """Prepare an unsent draft locally. Only the owner can confirm in the browser."""
        draft: dict[str, Any] = {
            "sent": False,
            "requires_owner_confirmation": True,
            "idea_id": _research_id(idea_id),
            "bot_id": _research_id(bot_id),
            "conversation_id": _research_id(conversation_id),
            "question": _records.text(question, 2000, required=True),
        }
        if variant_id is not None:
            draft["variant_id"] = _research_id(variant_id)
        return draft

    # --- codebase cards (m32 §4.17) ---------------------------------------------------------
    def repos(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        return self._objects("GET", "/v1/research/repos" + _q(scope=self._scope(scope)))

    def repo_add(
        self, name: str, device_id: str, path: str, *, scope: str | None = None
    ) -> dict[str, Any]:
        """Runs that pin a commit of ``name`` may go to this device; ``path`` is its clone there."""
        body = {"scope": self._scope(scope), "name": name, "device_id": device_id, "path": path}
        return self._object("POST", "/v1/research/repos", body)

    def repo_id(self, ref: str, *, scope: str | None = None) -> str:
        """A repository UUID from its UUID or its name in the project."""
        try:
            return str(UUID(ref))
        except ValueError:
            pass
        hits = [r for r in self.repos(scope=scope) if r.get("name") == ref]
        if len(hits) != 1:
            raise MantleError("No single repository with that name in the project")
        return str(hits[0]["id"])

    def code_card(self, repo_id: str) -> dict[str, Any]:
        return self._object("GET", f"/v1/research/repos/{_research_id(repo_id)}/card")

    def code_excerpt(self, repo_id: str, excerpt_id: str) -> dict[str, Any]:
        return self._object(
            "GET",
            f"/v1/research/repos/{_research_id(repo_id)}/card/excerpts/{quote(excerpt_id, safe='/:')}",
        )

    def code_card_push(
        self, repo_id: str, card: Mapping[str, Any], excerpts: Mapping[str, Any], commit: str = ""
    ) -> dict[str, Any]:
        return self._object(
            "PUT",
            f"/v1/research/repos/{_research_id(repo_id)}/card",
            {"commit": commit[:64], "card": dict(card), "excerpts": dict(excerpts)},
        )

    def code_card_summary(self, repo_id: str, summary: str, version: int) -> dict[str, Any]:
        return self._object(
            "PUT",
            f"/v1/research/repos/{_research_id(repo_id)}/card/summary",
            {"summary": summary, "version": version},
        )

    # --- weekly reports and manuscript checks -----------------------------------------------
    def reports(
        self, period: str | None = None, *, scope: str | None = None
    ) -> list[dict[str, Any]]:
        if period not in (None, "this", "last"):
            raise MantleError("Expected this or last week")
        return self._objects(
            "GET", "/v1/research/reports" + _q(scope=self._scope(scope), period=period)
        )

    def report_generate(self, period: str = "last", *, scope: str | None = None) -> dict[str, Any]:
        """Generate the deterministic template for the project's local calendar week."""
        if period not in ("this", "last"):
            raise MantleError("Expected this or last week")
        return self._object(
            "POST", "/v1/research/reports/generate", {"scope": self._scope(scope), "period": period}
        )

    def draft_check(
        self, text: str, *, doc_id: str | None = None, scope: str | None = None
    ) -> dict[str, Any]:
        """Check a draft. Only attach references when passed an explicit document UUID."""
        if not isinstance(text, str) or len(text) > 262144:
            raise MantleError("Expected a draft of at most 262144 characters")
        body = {"scope": self._scope(scope), "text": text}
        if doc_id is not None:
            body["doc_id"] = _research_id(doc_id)
        result = self._object("POST", "/v1/research/drafts/check", body)
        for key in ("materials", "warnings"):
            rows = result.get(key)
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise MantleError("Invalid draft check response")
        return {"materials": result["materials"], "warnings": result["warnings"]}

    # --- library documents (the device needs full access) -------------------------------------
    def documents(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        """Every document of the project that people and bots write together."""
        rows: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            page = self._object(
                "GET", "/v1/documents" + _q(scope_id=self._scope(scope), cursor=cursor)
            )
            rows += page["items"]
            cursor = page.get("next_cursor")
            if cursor is None:
                return rows

    def document(self, document_id: str) -> dict[str, Any]:
        """One document with its text and ``seq``, the revision a write has to name."""
        return self._object("GET", f"/v1/documents/{quote(document_id)}/text")

    def document_create(
        self, name: str, text: str = "", *, scope: str | None = None
    ) -> dict[str, Any]:
        body = {"scope_id": self._scope(scope), "name": name, "format": "markdown", "text": text}
        return self._object("POST", "/v1/documents", body)

    def document_write(self, document_id: str, seq: int, text: str) -> dict[str, Any]:
        """Replace the text. Refused when someone changed the document after ``seq``."""
        return self._object(
            "PUT", f"/v1/documents/{quote(document_id)}/text", {"seq": seq, "text": text}
        )

    # --- links ------------------------------------------------------------------------------
    def link(
        self,
        src_kind: str,
        src_id: str,
        dst_kind: str,
        rel: str,
        *,
        dst_id: str | None = None,
        dst_key: str | None = None,
    ) -> dict[str, Any]:
        return self._object(
            "POST",
            "/v1/research/links",
            {
                "src_kind": src_kind,
                "src_id": src_id,
                "dst_kind": dst_kind,
                "rel": rel,
                "dst_id": dst_id,
                "dst_key": dst_key,
            },
        )

    def backlinks(self, *, id: str | None = None, key: str | None = None) -> dict[str, Any]:  # noqa: A002
        return self._object("GET", "/v1/research/links/backlinks" + _q(id=id, key=key))

    # --- queue ------------------------------------------------------------------------------
    def queue(self, *, scope: str | None = None) -> dict[str, Any]:
        return self._object("GET", "/v1/research/queue" + _q(scope=self._scope(scope)))

    def queue_eta(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        """Return only identifiers, state and estimated seconds. Missing data stays None."""
        queue = self.queue(scope=scope)
        return [
            {
                "id": item["id"],
                "state": item["state"],
                "remaining_seconds": item.get("remaining_seconds"),
                "wait_seconds": item.get("wait_seconds"),
            }
            for group in ("running", "queued")
            for item in queue.get(group, [])
        ]

    def queue_submit(
        self,
        variant: str,
        cmd: str,
        workdir: str,
        *,
        gpus: int | None = None,
        min_mem_gb: float = 0,
        estimated_seconds: int | None = None,
        device_id: str | None = None,
        mode: str | None = None,
        gpu_mem_gb: float | None = None,
        max_per_card: int | None = None,
        cpus: float | None = None,
        ram_gb: float | None = None,
        reason: str | None = None,
        env: Mapping[str, str] | None = None,
        scope: str | None = None,
        reply_to: tuple[str, str] | None = None,
        code: tuple[str, str] | None = None,
        workdirs: Mapping[str, str] | None = None,
        only: bool = False,
        report: bool = True,
    ) -> dict[str, Any]:
        """``variant`` is ``idea/variant``.

        ``mode`` says how the run uses a device: ``auto`` (default) takes ``gpus`` empty
        cards when there are any, else part of a card, if ``gpu_mem_gb`` fits there and at most
        ``max_per_card`` runs (2 unless given) are on it; without ``gpu_mem_gb`` it waits for an
        empty card. ``exclusive`` never shares; ``cpu`` takes no card. ``cpus`` (threads) and ``ram_gb`` hold
        for every mode: the run waits until the device has that much left.

        ``device_id`` is where ``workdir`` is, and ``workdirs`` gives the folder on other devices
        where the code is ready too: the run starts on whichever has room. ``only=True`` ties it to
        ``device_id``.

        ``reply_to`` is ``(conversation_id, bot_id)``: when the run ends its result is posted to
        that chat and the bot continues. A local agent in a research chat has them in
        ``MANTLE_CONVERSATION_ID`` / ``MANTLE_BOT_ID``; they are used unless given here.
        ``report=False`` leaves them out: whoever submits waits for the result.

        ``code`` is ``(repository name, 40-hex commit)``: the item then runs that commit on a
        device where the repository is registered, with ``workdir`` relative to its root.
        """
        if reply_to is None and report:
            chat, bot = os.environ.get("MANTLE_CONVERSATION_ID"), os.environ.get("MANTLE_BOT_ID")
            reply_to = (chat, bot) if chat and bot else None
        needs = {
            "gpus": gpus,
            "mode": mode,
            "gpu_mem_gb": gpu_mem_gb,
            "max_per_card": max_per_card,
            "cpus": cpus,
            "ram_gb": ram_gb,
            "reason": reason,
        }
        variant_id = self.resolve(variant, scope=scope)["variant_id"]
        if not variant_id:
            raise VariantNotFound(f"{variant!r} names an idea, not a variant")
        return self._object(
            "POST",
            "/v1/research/queue/items",
            {
                "scope": self._scope(scope),
                "variant_id": variant_id,
                "command": cmd,
                "workdir": workdir,
                "min_mem_gb": min_mem_gb,
                **{key: value for key, value in needs.items() if value is not None},
                **({"workdirs": dict(workdirs)} if workdirs else {}),
                **({"only": True} if only else {}),
                **(
                    {"estimated_seconds": estimated_seconds}
                    if estimated_seconds is not None
                    else {}
                ),
                "device_id": device_id,
                "env": dict(env or {}),
                **(
                    {
                        "reply_to": {
                            "conversation_id": _research_id(reply_to[0]),
                            "bot_id": _research_id(reply_to[1]),
                        }
                    }
                    if reply_to
                    else {}
                ),
                **({"code": {"repo": code[0], "commit": code[1]}} if code else {}),
            },
        )

    def queue_room(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        """What each device that takes work has left: GPU memory per card, CPU threads, memory."""
        return self._objects("GET", "/v1/research/queue/room" + _q(scope=self._scope(scope)))

    def queue_edit(self, item_id: str, **needs: Any) -> dict[str, Any]:
        """Change what a waiting item needs; it keeps its place.

        ``mode``, ``gpus``, ``min_mem_gb``, ``gpu_mem_gb``, ``max_per_card``, ``cpus``, ``ram_gb``,
        ``estimated_seconds``, ``device_id`` and ``reason`` as in ``queue_submit``. ``None`` takes a value away.
        """
        return self._object("PATCH", f"/v1/research/queue/items/{quote(item_id)}", needs)

    def queue_ready(self, item_id: str, device_id: str, workdir: str | None) -> dict[str, Any]:
        """Its code is ready on this device too, in this folder; ``None`` takes the device away."""
        return self.queue_edit(item_id, workdirs={device_id: workdir})

    def queue_cancel(self, item_id: str) -> None:
        self.call("DELETE", f"/v1/research/queue/items/{quote(item_id)}")

    def queue_order(
        self, item_ids: list[str], *, revision: int | None = None, scope: str | None = None
    ) -> dict[str, Any]:
        scope = self._scope(scope)
        if revision is None:
            revision = self.queue(scope=scope)["revision"]
        return self._object(
            "PUT",
            "/v1/research/queue/order",
            {"scope": scope, "revision": revision, "item_ids": item_ids},
        )

    def queue_settings(
        self,
        *,
        backfill: bool | None = None,
        allowed_devices: list[str] | None = None,
        revision: int | None = None,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Change only supplied settings. An empty device list clears the restriction."""
        if backfill is None and allowed_devices is None:
            return self.queue(scope=scope)
        body: dict[str, Any] = {"scope": self._scope(scope)}
        if backfill is not None:
            body["backfill"] = backfill
        if allowed_devices is not None:
            body["allowed_devices"] = allowed_devices
        if revision is not None:
            body["revision"] = revision
        return self._object("PATCH", "/v1/research/queue", body)

    def queue_spare(self, device_id: str, count: int) -> None:
        """Leave this many cards of a machine to other people, in every project's queue."""
        self.call("PATCH", f"/v1/research/queue/devices/{quote(device_id)}", {"spare_gpus": count})

    def queue_signals(self, device_id: str, *, scope: str | None = None) -> list[dict[str, Any]]:
        """List approved stop requests on this device in the current project (no side effects)."""
        scope = self._scope(scope)
        replies = self._objects(
            "GET", f"/v1/research/queue/devices/{quote(device_id, safe='')}/signals"
        )
        return [s for s in replies if s.get("scope_id") == scope and s.get("state") == "approved"]

    def queue_worker(
        self,
        device_id: str,
        *,
        once: bool = False,
        show_users: bool = False,
        repos: Mapping[str, str] | None = None,
    ) -> int:
        """Run the device worker, including stop polling while a single claimed job runs.

        ``repos`` maps repository names to local paths for items that pin a commit, when the
        repository is not registered with this device's path.
        """
        from ._worker import Worker

        return Worker(
            self, device_id, once=once, show_users=show_users, repos=dict(repos or {})
        ).loop()

    def gpus(self, *, scope: str | None = None) -> list[dict[str, Any]]:
        return self._objects("GET", "/v1/research/gpus" + _q(scope=scope or self.scope))

    # --- test-set evaluations ---------------------------------------------------------------
    def test_eval_request(
        self,
        variant: str,
        run_id: str,
        checkpoint: str,
        *,
        step: int | None = None,
        rule: str = "best_val",
        supersede_reason: str = "",
        scope: str | None = None,
    ) -> dict[str, Any]:
        variant_id = self.resolve(variant, scope=scope)["variant_id"]
        point: dict[str, Any] = {"path": checkpoint, "rule": rule}
        if step is not None:
            point["step"] = step
        try:
            return self._object(
                "POST",
                f"/v1/research/variants/{variant_id}/test-evals",
                {"run_id": run_id, "checkpoint": point, "supersede_reason": supersede_reason},
            )
        except MantleError as error:
            if "(409)" in str(error):
                raise TestEvalRejected(str(error)) from None
            raise

    def test_eval(self, eval_id: str) -> dict[str, Any]:
        return self._object("GET", f"/v1/research/test-evals/{quote(eval_id)}")

    def test_eval_record(
        self, eval_id: str, metrics: Mapping[str, float], split_hash: str = ""
    ) -> dict[str, Any]:
        return self._object(
            "POST",
            f"/v1/research/test-evals/{quote(eval_id)}/result",
            {"metrics": dict(metrics), "split_hash": split_hash},
        )


def connect(
    scope: str | None = None,
    *,
    url: str | None = None,
    token: str | None = None,
    transport: Transport | None = None,
) -> Client:
    if transport is None:
        url = url or os.environ.get("MANTLE_URL")
        token = token or os.environ.get("MANTLE_TOKEN")
        if not url or not token:
            raise MantleError("Set MANTLE_URL and MANTLE_TOKEN, or pass url= and token=")
        transport = http_transport(url, token)
    return Client(transport, scope or os.environ.get("MANTLE_SCOPE"))

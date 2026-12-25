"""Check a schema-validated research suggestion in the candidate insertion transaction.

The gateway checks the tool schema, Definition and Spec. Here only SELECT ... FOR SHARE
is permitted: no archive changes, queue writes, approvals or experiment actions.
"""

import math
from dataclasses import dataclass, field
from uuid import UUID

import asyncpg

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext

from .database import Connection
from .research_boards_protocol import InvalidBoard, check_metric_request
from .research_candidates_protocol import WRITE_TOOLS, CandidateNotFound, InvalidCandidate
from .research_protocol import IDEA_SLUG, VARIANT_SLUG, InvalidResearch, check_scope

_PROJECT = """
    SELECT 1 FROM public.scopes
    WHERE owner_kind='user' AND owner_id=$1 AND id=$2 AND kind='project' AND status='active'
    FOR SHARE
"""
_IDEA = (
    "SELECT 1 FROM public.research_ideas WHERE owner_id=$1 AND scope_id=$2 AND slug=$3 FOR SHARE"
)
_DERIVE = """
    SELECT v.idea_id FROM public.research_variants v
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE v.owner_id=$1 AND i.scope_id=$2 AND v.id=$3 AND v.idea_id=$4
    FOR SHARE OF i,v
"""
_CHILD = (
    "SELECT 1 FROM public.research_variants WHERE owner_id=$1 AND idea_id=$2 AND slug=$3 FOR SHARE"
)
_IDEA_AT = "SELECT version FROM public.research_ideas WHERE owner_id=$1 AND scope_id=$2 AND id=$3 FOR SHARE"
_VARIANT_AT = """
    SELECT v.version FROM public.research_variants v
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE v.owner_id=$1 AND i.scope_id=$2 AND v.id=$3 FOR SHARE OF v,i
"""
_FINDING = "SELECT version FROM public.research_findings WHERE owner_id=$1 AND scope_id=$2 AND id=$3 FOR SHARE"
_CLAIM = "SELECT version FROM public.research_claims WHERE owner_id=$1 AND scope_id=$2 AND id=$3 FOR SHARE"
_DOC = """SELECT EXISTS (SELECT FROM public.research_docs d JOIN public.library_items i
    ON i.owner_id=d.owner_id AND i.id=d.entry_id
    WHERE d.owner_id=$1 AND d.scope_id=$2 AND d.code=$3 AND i.deleted_at IS NULL)"""
_BOARD = "SELECT version,baseline_id FROM public.research_boards WHERE owner_id=$1 AND scope_id=$2 AND id=$3 FOR SHARE"
_QUEUE = "SELECT revision FROM public.research_queues WHERE owner_id=$1 AND scope_id=$2 FOR SHARE"
_ITEMS = """
    SELECT id,variant_id FROM public.research_queue_items
    WHERE owner_id=$1 AND scope_id=$2 AND state='queued' ORDER BY id LIMIT 501 FOR SHARE
"""
# A run's project comes from the variant and idea. A matching experiments.project
# slug alone cannot identify a research scope, including in nested projects.
_RUNS = """
    SELECT r.experiment_id,r.variant_id,r.end_reason,e.status FROM public.research_runs r
    JOIN public.research_variants v ON v.owner_id=r.owner_id AND v.id=r.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    JOIN public.experiments e ON e.owner_id=r.owner_id AND e.id=r.experiment_id
    WHERE r.owner_id=$1 AND i.scope_id=$2 AND r.experiment_id=ANY($3::uuid[])
    ORDER BY r.experiment_id FOR SHARE OF e,r,v,i
"""
_VARIANTS = """
    SELECT v.id,i.slug || '/' || v.slug AS name FROM public.research_variants v
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE v.owner_id=$1 AND i.scope_id=$2
        AND (v.id=ANY($3::uuid[]) OR i.slug || '/' || v.slug=ANY($4::text[]))
    ORDER BY v.id FOR SHARE OF v,i
"""
_BASELINES = """
    SELECT id,code FROM public.research_baselines WHERE owner_id=$1 AND scope_id=$2
        AND (id=ANY($3::uuid[]) OR code=ANY($4::text[])) ORDER BY id FOR SHARE
"""
_EVALUATION = """
    SELECT t.variant_id,t.run_id,t.state,t.decided_at,t.executed_at,t.superseded_by,t.metrics
    FROM public.research_test_evals t
    JOIN public.research_variants v ON v.owner_id=t.owner_id AND v.id=t.variant_id
    JOIN public.research_ideas i ON i.owner_id=v.owner_id AND i.id=v.idea_id
    WHERE t.owner_id=$1 AND i.scope_id=$2 AND t.id=$3 FOR SHARE OF t,v,i
"""
_LIVE_EVAL = """
    SELECT 1 FROM public.research_test_evals
    WHERE owner_id=$1 AND variant_id=$2 AND superseded_by IS NULL AND state<>'rejected'
    FOR SHARE
"""
_LATEST_VALUES = """
    SELECT m.key,m.value FROM unnest($3::text[]) k(key)
    CROSS JOIN LATERAL (
        SELECT key,value FROM public.experiment_metrics
        WHERE owner_id=$1 AND experiment_id=$2 AND key=k.key
        ORDER BY step DESC LIMIT 1 FOR SHARE
    ) m
"""


def _text(value: object) -> str:
    """Never pass arbitrary values or invalid Unicode through to a driver error."""
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise InvalidCandidate("text")
    try:
        value.encode()
    except UnicodeError:
        raise InvalidCandidate("text") from None
    return value


def _id(raw: object) -> UUID:
    if not isinstance(raw, str):
        raise InvalidCandidate("id")
    try:
        value = UUID(raw)
    except ValueError:
        raise InvalidCandidate("id") from None
    if str(value) != raw:
        raise InvalidCandidate("id")
    return value


def _version(row: asyncpg.Record | None, args: JsonObject, key: str = "version") -> None:
    if row is None:
        raise CandidateNotFound
    if type(args.get(key)) is not int or row[key] != args.get(key):
        raise InvalidCandidate(key)


@dataclass(slots=True)
class _References:
    # Group by kind so a large board costs a bounded number of queries.
    runs: set[UUID] = field(default_factory=set)
    variants: set[UUID] = field(default_factory=set)
    baselines: set[UUID] = field(default_factory=set)
    names: set[str] = field(default_factory=set)
    codes: set[str] = field(default_factory=set)

    def rows(self, rows: object, *, snapshot: bool = False) -> None:
        if not isinstance(rows, list) or not rows:
            raise InvalidCandidate("rows")
        for row in rows:
            if not isinstance(row, dict):
                raise InvalidCandidate("row")
            ref = _id(row.get("id"))
            if row.get("kind") == "run":
                self.runs.add(ref)
            elif row.get("kind") == "variant":
                self.variants.add(ref)
            elif snapshot and row.get("kind") == "baseline":
                self.baselines.add(ref)
            else:
                raise InvalidCandidate("kind")

    def ref(self, ref: object) -> None:
        if (
            not isinstance(ref, dict)
            or sum(ref.get(key) is not None for key in ("variant", "run", "baseline")) != 1
        ):
            raise InvalidCandidate("reference")
        if ref.get("variant") is not None:
            self.names.add(_text(ref["variant"]).strip())
        elif ref.get("baseline") is not None:
            self.codes.add(_text(ref["baseline"]))
        else:
            self.runs.add(_id(ref["run"]))

    async def verify(self, conn: Connection, owner: UUID, scope: str) -> None:
        if self.runs:
            runs = await conn.fetch(_RUNS, owner, scope, list(self.runs))
            if len(runs) != len(self.runs):
                raise CandidateNotFound
        if self.variants or self.names:
            variants = await conn.fetch(
                _VARIANTS, owner, scope, list(self.variants), list(self.names)
            )
            if not self.variants.issubset(row["id"] for row in variants) or not self.names.issubset(
                row["name"] for row in variants
            ):
                raise CandidateNotFound
        if self.baselines or self.codes:
            baselines = await conn.fetch(
                _BASELINES, owner, scope, list(self.baselines), list(self.codes)
            )
            if not self.baselines.issubset(
                row["id"] for row in baselines
            ) or not self.codes.issubset(row["code"] for row in baselines):
                raise CandidateNotFound


def _metrics(keys: list[str]) -> None:
    if not keys or len(set(keys)) != len(keys):
        raise InvalidCandidate("metrics")
    try:
        check_metric_request(keys, None)
    except InvalidBoard:
        raise InvalidCandidate("metrics") from None


def _snapshot(refs: _References, args: JsonObject) -> None:
    spec = args.get("spec")
    if not isinstance(spec, dict) or args.get("kind") not in ("table", "figure"):
        raise InvalidCandidate("spec")
    rows = spec.get("rows")
    metrics = spec.get("metrics")
    if not isinstance(metrics, list) or not isinstance(rows, list):
        raise InvalidCandidate("spec")
    keys = [_text(m.get("key")) for m in metrics if isinstance(m, dict)]
    if len(keys) != len(metrics) or (args.get("kind") == "figure" and len(rows) * len(keys) > 8):
        raise InvalidCandidate("metrics")
    _metrics(keys)
    refs.rows(rows, snapshot=True)


def _board(refs: _References, args: JsonObject) -> None:
    definition = args.get("definition")
    widgets = definition.get("widgets") if isinstance(definition, dict) else None
    if not isinstance(widgets, list) or not widgets:
        raise InvalidCandidate("widgets")
    for widget in widgets:
        if not isinstance(widget, dict):
            raise InvalidCandidate("widget")
        kind = widget.get("type")
        if kind == "query":
            continue  # Checked by drawing it (0023 §4).
        if kind == "tile":
            refs.ref(widget.get("run"))
        else:
            rows = widget.get("rows" if kind == "table" else "runs")
            if not isinstance(rows, list) or not rows:
                raise InvalidCandidate("reference")
            for ref in rows:
                refs.ref(ref)
        if kind in ("tile", "line"):
            _metrics([_text(widget.get("metric"))])
        elif kind in ("table", "bars"):
            prefix = _text(widget.get("metric_prefix")) if kind == "bars" else ""
            keys = widget.get("metrics" if kind == "table" else "keys")
            if not isinstance(keys, list):
                raise InvalidCandidate("metrics")
            _metrics([prefix + _text(key) for key in keys])
        else:
            raise InvalidCandidate("widget")


async def _run(conn: Connection, owner: UUID, scope: str, run_id: UUID) -> asyncpg.Record:
    run = await conn.fetchrow(_RUNS, owner, scope, [run_id])
    if run is None:
        raise CandidateNotFound
    return run


async def _baseline(conn: Connection, owner: UUID, scope: str, args: JsonObject) -> None:
    metrics = args.get("metrics")
    if not isinstance(metrics, dict) or not metrics:
        raise InvalidCandidate("metrics")
    if args.get("source") not in ("reported", "reproduced") or args.get("eval_set") not in (
        "val",
        "test",
    ):
        raise InvalidCandidate("source")
    for key, value in metrics.items():
        _text(key)
        if type(value) not in (float, int) or (
            isinstance(value, float) and not math.isfinite(value)
        ):
            raise InvalidCandidate("metrics")
    if args.get("source") == "reported":
        if "run_id" in args or "test_eval_id" in args:
            raise InvalidCandidate("citation")
        _text(args.get("citation"))
        return
    if args.get("eval_set") == "test":
        test = await conn.fetchrow(_EVALUATION, owner, scope, _id(args.get("test_eval_id")))
        if test is None or ("run_id" in args and _id(args.get("run_id")) != test["run_id"]):
            raise CandidateNotFound
        run = await _run(conn, owner, scope, test["run_id"])
        if run["variant_id"] != test["variant_id"]:
            raise CandidateNotFound
        if (
            test["state"] != "done"
            or test["superseded_by"] is not None
            or test["decided_at"] is None
            or test["executed_at"] is None
        ):
            raise InvalidCandidate("test_eval_id")
        actual = test["metrics"]
    else:
        if "test_eval_id" in args:
            raise InvalidCandidate("test_eval_id")
        run_id = _id(args.get("run_id"))
        await _run(conn, owner, scope, run_id)
        actual = {
            r["key"]: r["value"]
            for r in await conn.fetch(_LATEST_VALUES, owner, run_id, list(metrics))
        }
    if not isinstance(actual, dict) or any(
        actual.get(key) != value for key, value in metrics.items()
    ):
        raise InvalidCandidate("metrics")


async def validate_proposal(
    conn: Connection, ctx: TenantContext, scope: str, tool: str, args: JsonObject
) -> None:
    """Validate all live target references before persisting a pending candidate."""
    if (
        not isinstance(tool, str)
        or tool not in WRITE_TOOLS
        or not isinstance(args, dict)
        or not conn.is_in_transaction()
    ):
        raise InvalidCandidate("proposal")
    if not isinstance(scope, str):
        raise CandidateNotFound
    try:
        check_scope(ctx, scope)
    except InvalidResearch:
        raise CandidateNotFound from None
    owner = ctx.user_id
    if not await conn.fetchval(_PROJECT, owner, scope):
        raise CandidateNotFound

    refs = _References()
    if tool in ("research.idea.create", "research.variant.derive"):
        pattern = IDEA_SLUG if tool == "research.idea.create" else VARIANT_SLUG
        if pattern.fullmatch(_text(args.get("slug"))) is None:
            raise InvalidCandidate("slug")
    if tool == "research.idea.create":
        if await conn.fetchval(_IDEA, owner, scope, args.get("slug")):
            raise InvalidCandidate("slug")
    elif tool == "research.variant.derive":
        idea = _id(args.get("idea_id"))
        if "parent_id" in args:
            if not await conn.fetchval(_DERIVE, owner, scope, _id(args["parent_id"]), idea):
                raise CandidateNotFound
        elif not await conn.fetchval(_IDEA_AT, owner, scope, idea):
            raise CandidateNotFound
        if await conn.fetchval(_CHILD, owner, idea, args.get("slug")):
            raise InvalidCandidate("slug")
    elif tool == "research.idea.update":
        _version(await conn.fetchrow(_IDEA_AT, owner, scope, _id(args.get("idea_id"))), args)
    elif tool == "research.variant.update":
        _version(await conn.fetchrow(_VARIANT_AT, owner, scope, _id(args.get("variant_id"))), args)
    elif tool in ("research.finding.add", "research.finding.update"):
        if tool == "research.finding.update":
            _version(await conn.fetchrow(_FINDING, owner, scope, _id(args.get("finding_id"))), args)
        if "evidence" in args or not ({"title", "body", "kind"} & args.keys()):
            refs.rows(args.get("evidence"))
    elif tool == "research.claim.update":
        _version(await conn.fetchrow(_CLAIM, owner, scope, _id(args.get("claim_id"))), args)
    elif tool == "research.queue.submit":
        refs.variants.add(_id(args.get("variant_id")))
    elif tool == "research.queue.reorder":
        _version(await conn.fetchrow(_QUEUE, owner, scope), args, "revision")
        items = await conn.fetch(_ITEMS, owner, scope)
        ids = args.get("item_ids")
        if (
            not isinstance(ids, list)
            or not items
            or len(items) != len(ids)
            or {item["id"] for item in items} != {_id(i) for i in ids}
        ):
            raise CandidateNotFound
        refs.variants.update(row["variant_id"] for row in items)
    elif tool == "research.run.stop":
        run = await _run(conn, owner, scope, _id(args.get("run_id")))
        if run["status"] != "running" or run["end_reason"] is not None:
            raise InvalidCandidate("run_id")
    elif tool == "research.baseline.register":
        await _baseline(conn, owner, scope, args)
    elif tool == "research.test_eval.request":
        variant = _id(args.get("variant_id"))
        run = await _run(conn, owner, scope, _id(args.get("run_id")))
        if run["variant_id"] != variant:
            raise CandidateNotFound
        if await conn.fetchval(_LIVE_EVAL, owner, variant):
            raise InvalidCandidate("test_eval")
    elif tool == "research.board.design":
        if "board_id" in args:
            board = await conn.fetchrow(_BOARD, owner, scope, _id(args["board_id"]))
            if board is None:
                raise CandidateNotFound
            _version(board, args)
            if board["baseline_id"] is not None:
                refs.baselines.add(board["baseline_id"])
        else:
            _text(args.get("name"))
        _board(refs, args)
    elif tool == "research.snapshot.create":
        _snapshot(refs, args)
    elif tool == "research.doc.draft":
        if args.get("kind") not in ("domain", "manual"):
            raise InvalidCandidate("kind")
        for key in ("name", "summary", "text"):
            _text(args.get(key))
        if "updates" in args and not await conn.fetchval(_DOC, owner, scope, str(args["updates"])):
            raise CandidateNotFound
    else:
        raise InvalidCandidate("tool")
    await refs.verify(conn, owner, scope)

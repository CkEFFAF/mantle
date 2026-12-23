"""Apply an accepted bot proposal with the same deterministic services people use (m32 §4.21).

Accepting a candidate runs its action once, as the owner, with the owner's checks (scope,
versions, evidence). If the action cannot run (a version moved on, a missing command for a
queue item, a kind that needs its own approval screen), the candidate stays pending and the
reason is returned, so nothing is silently half-done.
"""

from dataclasses import replace
from typing import Any
from uuid import UUID

from fastapi import Request

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.files.documents import Documents
from mantle.substrate.library_protocol import Duplicate, LibraryError, QuotaExceeded
from mantle.substrate.research_candidates_protocol import Candidate

MANUAL = {
    "research.test_eval.request": "测试集评测需要在「测试集评测」面板里选检查点并确认",
}


class NotApplied(Exception):
    """The message is shown to the owner; the candidate stays pending."""


def _id(value: Any) -> UUID:
    try:
        return UUID(str(value))
    except ValueError:
        raise NotApplied("提案里的编号无效") from None


def _filename(title: str) -> str:
    """A title as a file name: no path separators, and room left for the suffix."""
    name = " ".join(title.replace("/", "／").replace("\\", "＼").split())
    return name.encode()[:240].decode("utf-8", "ignore").strip()


async def apply_candidate(request: Request, ctx: TenantContext, row: Candidate) -> dict[str, Any]:
    """Run the proposal; return what was created or changed (ids only)."""
    from .library import library_for
    from .research import archive as build_archive
    from .research_auto import engine as build_engine
    from .research_boards import boards as build_boards
    from .research_findings import findings as build_findings
    from .research_queue import queues as build_queues
    from .research_rules import rules as build_rules

    p: Any = row.proposal
    scope = row.scope_id
    by: JsonObject = {"kind": "bot", "id": str(row.bot_id), "via": "candidate"}
    if row.tool in MANUAL:
        raise NotApplied(MANUAL[row.tool])
    try:
        if row.tool == "research.idea.create":
            archive = await build_archive(request)
            idea = await archive.create_idea(
                ctx, scope, p["slug"], p["title"], origin=p.get("origin", ""), created_by=by
            )
            return {"idea_id": str(idea.id)}
        if row.tool == "research.variant.derive":
            archive = await build_archive(request)
            idea = await archive.store.get_idea(ctx, _id(p["idea_id"]))
            if idea.scope_id != scope:
                raise NotApplied("想法不在这个项目里")
            variant = await archive.derive(
                ctx,
                idea.id,
                p["slug"],
                p["title"],
                parent_id=_id(p["parent_id"]),
                change_summary=p["change_summary"],
                created_by=by,
            )
            return {"variant_id": str(variant.id)}
        if row.tool == "research.finding.add":
            findings = await build_findings(request)
            evidence = [(str(e["kind"]), _id(e["id"])) for e in p["evidence"]]
            finding = await findings.add_finding(
                ctx, scope, p["kind"], p["title"], p["body"], evidence=evidence, created_by=by
            )
            return {"finding_id": str(finding.id)}
        if row.tool == "research.finding.update":
            findings = await build_findings(request)
            current = await findings.store.get_finding(ctx, _id(p["finding_id"]))
            if current.scope_id != scope:
                raise NotApplied("发现不在这个项目里")
            saved = await findings.store.save_finding(
                ctx,
                replace(current, status=p["status"]),
                findings.now(),
                expected=int(p["version"]),
            )
            return {"finding_id": str(saved.id), "version": saved.version}
        if row.tool == "research.claim.update":
            findings = await build_findings(request)
            claim = await findings.store.get_claim(ctx, _id(p["claim_id"]))
            if claim.scope_id != scope:
                raise NotApplied("论断不在这个项目里")
            saved_claim = await findings.store.save_claim(
                ctx,
                replace(claim, status=p["status"], note=p.get("note", claim.note)),
                findings.now(),
                expected=int(p["version"]),
            )
            return {"claim_id": str(saved_claim.id), "version": saved_claim.version}
        if row.tool == "research.baseline.register":
            findings = await build_findings(request)
            baseline = await findings.register_baseline(
                ctx,
                scope,
                p["method"],
                p["source"],
                eval_set=p.get("eval_set", "val"),
                metrics=p.get("metrics"),
                citation=p.get("citation", ""),
                run_id=_id(p["run_id"]) if p.get("run_id") else None,
                test_eval_id=_id(p["test_eval_id"]) if p.get("test_eval_id") else None,
                registered_by=by,
            )
            return {"baseline_id": str(baseline.id)}
        if row.tool == "research.queue.submit":
            queues = await build_queues(request)
            variant_id = _id(p["variant_id"])
            history = [
                i
                for i in await queues.store.items(
                    ctx,
                    scope,
                    states=(
                        "queued",
                        "dispatching",
                        "running",
                        "finished",
                        "failed",
                        "failed_to_start",
                        "cancelled",
                    ),
                )
                if i.variant_id == variant_id
            ]
            if not history:
                raise NotApplied("这个变体还没有提交过命令，请先手动或让设备 Agent 提交一次")
            last = history[-1]
            for item in history:
                if item.submitted_at and (
                    not last.submitted_at or item.submitted_at > last.submitted_at
                ):
                    last = item
            resources = {k: v for k, v in last.resources.items() if k != "assigned"}
            item, _ = await queues.submit(
                ctx,
                scope,
                variant_id,
                last.command,
                last.workdir,
                resources=resources,
                env=dict(last.env),
                submitted_by={**by, "reason": str(p.get("reason", ""))[:500]},
            )
            return {"queue_item_id": str(item.id)}
        if row.tool == "research.queue.reorder":
            queues = await build_queues(request)
            await queues.store.reorder(
                ctx, scope, int(p["revision"]), [_id(i) for i in p["item_ids"]]
            )
            return {"reordered": len(p["item_ids"])}
        if row.tool == "research.run.stop":
            engine = await build_engine(request)
            stop = await engine.request_user_stop(
                ctx, scope, _id(p["run_id"]), None, str(p.get("reason", ""))[:1000]
            )
            return {"stop_id": str(stop.id)}
        if row.tool == "research.board.design":
            service = await build_boards(request)
            board = await service.store.get_board(ctx, _id(p["board_id"]))
            if board.scope_id != scope:
                raise NotApplied("看板不在这个项目里")
            saved_board = await service.save(
                ctx, replace(board, definition=p["definition"]), int(p["version"])
            )
            return {"board_id": str(saved_board.id), "version": saved_board.version}
        if row.tool == "research.snapshot.create":
            service = await build_boards(request)
            snap = await service.freeze(ctx, scope, p["kind"], p["spec"])
            return {"snapshot_id": str(snap.id), "code": snap.code}
        if row.tool == "research.doc.draft":
            docs = Documents(await library_for(request, ctx))
            text = str(p["text"]).replace("\r\n", "\n").replace("\x00", "")
            try:
                async with request.app.state.library_slots:
                    plan = await docs.create(scope, _filename(str(p["name"])), "markdown", text)
                entry, _ = await docs.publish(plan)
            except LibraryError as error:
                why = {
                    QuotaExceeded: "资料空间不够",
                    Duplicate: "资料里已有同名文档，请让 Bot 换个名字",
                }
                raise NotApplied(why.get(type(error), "文档名称或正文不符合要求")) from None
            rules = await build_rules(request)
            doc = await rules.register_doc(
                ctx, scope, entry.id, p["kind"], summary=str(p["summary"])[:1000]
            )
            return {"doc_id": str(doc.id), "code": doc.code}
    except NotApplied:
        raise
    except KeyError:
        raise NotApplied("提案缺少必要字段") from None
    except LookupError:
        raise NotApplied("提案引用的对象已不存在或不在这个项目里") from None
    except ValueError as error:
        name = type(error).__name__
        if "Conflict" in name or "Changed" in name:
            raise NotApplied("对象已被修改，版本不一致，请让 Bot 基于最新状态重新提议") from None
        raise NotApplied("提案内容不符合要求") from None
    raise NotApplied("不支持的提案类型")

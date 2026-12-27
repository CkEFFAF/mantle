"""Apply an accepted bot proposal with the same deterministic services people use (m32 §4.21).

Accepting a candidate runs its action once, as the owner, with the owner's checks (scope,
versions, evidence). If the action cannot run (a version moved on, a missing command for a
queue item, a kind that needs its own approval screen), the candidate stays pending and the
reason is returned, so nothing is silently half-done.
"""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from fastapi import Request

from mantle.core.protocol import JsonObject
from mantle.core.tenancy import TenantContext
from mantle.files.documents import Documents, document_text
from mantle.substrate.library_protocol import Conflict, Duplicate, LibraryError, QuotaExceeded
from mantle.substrate.research_boards_protocol import Board
from mantle.substrate.research_candidates_protocol import Candidate

type SaveDraft = Literal["new", "update", "copy"]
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


@dataclass(frozen=True, slots=True)
class SavedDoc:
    """The library document a draft is a new version of."""

    id: UUID
    code: str
    name: str
    text: str
    seq: int
    """The revision of the text the owner compares the draft with."""
    changed_at: datetime | None = None


async def _doc_names(request: Request, ctx: TenantContext, scope: str) -> dict[UUID, str]:
    from .library import library_for

    docs = Documents(await library_for(request, ctx))
    names: dict[UUID, str] = {}
    after: UUID | None = None
    while True:
        page = await docs.list(scope, after, 100)
        names.update({item.id: item.name for item, _ in page})
        if len(page) < 100:
            return names
        after = page[-1][0].id


async def draft_target(request: Request, ctx: TenantContext, row: Candidate) -> SavedDoc | None:
    """The document the bot said it revised, or else the one that has the same name."""
    from .library import library_for
    from .research_rules import rules as build_rules

    saved = await (await build_rules(request)).store.docs(ctx, row.scope_id)
    code = row.proposal.get("updates")
    if code:
        found = next((doc for doc in saved if doc.code == code), None)
    else:
        names = await _doc_names(request, ctx, row.scope_id)
        wanted = f"{_filename(str(row.proposal.get('name', '')))}.md".casefold()
        found = next((d for d in saved if names.get(d.entry_id, "").casefold() == wanted), None)
    if found is None:
        return None
    try:
        item, document = await Documents(await library_for(request, ctx)).get(found.entry_id)
    except LibraryError:
        return None
    if document.format != "markdown":
        return None
    name = item.name.removesuffix(".md")
    return SavedDoc(
        found.id, found.code, name, document_text(document), document.seq, document.updated_at
    )


async def _save_draft(
    request: Request, ctx: TenantContext, row: Candidate, how: SaveDraft, seq: int | None
) -> dict[str, Any]:
    from .library import library_for
    from .research_rules import rules as build_rules

    p: Any = row.proposal
    docs = Documents(await library_for(request, ctx))
    rules = await build_rules(request)
    text = str(p["text"]).replace("\r\n", "\n").replace("\x00", "")
    name, summary = _filename(str(p["name"])), str(p["summary"])[:1000]
    same = await draft_target(request, ctx, row)
    try:
        if how == "update":
            if same is None:
                raise NotApplied("要更新的文档已经不在了，可以另存一份")
            if seq != same.seq:
                raise NotApplied(f"{same.code} 刚刚又改过，请重新打开草稿看一遍改动")
            doc = await rules.store.get_doc(ctx, same.id)
            async with request.app.state.library_slots:
                # What is typed but not yet a version becomes one, so the history has it.
                await docs.publish(await docs.prepare(doc.entry_id))
                await docs.write(doc.entry_id, same.seq, text, await docs.stage(text.encode()))
            doc = await rules.store.get_doc(ctx, same.id)
            doc = await rules.update_doc(ctx, doc.id, doc.version, summary=summary)
            return {"doc_id": str(doc.id), "code": doc.code, "updated": True}
        for n in range(1, 100 if how == "copy" else 2):
            title = name if n == 1 else f"{name} ({n})"
            async with request.app.state.library_slots:
                plan = await docs.create(row.scope_id, title, "markdown", text)
            try:
                entry, _ = await docs.publish(plan)
                break
            except Duplicate:
                if how != "copy":
                    raise
        else:
            raise Duplicate
    except LibraryError as error:
        why = {
            QuotaExceeded: "资料空间不够",
            Duplicate: f"研究库里已有同名的 {same.code}，请选择更新它或另存一份"
            if same
            else "资料里已有同名文件，请选择另存一份",
            Conflict: "文档刚刚又改过，请重新打开草稿看一遍改动",
        }
        raise NotApplied(why.get(type(error), "文档名称或正文不符合要求")) from None
    doc = await rules.register_doc(ctx, row.scope_id, entry.id, p["kind"], summary=summary)
    return {"doc_id": str(doc.id), "code": doc.code}


async def apply_candidate(
    request: Request,
    ctx: TenantContext,
    row: Candidate,
    how: SaveDraft = "new",
    seq: int | None = None,
    *,
    auto: bool = False,
) -> dict[str, Any]:
    """Run the proposal; return what was created or changed (ids only). ``how`` and ``seq`` say
    what happens to a document draft when the library already has that document. ``auto``: the
    owner did not look, so a stop counts as the bot's."""
    from .research import archive as build_archive
    from .research_auto import engine as build_engine
    from .research_boards import boards as build_boards
    from .research_findings import findings as build_findings
    from .research_queue import queues as build_queues
    from .research_records import records as build_records
    from .research_sync import reconcile_runs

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
        if row.tool == "research.idea.update":
            archive = await build_archive(request)
            idea = await archive.store.get_idea(ctx, _id(p["idea_id"]))
            if idea.scope_id != scope:
                raise NotApplied("想法不在这个项目里")
            changes = {k: p[k] for k in ("title", "origin", "conclusion", "status") if k in p}
            if "tags" in p:
                changes["tags"] = tuple(p["tags"])
            idea = await archive.update_idea(ctx, replace(idea, **changes), int(p["version"]))
            return {"idea_id": str(idea.id), "version": idea.version}
        if row.tool == "research.variant.update":
            await reconcile_runs(request, ctx)
            archive = await build_archive(request)
            variant = await archive.store.get_variant(ctx, _id(p["variant_id"]))
            if (await archive.store.get_idea(ctx, variant.idea_id)).scope_id != scope:
                raise NotApplied("变体不在这个项目里")
            if "status" in p and variant.status in ("queued", "running"):
                raise NotApplied("这个变体正在排队或运行，状态会随实验更新")
            fields = ("title", "change_summary", "result_summary", "status")
            notes = {k: p[k] for k in ("analysis", "decision") if k in p}
            if any(k in p for k in fields) or variant.version != int(p["version"]):
                variant = await archive.update_variant(
                    ctx, replace(variant, **{k: p[k] for k in fields if k in p}), int(p["version"])
                )
            if notes:
                await (await build_records(request)).set_notes(ctx, variant.id, notes)
            return {"variant_id": str(variant.id), "version": variant.version}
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
                parent_id=_id(p["parent_id"]) if "parent_id" in p else None,
                change_summary=p["change_summary"],
                created_by=by,
            )
            return {"variant_id": str(variant.id)}
        if row.tool == "research.finding.add":
            findings = await build_findings(request)
            evidence = [(str(e["kind"]), _id(e["id"])) for e in p.get("evidence", ())]
            finding = await findings.add_finding(
                ctx, scope, p["kind"], p["title"], p["body"], evidence=evidence, created_by=by
            )
            return {"finding_id": str(finding.id)}
        if row.tool == "research.finding.update":
            findings = await build_findings(request)
            current = await findings.store.get_finding(ctx, _id(p["finding_id"]))
            if current.scope_id != scope:
                raise NotApplied("发现不在这个项目里")
            texts = {k: p[k] for k in ("status", "kind", "title", "body") if k in p}
            saved = await findings.update_finding(ctx, replace(current, **texts), int(p["version"]))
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
                ctx,
                scope,
                _id(p["run_id"]),
                None,
                str(p.get("reason", ""))[:1000],
                by=by if auto else None,
            )
            return {"stop_id": str(stop.id)}
        if row.tool == "research.board.design":
            service = await build_boards(request)
            if "board_id" not in p:
                made = Board(service.ids(), scope, p["name"], p["definition"], designed_by=by)
                return {"board_id": str((await service.save(ctx, made)).id)}
            board = await service.store.get_board(ctx, _id(p["board_id"]))
            if board.scope_id != scope:
                raise NotApplied("看板不在这个项目里")
            saved_board = await service.save(
                ctx,
                replace(board, name=p.get("name", board.name), definition=p["definition"]),
                int(p["version"]),
            )
            return {"board_id": str(saved_board.id), "version": saved_board.version}
        if row.tool == "research.snapshot.create":
            service = await build_boards(request)
            snap = await service.freeze(ctx, scope, p["kind"], p["spec"])
            return {"snapshot_id": str(snap.id), "code": snap.code}
        if row.tool == "research.doc.draft":
            return await _save_draft(request, ctx, row, how, seq)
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

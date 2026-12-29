"""Research commands (m32 §7): ``python -m mantle_sdk <group> <action> …``.

    job run|put|get|read|list|stop|devices   (a script or command on another device, output comes back)
    queue submit|room|edit|list|eta|cancel|order|settings|signals|worker
    machine show|set|unset|check|join|clone   (what differs on this device: folders, Python, variables)
    test-eval request|status|record
    idea list|show|create      variant show|derive|resolve
    finding list|add|status    claim list|add|check
    baseline list|reported|reproduced
    run show|metrics|mark|summary|events|diagnoses|notices      link add|back      error-class add
    board list|show|create|update|refresh     report list|generate      draft check
    document list|show|create|write   (library documents; the device needs full access)
    snapshot --print|list|show|create|status|version    export table
    record show|config|derive|inherit|template|set-template|notes|attach|board|freeze|discuss
    codebase scan|show|excerpt|summary|export   (scan and export read local files only)
    capture check|init|backfill   (rules in .mantle/capture.toml; check and init are offline)
    audit list    candidate list|show    reminder set|list    docs onboarding    lookup ideas|idea|variant|search|backlinks

``MANTLE_URL``, ``MANTLE_TOKEN`` and ``MANTLE_SCOPE`` configure the server and project. Output is
JSON so scripts and schedulers can use it.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ._client import _AUDIT_ACTORS, _CANDIDATE_STATES, Client, connect
from ._run import MantleError

GROUPS = (
    "job",
    "machine",
    "codebase",
    "capture",
    "queue",
    "test-eval",
    "idea",
    "variant",
    "finding",
    "claim",
    "baseline",
    "run",
    "link",
    "error-class",
    "board",
    "record",
    "audit",
    "candidate",
    "reminder",
    "docs",
    "lookup",
    "report",
    "draft",
    "document",
    "snapshot",
    "export",
)


def _environment(values: list[str]) -> dict[str, str]:
    result = {}
    for item in values:
        name, sep, value = item.partition("=")
        if not sep or not name:
            raise SystemExit("mantle: expected --env key=value")
        result[name] = value
    return result


def _manuscript(path: Path, limit: int) -> str:
    try:
        with path.open(encoding="utf-8-sig") as file:
            text = file.read(limit + 1)
    except (OSError, ValueError):
        raise MantleError("Could not read the draft file") from None
    if len(text) > limit:
        raise MantleError(f"The file is longer than {limit} characters")
    return text


def _looks(raw: str) -> str:
    parts = [p.strip() for p in raw.split(",")]
    if not 0 < len(parts) <= 12 or not all(p.isdigit() and 0 < int(p) < 10**7 for p in parts):
        raise argparse.ArgumentTypeError("use up to 12 epochs, as 40,55,70")
    return ",".join(parts)


def _duration(raw: str) -> int:
    """``90``, ``90s``, ``30m``, ``2h`` or ``1d`` as whole seconds."""
    units = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    text = raw.strip().lower()
    scale = units.get(text[-1:], 0)
    number = text[:-1] if scale else text
    if not number.isdigit():
        raise argparse.ArgumentTypeError("use e.g. 90s, 30m, 2h or 1d")
    return int(number) * (scale or 1)


def _onboarding_text(docs: list[dict[str, Any]]) -> str:
    if not docs:
        return "这个项目还没有给 Bot 的入门文档或手册。\n"
    parts = []
    for doc in docs:
        mark = "（有更新）" if doc["changed"] else ""
        body = doc["text"] if doc["text"] else (doc["summary"] or "（没有可读的正文）")
        parts.append(f"# {doc['code']} {doc['title']}{mark} · 第 {doc['revision']} 版\n\n{body}\n")
    return "\n".join(parts)


def _kv(values: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for item in values:
        key, sep, raw = item.partition("=")
        if not sep:
            raise SystemExit(f"mantle: expected key=value, got {item!r}")
        try:
            out[key] = json.loads(raw)
        except ValueError:
            out[key] = raw
    return out


def _job_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    run = actions.add_parser(
        "run",
        help="run it and print its output",
        description="Runs on no GPU. Prints the output and returns the exit code of the job.",
        epilog="""example: job run "看 geo-w005 训练日志" --device SSG -- 'tail -n 50 ~/lab/logs/a.log'""",
    )
    run.add_argument("title", help="what it does, in plain words: the owner sees this")
    run.add_argument("--device", required=True, help="name, part of the name, or id")
    run.add_argument("--workdir", default="~")
    run.add_argument("--script", type=Path, help="local file to send and run; args after --")
    run.add_argument("--python", default="python3", help="interpreter there, for a .py script")
    run.add_argument("--limit", type=_duration, default=1800, help="stop it after this, e.g. 2h")
    run.add_argument("--ram", type=float, default=2, help="GB it may use; more ends it (default 2)")
    run.add_argument("--wait", type=_duration, default=540, help="seconds to wait here, then leave")
    run.add_argument("--detach", action="store_true", help="do not wait; print its id")
    run.add_argument("cmd", nargs="*", help="after --: one quoted shell line, or words")
    put = actions.add_parser("put", help="copy files or folders from here to a device")
    put.add_argument("files", nargs="+")
    put.add_argument("--device", required=True)
    put.add_argument("--to", required=True, help="folder there; made if missing")
    put.add_argument("--force", action="store_true", help="replace files that are there")
    get = actions.add_parser("get", help="copy files, folders or 'quoted*patterns' from a device")
    get.add_argument("files", nargs="+")
    get.add_argument("--device", required=True)
    get.add_argument("--workdir", default="~", help="where relative paths start there")
    get.add_argument("--to", default=".", help="folder here (default: this one)")
    get.add_argument("--force", action="store_true", help="replace files that are here")
    actions.add_parser("read", help="output so far, or the result").add_argument("item_id")
    actions.add_parser("stop").add_argument("item_id")
    actions.add_parser("list", help="side jobs that run, wait or just ended")
    actions.add_parser("devices", help="devices that take work")


def _job(args: argparse.Namespace, client: Client) -> Any:
    from . import _job as jobs

    if args.action == "devices":
        return client.queue().get("devices", [])
    if args.action == "list":
        return jobs.listing(client)
    if args.action == "stop":
        return jobs.stop(client, args.item_id)
    if args.action == "read":
        return jobs.show(jobs.read(client, args.item_id))
    if args.action == "put":
        return jobs.show(
            jobs.put(client, args.files, device=args.device, to=args.to, force=args.force)
        )
    if args.action == "get":
        return jobs.show(
            jobs.get(
                client,
                args.files,
                device=args.device,
                to=args.to,
                workdir=args.workdir,
                force=args.force,
            )
        )
    item = jobs.start(
        client,
        args.title,
        args.cmd,
        device=args.device,
        workdir=args.workdir,
        script=args.script,
        python=args.python,
        limit_s=args.limit,
        ram_gb=args.ram,
    )
    if args.detach:
        return {"id": item["id"], "state": item["state"]}

    def say(line: str) -> None:
        print(f"mantle: {line}", file=sys.stderr, flush=True)

    say(f"job {item['id']}")
    return jobs.show(jobs.wait(client, item, args.wait, say=say))


def _record_parser(parser: argparse.ArgumentParser) -> None:
    actions = parser.add_subparsers(dest="action", required=True)
    show = actions.add_parser("show", help="Read an experiment record")
    show.add_argument("idea_id")
    show.add_argument("--variant-id", "--variant")
    actions.add_parser("config", help="Read effective config and origins").add_argument(
        "variant_id"
    )
    actions.add_parser("inherit", help="Convert a copied config to inheritance").add_argument(
        "variant_id"
    )
    derive = actions.add_parser("derive", help="Derive a variant with inherited config")
    derive.add_argument("idea_id")
    derive.add_argument("parent_id")
    derive.add_argument("slug")
    derive.add_argument("title")
    derive.add_argument("--change", default="")
    source = derive.add_mutually_exclusive_group()
    source.add_argument("--overrides", type=Path, help="Overrides JSON file")
    source.add_argument("--config", type=Path, help="Full configuration JSON file")
    derive.add_argument(
        "--notes", type=Path, help="Rationale, sources, hypothesis and expectations JSON file"
    )
    read_template = actions.add_parser(
        "template", help="Read a project template or local overrides"
    )
    read_target = read_template.add_mutually_exclusive_group()
    read_target.add_argument("--idea-id")
    read_target.add_argument("--variant-id")
    template = actions.add_parser("set-template", help="Write a record template (default: project)")
    template.add_argument("path", type=Path, help="Template JSON file")
    target = template.add_mutually_exclusive_group()
    target.add_argument("--idea-id")
    target.add_argument("--variant-id")
    template_guard = template.add_mutually_exclusive_group()
    template_guard.add_argument("--version", type=int)
    template_guard.add_argument("--create-only", action="store_true")
    notes = actions.add_parser("notes", help="Update a variant's research notes")
    notes.add_argument("variant_id")
    notes.add_argument("path", type=Path, help="Notes JSON file")
    notes_guard = notes.add_mutually_exclusive_group()
    notes_guard.add_argument("--version", type=int)
    notes_guard.add_argument("--create-only", action="store_true")
    attach = actions.add_parser("attach", help="Attach an existing library asset")
    attach.add_argument("subject", choices=("idea", "variant"))
    attach.add_argument("subject_id")
    attach.add_argument("asset_id")
    board = actions.add_parser("board", help="Build a board from an idea's record")
    board.add_argument("idea_id")
    board.add_argument("--name")
    freeze = actions.add_parser("freeze", help="Create a citable snapshot")
    freeze.add_argument("idea_id")
    freeze.add_argument("kind", choices=("table", "figure"))
    freeze.add_argument("--variant-id")
    discuss = actions.add_parser(
        "discuss",
        help="Prepare a local draft only",
        description="Does not send a message. Confirm in the browser as the owner.",
    )
    discuss.add_argument("idea_id")
    discuss.add_argument("--variant-id")
    discuss.add_argument("--bot-id", required=True)
    discuss.add_argument("--conversation-id", required=True)
    discuss.add_argument("--question-file", type=Path, required=True, help="UTF-8 question file")


def _needs(parser: argparse.ArgumentParser) -> None:
    """What a queue item needs, the same for a new one and a waiting one."""
    add = parser.add_argument
    add(
        "--mode",
        choices=("auto", "exclusive", "cpu"),
        help="auto: an empty card, else part of one if it fits (default); exclusive: never shares; cpu",
    )
    add("--gpus", type=int, help="number of cards (1 unless given)")
    add(
        "--gpu-mem-gb",
        type=float,
        help="GPU memory it needs on each card; without it, it waits for an empty one",
    )
    add("--per-card", type=int, help="auto: how many may run on one card (2 unless given)")
    add("--min-mem-gb", type=float, help="only cards with at least this much memory in total")
    add("--cpus", type=float, help="CPU threads it needs")
    add("--ram-gb", type=float, help="memory it needs")
    add("--estimated-seconds", type=int, help="estimated duration for later items in the queue")
    add("--device")
    add("--reason", help="what these numbers rest on, in a sentence")


def _given(args: argparse.Namespace) -> dict[str, Any]:
    needs = {
        "mode": args.mode,
        "gpus": args.gpus,
        "gpu_mem_gb": args.gpu_mem_gb,
        "max_per_card": args.per_card,
        "min_mem_gb": args.min_mem_gb,
        "cpus": args.cpus,
        "ram_gb": args.ram_gb,
        "estimated_seconds": args.estimated_seconds,
        "device_id": args.device,
        "reason": args.reason,
    }
    return {key: value for key, value in needs.items() if value is not None}


def _folder(pair: str) -> tuple[str, str]:
    device, mark, folder = pair.partition("=")
    if not (device and mark and folder):
        raise MantleError("--also takes DEVICE=FOLDER")
    return device, folder


def _machine_parser(parser: argparse.ArgumentParser) -> None:
    m = parser.add_subparsers(dest="action", required=True)
    m.add_parser("show", help="the settings of this device")
    s = m.add_parser("set", help="set variables for every run here, or for one repository")
    s.add_argument("--repo")
    s.add_argument("--path", action="append", help="folder that comes first in PATH; repeatable")
    s.add_argument("env", nargs="*", metavar="NAME=VALUE")
    u = m.add_parser("unset")
    u.add_argument("--repo")
    u.add_argument("env", nargs="+", metavar="NAME")
    for name, text in (
        ("check", "is this device ready for a repository? Runs the check in its mantle.json"),
        ("join", "check, then let the queue send this repository's runs to this device"),
    ):
        c = m.add_parser(name, help=text)
        c.add_argument("repo")
        c.add_argument("--at", help="folder of an existing clone (default: from the code hub)")
        c.add_argument("--commit", default="origin/HEAD")
        if name == "join":
            c.add_argument("--device", required=True)
    k = m.add_parser("clone", help="a working copy of a repository of the code hub")
    k.add_argument("repo")
    k.add_argument("folder")
    n = m.add_parser("script", help="used by queue submit --repo: what the device then runs")
    n.add_argument("repo")
    n.add_argument("--commit", required=True, help="40-hex commit, the same on every device")
    n.add_argument("--workdir", default=".", help="folder inside the repository")
    n.epilog = "The command follows after --"
    w = m.add_parser("attend", help="used by script: read along with the output of a run")
    w.add_argument("folder", type=Path)


def _machine(args: argparse.Namespace) -> Any:
    from . import _machine as machine

    try:
        if args.action == "show":
            return machine.settings()
        if args.action == "set":
            pairs = [pair.partition("=") for pair in args.env]
            if not all(mark for _, mark, _ in pairs) or not (pairs or args.path):
                raise MantleError("Expected NAME=VALUE or --path")
            return machine.save(args.repo, {name: text for name, _, text in pairs}, args.path)
        if args.action == "unset":
            return machine.save(args.repo, dict.fromkeys(args.env))
        if args.action == "clone":
            return {"repo": args.repo, "folder": machine.work_copy(args.repo, args.folder)}
        if args.action == "attend":
            from ._supervise import attend

            # A training may print anything; a byte that is no text must not end the reading.
            with open(0, encoding="utf-8", errors="replace", closefd=False) as lines:
                return attend(args.folder, lines)
        if args.action == "script":
            print(machine.script(args.repo, args.commit, args.workdir, args.command))
            return 0
        root, commit, code = machine.look(args.repo, args.at, args.commit)
    except machine.MachineError as error:
        raise MantleError(str(error)) from None
    if code != 0:
        raise MantleError(f"{args.repo} 的自检没有通过（退出码 {code}）")
    result = {"repo": args.repo, "path": str(root), "commit": commit, "ready": True}
    if args.action == "join":
        client = connect(args.scope)
        known = any(
            r.get("name") == args.repo and r.get("device_id") == args.device for r in client.repos()
        )
        if not known:
            client.repo_add(args.repo, args.device, str(root))
        result["device_id"] = args.device
    return result


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m mantle_sdk")
    p.add_argument("--scope", help="Project scope (default: MANTLE_SCOPE)")
    g = p.add_subparsers(dest="group", required=True)

    q = g.add_parser("queue").add_subparsers(dest="action", required=True)
    s = q.add_parser("submit")
    s.add_argument("variant", help="idea/variant")
    s.add_argument("--cmd", required=True)
    s.add_argument("--workdir", required=True)
    _needs(s)
    s.add_argument("--env", action="append", default=[], help="MANTLE_*/HP_* key=value")
    s.add_argument(
        "--look-at", type=_looks, help="epochs at which a bot is woken to judge it: 40,55"
    )
    s.add_argument(
        "--also",
        action="append",
        default=[],
        help="DEVICE=FOLDER: another device where the code is ready; it runs where there is room",
    )
    s.add_argument("--only", action="store_true", help="run on --device and nowhere else")
    s.add_argument("--repo", help="run a commit of this registered repository (any GPU device)")
    s.add_argument("--commit", default="HEAD", help="with --repo: 40-hex commit or git revision")
    q.add_parser("room", help="what each device has left: GPU memory, CPU threads, memory")
    e = q.add_parser("edit", help="change what a waiting item needs; it keeps its place")
    e.add_argument("item_id")
    _needs(e)
    e.add_argument(
        "--anywhere", action="store_true", help="not tied to one device: wherever its code is ready"
    )
    rd = q.add_parser("ready", help="the code of a waiting item is ready on another device too")
    rd.add_argument("item_id")
    rd.add_argument("--device", required=True)
    rd.add_argument("--workdir", required=True, help="its folder there")
    q.add_parser("list")
    q.add_parser("eta", help="show remaining and waiting time estimates in seconds")
    c = q.add_parser("cancel")
    c.add_argument("item_id")
    o = q.add_parser("order")
    o.add_argument("item_ids", nargs="+")
    o.add_argument("--revision", type=int)
    st = q.add_parser("settings")
    toggle = st.add_mutually_exclusive_group()
    toggle.add_argument("--backfill", action="store_true", default=None)
    toggle.add_argument("--no-backfill", dest="backfill", action="store_false")
    allowed = st.add_mutually_exclusive_group()
    allowed.add_argument("--device", action="append")
    allowed.add_argument("--all-devices", action="store_true", help="clear the device restriction")
    st.add_argument("--revision", type=int, help="require this queue revision")
    sp = q.add_parser("spare", help="how many cards of a machine stay free for other people")
    sp.add_argument("count", type=int)
    sp.add_argument("--device", required=True)
    q.add_parser("signals", help="list approved stops for this project").add_argument(
        "--device", required=True
    )
    w = q.add_parser("worker")
    w.add_argument("--device", required=True)
    w.add_argument("--show-users", action="store_true")
    w.add_argument("--once", action="store_true")
    w.add_argument(
        "--repo", action="append", default=[], help="name=path for items that pin a commit"
    )

    t = g.add_parser("test-eval").add_subparsers(dest="action", required=True)
    r = t.add_parser("request")
    r.add_argument("variant")
    r.add_argument("--run", required=True)
    r.add_argument("--checkpoint", required=True)
    r.add_argument("--step", type=int)
    r.add_argument("--rule", default="best_val", choices=("best_val", "last", "step_n"))
    r.add_argument("--supersede-reason", default="")
    t.add_parser("status").add_argument("eval_id")
    rec = t.add_parser("record")
    rec.add_argument("eval_id")
    rec.add_argument("metrics", nargs="+", help="name=value")
    rec.add_argument("--split-hash", default="")

    i = g.add_parser("idea").add_subparsers(dest="action", required=True)
    il = i.add_parser("list")
    il.add_argument("--q")
    il.add_argument("--status")
    i.add_parser("show").add_argument("idea_id")
    ic = i.add_parser("create")
    ic.add_argument("slug")
    ic.add_argument("title")
    ic.add_argument(
        "--origin",
        default="",
        help="one or two sentences; cite what is on record, such as [[F-01]] or [[D-04]]",
    )
    ic.add_argument("--tag", action="append", default=[])

    iu = i.add_parser("update", help="Change an idea's texts; files are Markdown in UTF-8")
    iu.add_argument("idea_id")
    iu.add_argument("--version", type=int, required=True, help="the version you read")
    iu.add_argument("--title")
    iu.add_argument("--origin-file", type=Path)
    iu.add_argument("--conclusion-file", type=Path)
    iu.add_argument("--status", choices=("idea", "active", "concluded", "abandoned"))
    iu.add_argument("--tag", action="append")

    v = g.add_parser("variant").add_subparsers(dest="action", required=True)
    vu = v.add_parser("update", help="Change a variant's texts; files are Markdown in UTF-8")
    vu.add_argument("variant_id")
    vu.add_argument("--version", type=int, required=True, help="the version you read")
    vu.add_argument("--title")
    vu.add_argument("--change-file", type=Path)
    vu.add_argument("--result-file", type=Path)
    vu.add_argument("--status", choices=("idea", "ready", "done", "abandoned"))
    vu.add_argument(
        "--parent", help="the variant it was made on, as idea/variant; none takes it away"
    )
    v.add_parser("show").add_argument("variant_id")
    v.add_parser("resolve").add_argument("ref")
    vc = v.add_parser("code-refs", help="link a committed file to a variant")
    vc.add_argument("variant_id")
    vc.add_argument("--repo", required=True, help="repository UUID or name")
    vc.add_argument("--commit", default="HEAD", help="40-hex commit, or a git revision here")
    vc.add_argument("--path", required=True)
    vc.add_argument("--lines", help="start-end")
    vc.add_argument("--role", choices=("impl", "config", "data"))
    vd = v.add_parser("derive")
    vd.add_argument("idea")
    vd.add_argument("slug")
    vd.add_argument("title")
    vd.add_argument(
        "--parent",
        help="the variant the change was made on: its slug, or idea/variant for another idea. "
        "The score counts only what is gained over it",
    )
    vd.add_argument("--change", default="")
    vd.add_argument("--config", help="JSON file")

    _job_parser(g.add_parser("job", help="Run something that is no experiment on a device"))

    _machine_parser(g.add_parser("machine", help="What differs on this device, kept out of code"))

    f = g.add_parser("finding").add_subparsers(dest="action", required=True)
    f.add_parser("list")
    fa = f.add_parser("add")
    fa.add_argument("kind", choices=("phenomenon", "result", "problem", "conclusion"))
    fa.add_argument("title")
    fa.add_argument("--body", default="")
    fa.add_argument("--variant", action="append", default=[], help="variant id as evidence")
    fa.add_argument("--run", action="append", default=[], help="run id as evidence")
    fs = f.add_parser("status")
    fs.add_argument("finding_id")
    fs.add_argument("status", choices=("open", "verified", "resolved", "rejected"))
    fs.add_argument("--version", type=int, required=True)

    cl = g.add_parser("claim").add_subparsers(dest="action", required=True)
    cl.add_parser("list")
    ca = cl.add_parser("add")
    ca.add_argument("paper_id")
    ca.add_argument("statement")
    ca.add_argument("--anchor", default="")
    cc = cl.add_parser("check")
    cc.add_argument("claim_id")
    cc.add_argument("status", choices=("unverified", "consistent", "partial", "inconsistent"))
    cc.add_argument("--note", default="")
    cc.add_argument("--version", type=int, required=True)

    b = g.add_parser("baseline").add_subparsers(dest="action", required=True)
    b.add_parser("list")
    br = b.add_parser("reported")
    br.add_argument("method")
    br.add_argument("metrics", nargs="+", help="name=value")
    br.add_argument("--citation", required=True)
    br.add_argument("--split", default="")
    br.add_argument("--eval-set", default="test", choices=("val", "test"))
    bp = b.add_parser("reproduced")
    bp.add_argument("method")
    bp.add_argument("--run")
    bp.add_argument("--rule", default="final", choices=("final", "best_val", "last", "step"))
    bp.add_argument("--step", type=int)
    bp.add_argument("--metric", action="append", default=[])
    bp.add_argument("--test-eval")
    bp.add_argument("--split", default="")

    ru = g.add_parser("run").add_subparsers(dest="action", required=True)
    ru.add_parser("show").add_argument("run_id")
    curve = ru.add_parser(
        "metrics",
        help="values of one or more runs, a row per step",
        epilog="example: run metrics lt-combo/head-mask-s2020 obj-overfit/aug --key 'val/mRecall*'",
    )
    curve.add_argument("refs", nargs="+", help="run id, or idea/variant for its latest run")
    curve.add_argument(
        "--key", action="append", default=[], help="name or pattern; none lists them"
    )
    curve.add_argument("--last", type=int, help="only the last N steps")
    curve.add_argument("--json", action="store_true")
    rm = ru.add_parser("mark")
    rm.add_argument("run_id")
    rm.add_argument("outcome", choices=("poor", "invalid", "clear"))
    rm.add_argument("--note", default="")
    rs = ru.add_parser("summary")
    rs.add_argument("run_id")
    rs.add_argument("--metric")
    rs.add_argument("--direction", default="max", choices=("max", "min"))
    ru.add_parser("diagnoses", help="read unverified suggestions from server rules").add_argument(
        "--run"
    )
    ru.add_parser("notices", help="list rule-approved notices in this project").add_argument(
        "--days", type=int, default=1
    )
    re_ = ru.add_parser("events")
    re_.add_argument("run_id")
    re_.add_argument("--kind")

    lk = g.add_parser("link").add_subparsers(dest="action", required=True)
    la = lk.add_parser("add")
    la.add_argument("src_kind")
    la.add_argument("src_id")
    la.add_argument("rel")
    la.add_argument("dst_kind")
    la.add_argument("dst")
    lb = lk.add_parser("back")
    lb.add_argument("target", help="id or key")

    ec = g.add_parser("error-class").add_subparsers(dest="action", required=True)
    ea = ec.add_parser("add")
    ea.add_argument("err_class")
    ea.add_argument("pattern")
    ea.add_argument("--field", default="message", choices=("exc_type", "message", "stderr"))

    _record_parser(g.add_parser("record", help="Experiment records and config inheritance"))
    lookup = g.add_parser(
        "lookup", description="Read compact research summaries in one project."
    ).add_subparsers(dest="action", required=True)
    lookup.add_parser("ideas")
    lookup.add_parser("idea").add_argument("id")
    lookup.add_parser("variant").add_argument("id")
    lookup.add_parser("search").add_argument(
        "query", help="Search text or - to read one line from stdin"
    )
    links = lookup.add_parser("backlinks")
    links.add_argument("id")
    links.add_argument("--kind", help="Disambiguate the target type, e.g. idea, run, finding")
    candidate = g.add_parser(
        "candidate", description="Read summaries. Only the owner can decide in the browser."
    ).add_subparsers(dest="action", required=True)
    candidate.add_parser("list").add_argument("--status", choices=_CANDIDATE_STATES)
    candidate.add_parser("show").add_argument("candidate_id")

    reminder = g.add_parser(
        "reminder", description="Set a reminder for this bot, or list one bot's reminders."
    ).add_subparsers(dest="action", required=True)
    remind = reminder.add_parser(
        "set", help="wake this bot in its chat later (uses MANTLE_BOT_ID / MANTLE_CONVERSATION_ID)"
    )
    remind.add_argument("note")
    when = remind.add_mutually_exclusive_group(required=True)
    when.add_argument("--after", type=_duration, help="e.g. 90s, 30m, 2h, 1d")
    when.add_argument("--at", help="ISO time with offset, e.g. 2026-12-21T09:00:00+08:00")
    remind.add_argument("--run", action="append", default=[], help="related run id (repeatable)")
    reminder.add_parser("list").add_argument("--bot", required=True, help="Bot UUID")

    docs = g.add_parser(
        "docs", description="Project manual and onboarding docs for this bot (m32 §4.14)."
    ).add_subparsers(dest="action", required=True)
    onboarding = docs.add_parser(
        "onboarding", help="read the project's rules for bots (uses MANTLE_BOT_ID); marks them read"
    )
    onboarding.add_argument("--bot", help="Bot UUID (default: MANTLE_BOT_ID)")
    onboarding.add_argument("--json", action="store_true", help="print JSON instead of text")

    audit = (
        g.add_parser("audit")
        .add_subparsers(dest="action", required=True)
        .add_parser(
            "list", description="List project changes. Confirm any eligible undo in the browser."
        )
    )
    audit.add_argument("--actor", choices=_AUDIT_ACTORS)
    audit.add_argument("--cursor", help="Previous page's next_cursor")
    audit.add_argument("--limit", type=int, default=40, help="Page size (1 to 100)")

    report = g.add_parser("report").add_subparsers(dest="action", required=True)
    report.add_parser("list").add_argument("--period", choices=("this", "last"))
    generate = report.add_parser("generate")
    generate.add_argument("--period", choices=("this", "last"), default="last")
    generate.add_argument("--text", action="store_true", help="Write only the Markdown report")
    draft = g.add_parser("draft").add_subparsers(dest="action", required=True).add_parser("check")
    draft.add_argument("path", type=Path, help="UTF-8 manuscript file to send for checking")
    draft.add_argument(
        "--doc-id", help="Replace references on this library document (requires write access)"
    )

    document = g.add_parser("document").add_subparsers(dest="action", required=True)
    document.add_parser("list")
    shown = document.add_parser("show", help="the text on its own, or everything with --json")
    shown.add_argument("document_id")
    shown.add_argument("--json", action="store_true")
    made = document.add_parser("create", help="a new Markdown document from a UTF-8 file")
    made.add_argument("name")
    made.add_argument("path", type=Path)
    written = document.add_parser("write", help="replace the text with a UTF-8 file")
    written.add_argument("document_id")
    written.add_argument("path", type=Path)
    written.add_argument(
        "--seq", type=int, required=True, help="the seq shown by document show --json"
    )

    board = g.add_parser("board").add_subparsers(dest="action", required=True)
    board.add_parser("list")
    for action in ("show", "refresh"):
        board.add_parser(action).add_argument("board_id")
    for action in ("create", "update"):
        edit = board.add_parser(action)
        if action == "update":
            edit.add_argument("board_id")
            edit.add_argument("--version", type=int, required=True)
        edit.add_argument("--name", required=True)
        edit.add_argument("--definition", type=Path, required=True, help="Board JSON file")
        edit.add_argument("--baseline", help="Baseline UUID (omitting clears it on update)")

    sn = g.add_parser("snapshot")
    sn.add_argument(
        "--print",
        action="store_true",
        dest="show",
        help="Preview a local training snapshot offline",
    )
    sn.add_argument("--config", help="JSON file")
    sn.add_argument("--split-name")
    sn.add_argument("--split-path", action="append", default=[])
    snapshots = sn.add_subparsers(dest="action")
    snapshots.add_parser("list")
    for action in ("show", "status", "version"):
        snapshots.add_parser(action).add_argument("snapshot_id")
    freeze = snapshots.add_parser("create")
    freeze.add_argument("--kind", default="table", choices=("table", "figure"))
    freeze.add_argument("--spec", type=Path, required=True, help="Snapshot spec JSON file")

    export = g.add_parser("export").add_subparsers(dest="action", required=True).add_parser("table")
    export.add_argument("--spec", type=Path, required=True, help="Table spec JSON file")
    export.add_argument("--format", default="markdown", choices=("markdown", "csv", "latex"))
    export.add_argument("--decimals", type=int, choices=range(9))
    for name in ("bold-best", "underline-second", "sources"):
        export.add_argument("--" + name, action=argparse.BooleanOptionalAction)
    export.add_argument(
        "--text", action="store_true", help="Write raw table to stdout and warnings to stderr"
    )
    cap = g.add_parser("capture").add_subparsers(dest="action", required=True)
    ck = cap.add_parser("check", help="dry-run the rules on existing outputs (offline)")
    ck.add_argument("--dir", type=Path, default=Path())
    ck.add_argument("--rules", type=Path, help="default: <dir>/.mantle/capture.toml")
    ck.add_argument("--log", type=Path, help="a saved stdout log to try the stdout rules on")
    ci = cap.add_parser("init", help="draft rules from the output files found (offline)")
    ci.add_argument("--dir", type=Path, default=Path())
    ci.add_argument("--write", action="store_true", help="save to .mantle/capture.toml if absent")
    cf = cap.add_parser("backfill", help="send outputs of a finished job to a run")
    cf.add_argument("--run", required=True, help="run id (linked to a project variant)")
    cf.add_argument("--dir", type=Path, default=Path())
    cf.add_argument("--rules", type=Path)
    cf.add_argument("--log", type=Path, help="also apply stdout rules to this log")
    cb = g.add_parser("codebase").add_subparsers(dest="action", required=True)
    sc = cb.add_parser("scan", help="read datasets, model architecture, entry points (local)")
    sc.add_argument("--path", type=Path, default=Path())
    sc.add_argument("--repo", help="repository UUID or name; with --push uploads the card")
    sc.add_argument("--push", action="store_true")
    sc.add_argument("--no-excerpts", action="store_true", help="share the card only, no code")
    cb.add_parser("show").add_argument("repo")
    ce = cb.add_parser("excerpt")
    ce.add_argument("repo")
    ce.add_argument("excerpt_id", help="path:Class as listed by show")
    cs = cb.add_parser("summary", help="write the overview a newcomer reads first")
    cs.add_argument("repo")
    cs.add_argument("--file", type=Path, required=True, help="UTF-8 text, at most 8000 characters")
    cs.add_argument("--version", type=int, required=True)
    ex = cb.add_parser("export", help="build a clean open-source folder (local)")
    ex.add_argument("--path", type=Path, default=Path())
    ex.add_argument("--out", type=Path, required=True)
    ex.add_argument("--repo", help="take the written summary from this repository's card")
    ex.add_argument("--idea", help="add this idea's record table as results")
    ex.add_argument("--license", dest="license_name", choices=("MIT",))
    ex.add_argument("--holder", default="")
    ex.add_argument("--title")
    ex.add_argument("--include", action="append", default=[], help="extra glob, e.g. assets/*")
    return p


def _capture(args: argparse.Namespace) -> Any:
    from . import _capture as cp

    root = args.dir.resolve()
    if args.action == "init":
        draft = cp.draft_rules(root)
        target = root / cp.RULES
        if args.write and not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(draft + "\n", encoding="utf-8")
            return {"written": str(target)}
        return {"draft": draft}
    try:
        rules = cp.load_rules(root, args.rules)
    except ValueError as error:
        raise MantleError(str(error)) from None
    if args.action == "check":
        sink: Any = cp.Collected()
    else:
        client = connect(args.scope)
        sink = cp.ClientSink(client._send, _research_uuid(args.run))
    capture = cp.Capture(root, sink, rules)
    if args.log:
        try:
            with args.log.open(encoding="utf-8", errors="replace") as log:
                for line in log:
                    capture.line(line)
        except OSError:
            raise MantleError("Could not read the log") from None
    files = capture.scan()
    if args.action == "check":
        return {"files": files, "problems": capture.problems, **sink.report()}
    return {"files": files, "problems": capture.problems, "send_errors": sink.errors}


def _research_uuid(value: str) -> str:
    from uuid import UUID

    try:
        return str(UUID(value))
    except ValueError:
        raise MantleError("Expected a run UUID") from None


def _codebase(args: argparse.Namespace) -> Any:
    from . import _codebase as cb

    a = args.action
    if a == "scan":
        card, excerpts = cb.scan(args.path, excerpts=not args.no_excerpts)
        if not args.push:
            return {"card": card, "excerpts": sorted(excerpts)}
        if not args.repo:
            raise MantleError("--push needs --repo")
        client = connect(args.scope)
        return client.code_card_push(
            client.repo_id(args.repo), card, excerpts, card.get("commit") or ""
        )
    if a == "export":
        summary = results = ""
        if args.repo or args.idea:
            client = connect(args.scope)
            if args.repo:
                summary = client.code_card(client.repo_id(args.repo)).get("summary") or ""
            if args.idea:
                results = cb.results_table(client.record(args.idea))
        try:
            return cb.export(
                args.path,
                args.out,
                card=None,
                summary=summary,
                results=results,
                license_name=args.license_name,
                holder=args.holder,
                title=args.title,
                extra=args.include,
            )
        except ValueError as error:
            raise MantleError(str(error)) from None
    client = connect(args.scope)
    repo = client.repo_id(args.repo)
    if a == "show":
        return client.code_card(repo)
    if a == "excerpt":
        return client.code_excerpt(repo, args.excerpt_id)
    try:
        text = args.file.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        raise MantleError("Could not read the summary file") from None
    return client.code_card_summary(repo, text, args.version)


def _commit(rev: str) -> str:
    if len(rev) == 40 and all(c in "0123456789abcdef" for c in rev):
        return rev
    import subprocess

    try:
        out = subprocess.run(  # noqa: S603
            ["git", "rev-parse", "--verify", rev + "^{commit}"],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise MantleError("Could not resolve the commit here; pass the 40-hex hash") from None
    return out


def _managed(cmd: str, repo: str, commit: str, workdir: str) -> str:
    """A repository with a mantle.json runs with the settings of the device it lands on."""
    from . import _machine as machine

    try:
        return machine.queued(repo, commit, workdir, cmd) if machine.managed(commit) else cmd
    except machine.MachineError as error:
        raise MantleError(str(error)) from None


def _pair(raw: str) -> tuple[str, str]:
    name, sep, path = raw.partition("=")
    if not sep or not name or not path:
        raise SystemExit("mantle: expected --repo name=path")
    return name, path


def _lines(raw: str | None) -> tuple[int, int] | None:
    if not raw:
        return None
    first, _, last = raw.partition("-")
    try:
        start, end = int(first), int(last or first)
    except ValueError:
        raise MantleError("Expected --lines start-end") from None
    if not 1 <= start <= end:
        raise MantleError("Expected --lines start-end")
    return start, end


def _json_file(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, OSError, RecursionError):
        raise MantleError("Could not read the JSON file") from None
    if not isinstance(value, dict):
        raise MantleError("Expected a JSON object in the file")
    return value


def _discussion(args: argparse.Namespace) -> dict[str, Any]:
    try:
        with args.question_file.open(encoding="utf-8-sig") as source:
            question = source.read(2001)
    except (OSError, ValueError):
        raise MantleError("Could not read the question file") from None
    return Client.record_discussion_draft(
        args.idea_id,
        question,
        bot_id=args.bot_id,
        conversation_id=args.conversation_id,
        variant_id=args.variant_id,
    )


def _record(args: argparse.Namespace, client: Client) -> dict[str, Any]:
    if args.action == "show":
        return client.record(args.idea_id, variant_id=args.variant_id)
    if args.action == "config":
        return client.variant_config(args.variant_id)
    if args.action == "derive":
        return client.record_derive(
            args.idea_id,
            args.parent_id,
            args.slug,
            args.title,
            change=args.change,
            overrides=_json_file(args.overrides) if args.overrides else None,
            config=_json_file(args.config) if args.config else None,
            notes=_json_file(args.notes) if args.notes else None,
        )
    if args.action == "inherit":
        return client.variant_inherit(args.variant_id)
    if args.action == "template":
        return client.record_template(idea_id=args.idea_id, variant_id=args.variant_id)
    if args.action == "set-template":
        return client.record_set_template(
            _json_file(args.path),
            version=args.version,
            create_only=args.create_only,
            idea_id=args.idea_id,
            variant_id=args.variant_id,
        )
    if args.action == "notes":
        return client.record_notes(
            args.variant_id,
            _json_file(args.path),
            version=args.version,
            create_only=args.create_only,
        )
    if args.action == "attach":
        return client.record_attach(args.subject, args.subject_id, args.asset_id)
    if args.action == "board":
        return client.record_board(args.idea_id, name=args.name)
    if args.action == "freeze":
        return client.record_freeze(args.idea_id, args.kind, variant_id=args.variant_id)
    raise MantleError("Unknown experiment record command")


def _changes(**given: Any) -> dict[str, Any]:
    """What an update changes; a file stands for the text in it."""
    try:
        found = {
            key: value.read_text(encoding="utf-8") if isinstance(value, Path) else value
            for key, value in given.items()
            if value is not None
        }
    except (OSError, UnicodeError):
        raise MantleError("Cannot read the text file") from None
    if not found:
        raise MantleError("Say what to change")
    return found


def _do(args: argparse.Namespace, client: Client) -> Any:  # noqa: C901, PLR0911, PLR0912
    g, a = args.group, getattr(args, "action", None)
    if g == "job":
        return _job(args, client)
    if g == "record":
        return _record(args, client)
    if g == "lookup":
        if a == "ideas":
            return client.research_ideas()
        if a == "idea":
            return client.research_idea(args.id)
        if a == "variant":
            return client.research_variant(args.id)
        if a == "search":
            query = args.query
            if query == "-":
                try:
                    query = sys.stdin.readline(203).rstrip("\r\n")
                except (OSError, UnicodeError):
                    raise MantleError("Cannot read research query") from None
            return client.research_search(query)
        return client.research_backlinks(args.id, kind=args.kind)
    if g == "candidate":
        if a == "list":
            return client.candidates(status=args.status)
        return client.candidate(args.candidate_id)
    if g == "docs":
        return client.onboarding(bot_id=args.bot)
    if g == "reminder":
        if a == "set":
            return client.set_reminder(args.note, after=args.after, at=args.at, runs=args.run)
        return client.reminders(args.bot)
    if g == "audit":
        return client.actions(actor=args.actor, cursor=args.cursor, limit=args.limit)
    if g == "report":
        if a == "list":
            return client.reports(args.period)
        return client.report_generate(args.period)
    if g == "draft":
        return client.draft_check(_manuscript(args.path, 262144), doc_id=args.doc_id)
    if g == "document":
        if a == "list":
            return client.documents()
        if a == "show":
            seen = client.document(args.document_id)
            if args.json:
                return seen
            if seen.get("text") is None:
                raise MantleError("This document is rich text; open it in the browser")
            return str(seen["text"])
        text = _manuscript(args.path, 200_000)
        if a == "create":
            return client.document_create(args.name, text)
        return client.document_write(args.document_id, args.seq, text)
    if g == "board":
        if a == "list":
            return client.boards()
        if a == "show":
            return client.board(args.board_id)
        if a == "refresh":
            return client.board_refresh(args.board_id)
        definition = _json_file(args.definition)
        if a == "create":
            return client.board_create(args.name, definition, baseline_id=args.baseline)
        return client.board_update(
            args.board_id, args.version, args.name, definition, baseline_id=args.baseline
        )
    if g == "snapshot":
        if a == "list":
            return client.snapshots()
        if a == "create":
            return client.snapshot_create(_json_file(args.spec), kind=args.kind)
        if a == "show":
            return client.snapshot(args.snapshot_id)
        if a == "status":
            return client.snapshot_status(args.snapshot_id)
        return client.snapshot_version(args.snapshot_id)
    if g == "export":
        options = {
            k: getattr(args, k)
            for k in ("decimals", "bold_best", "underline_second", "sources")
            if getattr(args, k) is not None
        }
        return client.export_table(_json_file(args.spec), format=args.format, options=options)
    if g == "queue":
        if a == "submit":
            code = (args.repo, _commit(args.commit)) if args.repo else None
            return client.queue_submit(
                args.variant,
                _managed(args.cmd, *code, args.workdir) if code else args.cmd,
                args.workdir,
                **_given(args),
                env={
                    **_environment(args.env),
                    **({"MANTLE_LOOK_AT": args.look_at} if args.look_at else {}),
                },
                code=code,
                workdirs=dict(_folder(pair) for pair in args.also),
                only=args.only,
            )
        if a == "room":
            return client.queue_room()
        if a == "edit":
            loose = {"device_id": None} if args.anywhere else {}
            return client.queue_edit(args.item_id, **_given(args), **loose)
        if a == "ready":
            return client.queue_ready(args.item_id, args.device, args.workdir)
        if a == "list":
            return client.queue()
        if a == "eta":
            return client.queue_eta()
        if a == "cancel":
            client.queue_cancel(args.item_id)
            return {"cancelled": args.item_id}
        if a == "order":
            return client.queue_order(args.item_ids, revision=args.revision)
        if a == "settings":
            return client.queue_settings(
                backfill=args.backfill,
                allowed_devices=[] if args.all_devices else args.device,
                revision=args.revision,
            )
        if a == "spare":
            client.queue_spare(args.device, args.count)
            return {"device_id": args.device, "spare_gpus": args.count}
        if a == "signals":
            return client.queue_signals(args.device)
        return client.queue_worker(
            args.device,
            show_users=args.show_users,
            once=args.once,
            repos=dict(_pair(r) for r in args.repo),
        )
    if g == "test-eval":
        if a == "request":
            return client.test_eval_request(
                args.variant,
                args.run,
                args.checkpoint,
                step=args.step,
                rule=args.rule,
                supersede_reason=args.supersede_reason,
            )
        if a == "status":
            return client.test_eval(args.eval_id)
        return client.test_eval_record(
            args.eval_id, {k: float(v) for k, v in _kv(args.metrics).items()}, args.split_hash
        )
    if g == "idea":
        if a == "list":
            return client.ideas(q=args.q, status=args.status)
        if a == "show":
            return client.idea(args.idea_id)
        if a == "update":
            return client.idea_update(
                args.idea_id,
                args.version,
                **_changes(
                    title=args.title,
                    origin=args.origin_file,
                    conclusion=args.conclusion_file,
                    status=args.status,
                    tags=args.tag,
                ),
            )
        return client.idea_create(args.slug, args.title, origin=args.origin, tags=args.tag)
    if g == "variant":
        if a == "show":
            return client.variant(args.variant_id)
        if a == "update":
            start: dict[str, Any] = {}
            if args.parent == "none":
                start = {"clear_parent": True}
            elif args.parent:
                found = client.resolve(args.parent).get("variant_id")
                if not found:
                    raise ValueError("--parent is a variant: idea/variant")
                start = {"parent_id": found}
            return client.variant_update(
                args.variant_id,
                args.version,
                **_changes(
                    title=args.title,
                    change_summary=args.change_file,
                    result_summary=args.result_file,
                    status=args.status,
                    **start,
                ),
            )
        if a == "resolve":
            return client.resolve(args.ref)
        if a == "code-refs":
            return client.variant_code_ref(
                args.variant_id,
                args.repo,
                _commit(args.commit),
                args.path,
                lines=_lines(args.lines),
                role=args.role,
            )
        config = json.loads(open(args.config).read()) if args.config else None  # noqa: SIM115, PTH123
        return client.variant_derive(
            args.idea, args.slug, args.title, parent=args.parent, change=args.change, config=config
        )
    if g == "finding":
        if a == "list":
            return client.findings()
        if a == "add":
            evidence = [("variant", x) for x in args.variant] + [("run", x) for x in args.run]
            return client.finding_add(args.kind, args.title, args.body, evidence=evidence)
        return client.finding_update(args.finding_id, args.version, status=args.status)
    if g == "claim":
        if a == "list":
            return client.claims()
        if a == "add":
            return client.claim_add(args.paper_id, args.statement, anchor=args.anchor)
        return client.claim_check(args.claim_id, args.version, args.status, args.note)
    if g == "baseline":
        if a == "list":
            return client.baselines()
        if a == "reported":
            return client.baseline_reported(
                args.method,
                {k: float(v) for k, v in _kv(args.metrics).items()},
                args.citation,
                split=args.split,
                eval_set=args.eval_set,
            )
        return client.baseline_reproduced(
            args.method,
            run_id=args.run,
            rule=args.rule,
            step=args.step,
            metrics=args.metric,
            test_eval_id=args.test_eval,
            split=args.split,
        )
    if g == "run":
        if a == "show":
            return client.run(args.run_id)
        if a == "metrics":
            from . import _curves

            return _curves.show(client, args.refs, args.key, last=args.last, as_json=args.json)
        if a == "mark":
            return client.mark_run(
                args.run_id, None if args.outcome == "clear" else args.outcome, args.note
            )
        if a == "summary":
            return client.summary(args.run_id, metric=args.metric, direction=args.direction)
        if a == "notices":
            return client.research_notifications(days=args.days)
        if a == "diagnoses":
            return client.diagnoses(args.run)
        return client.events(run_id=args.run_id, kind=args.kind)
    if g == "link":
        if a == "add":
            is_id = len(args.dst) == 36 and args.dst.count("-") == 4
            return client.link(
                args.src_kind,
                args.src_id,
                args.dst_kind,
                args.rel,
                dst_id=args.dst if is_id else None,
                dst_key=None if is_id else args.dst,
            )
        is_id = len(args.target) == 36 and args.target.count("-") == 4
        return client.backlinks(
            id=args.target if is_id else None, key=None if is_id else args.target
        )
    if g == "error-class":
        return client.error_class_add(args.err_class, args.pattern, args.field)
    raise SystemExit(f"mantle: unknown command {g} {a}")


def main(argv: list[str]) -> int:
    parser = _parser()
    command: list[str] = []
    if "machine" in argv[:3] and "--" in argv:  # everything after it belongs to the command
        cut = argv.index("--")
        argv, command = argv[:cut], argv[cut + 1 :]
    args = parser.parse_args(argv)
    if args.group == "machine":
        args.command = command
    if (
        args.group == "snapshot"
        and args.action
        and (args.show or args.config is not None or args.split_name is not None or args.split_path)
    ):
        parser.error("Local snapshot preview options cannot be combined with a server action")
    if args.group == "snapshot" and not args.action:
        if not args.show:
            parser.error("snapshot requires --print or a server action")
        from ._research import snapshot

        try:
            config = _json_file(Path(args.config)) if args.config else None
        except MantleError as error:
            print(f"mantle: {error}", file=sys.stderr)
            return 1
        split = (
            {"name": args.split_name or "", "paths": args.split_path} if args.split_path else None
        )
        print(json.dumps(snapshot(config, split=split), indent=2, ensure_ascii=False))
        return 0
    try:
        if args.group == "record" and args.action == "discuss":
            result = _discussion(args)
        elif args.group == "codebase":
            result = _codebase(args)
        elif args.group == "capture":
            result = _capture(args)
        elif args.group == "machine":
            result = _machine(args)
        else:
            result = _do(args, connect(args.scope))
    except MantleError as error:
        print(f"mantle: {error}", file=sys.stderr)
        return 1
    if args.group == "report" and args.action == "generate" and args.text:
        if not isinstance(result.get("body"), str):
            print("mantle: Invalid weekly report response", file=sys.stderr)
            return 1
        sys.stdout.write(result["body"])
        return 0
    if args.group == "docs" and not args.json and isinstance(result, list):
        sys.stdout.write(_onboarding_text(result))
        return 0
    if args.group == "export" and args.text:
        for warning in result["warnings"]:
            print(f"mantle: {warning}", file=sys.stderr)
        sys.stdout.write(result["text"])
        return 0
    if args.group == "document" and isinstance(result, str):
        sys.stdout.write(result)
        return 0
    if isinstance(result, int) and not isinstance(result, bool):
        return result
    print(json.dumps(result, indent=2, ensure_ascii=False, default=str))
    return 0

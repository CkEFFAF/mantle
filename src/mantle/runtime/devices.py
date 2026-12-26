"""Bot tools that work on the owner's devices, behind folder grants and approvals."""

import base64
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from datetime import timedelta
from typing import cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import Clock, IdSource, JsonObject
from mantle.substrate.agents_protocol import AgentMissing, AgentStore
from mantle.substrate.background_protocol import (
    MAX_LABEL,
    BackgroundCommand,
    BackgroundMissing,
    BackgroundStore,
)
from mantle.substrate.device_access_protocol import (
    OP_CLASSES,
    AccessNotFound,
    ApprovalDraft,
    ApprovalUse,
    DeviceAccessStore,
    InvalidPath,
    normal_path,
    operation_fingerprint,
)
from mantle.substrate.device_notes_protocol import DeviceNoteStore

from .agent_meter import invoke_agent, launch_description, launch_scope, select_adapter
from .background import (
    BACKGROUND,
    BACKGROUND_SDK,
    PATIENCE,
    PATIENCE_S,
    STARTED,
    build_job_tool,
)
from .device_notes import Facts, allowed, build_note_tools, find_device
from .epochs import epochs_of, gpus_of, log_of, place, workdir
from .experiment_record import (
    EXPERIMENT_SCHEMA,
    SAY_WHICH,
    Recorded,
    Recorder,
    Started,
    code_of,
    plan_of,
)
from .file_changes import changed_file, changed_files
from .protocol import DeviceBridge as DeviceBridge
from .protocol import DeviceOffline as DeviceOffline
from .protocol import DeviceView as DeviceView
from .protocol import InvokeOutcome as InvokeOutcome
from .protocol import LogSink as LogSink
from .sdk_access import build_sdk_tool
from .tool_permissions import ADMIN_OFF, Check, ToolPermissions
from .tools import Tool, ToolContext, ToolError, ToolResult
from .transfer import CheckedBridge, TransferFailed, copy_path

MAX_TEXT = 32_000
ADMIN = "admin.v1"
"""A client that can run a command as administrator, and keep the others from becoming one."""
WHOLE_CHUNK, MAX_WHOLE = 512 * 1024, 4 * 1024 * 1024
"""How much one request gets from a device, and how long a file may be to be read in one go."""


LOAD_METRICS = (
    "Metrics and events reach Mantle when the script logs them with mantle_sdk"
    "{ready}. research.read run:{run} shows all it logged, during the run too. A script that does not can still be loaded once it is over, from a file it wrote, on "
    "the same device: mantle device sdk import FILE --run {run} --step epoch (JSON lines, a JSON "
    "list, CSV or trainer_state.json; --step is the field that counts)."
)
READY = (
    ", which it finds without any setup. When its command clears PYTHONPATH, put the SDK into that "
    "Python once: mantle device sdk install --python PATH"
)
OLD_CLIENT = "; the Mantle client on this device must be updated before that works without a token"


def told(made: Recorded | None, ready: bool) -> str:
    if made is None:
        return ""
    return (
        f" Its record is {made.ref}, run {made.run_id}."
        + "".join(f" Missing: {note}." for note in made.notes)
        + " "
        + LOAD_METRICS.format(run=made.run_id, ready=READY if ready else OLD_CLIENT)
    )


def describe(op: str, args: Mapping[str, JsonValue]) -> str:
    if op == "shell.exec":
        how = "run as administrator" if args.get("admin") is True else "run"
        if args.get("background") is True:
            how += " in the background"
        return f"{how} `{args.get('command')}` in {args.get('cwd')}"
    if op == "files.write":
        return f"write {args.get('path')}"
    if op == "agent.run":
        return f"run the {args.get('agent')} agent in {args.get('cwd')}"
    return f"read {args.get('path')}"


def build_device_tools(
    *,
    bridge: DeviceBridge,
    access: DeviceAccessStore,
    clock: Clock,
    ids: IdSource,
    permissions: ToolPermissions | None = None,
    ledger: AgentStore | None = None,
    before_effect: Callable[[ToolContext, UUID, str], Awaitable[None]] | None = None,
    notes: DeviceNoteStore | None = None,
    facts: Facts | None = None,
    background: BackgroundStore | None = None,
    recorder: Recorder | None = None,
) -> list[Tool]:
    async def find(call: ToolContext, raw: JsonValue) -> DeviceView:
        return await find_device(bridge, call, raw)

    async def ask(
        call: ToolContext,
        device: DeviceView,
        op: str,
        path: str,
        args: dict[str, JsonValue],
        context: str = "",
        check: Check | None = None,
    ) -> ToolResult:
        description = f"{describe(op, args)} on {device.name}{context}"
        if len(description) > 1000:
            raise ToolError("Shorten the operation description before asking for approval")
        try:
            approval = await access.request(
                call.tenant,
                ApprovalDraft(
                    ids(),
                    device.id,
                    call.bot.id,
                    op,
                    path,
                    call.task.id,
                    call.run.id,
                    {
                        "fingerprint": check.use.fingerprint
                        if check
                        else operation_fingerprint(args),
                        "description": description,
                        "device_name": device.name,
                        "lease_epoch": call.run.lease_epoch,
                    },
                    check.review if check else None,
                    call.invocation if check else None,
                ),
                clock.now(),
            )
        except AccessNotFound:
            raise ToolError("No such device") from None
        question = f"May {call.bot.name} {description}?"
        return ToolResult(
            "Waiting for the owner's approval. When it is given, call the tool again.",
            question=question,
            wait_on="approval",
            approval_id=approval.id,
            trust="untrusted",
            references=(f"device:{device.id}",),
        )

    def offline(device: DeviceView) -> ToolError:
        return ToolError(
            f"{device.name} is offline", trust="untrusted", references=(f"device:{device.id}",)
        )

    def checked(raw: JsonValue) -> str:
        try:
            return normal_path(str(raw or ""))
        except InvalidPath as error:
            raise ToolError(str(error)) from None

    async def gated(
        call: ToolContext,
        device: DeviceView,
        op: str,
        path_arg: str,
        args: dict[str, JsonValue],
        timeout_s: float,
        prepare: Callable[[str, str], Awaitable[dict[str, JsonValue]]] | None = None,
    ) -> ToolResult | InvokeOutcome:
        """Invoke when a grant covers the call; otherwise ask the owner to approve it.
        ``prepare`` gets the path and its granted root once nothing stands in the way, and adds
        what only the device needs."""
        path = checked(args.get(path_arg))
        args = {**args, path_arg: path}
        op_class = OP_CLASSES[op]
        if not device.online:
            raise offline(device)
        adapter = None
        if op == "agent.run":
            try:
                adapter = await select_adapter(
                    ledger, call.tenant, device, str(args["agent"]), policy=permissions is not None
                )
            except AgentMissing:
                raise ToolError("Refresh agent inventory and check the policy settings") from None
            args.update(launch_scope(adapter))
            if permissions and permissions.admin(call, device.id) == "allow":
                args["admin"] = True
        suffix = launch_description(adapter)
        check = (
            await permissions.device(
                call, device.id, op, args, f"{describe(op, args)} on {device.name}{suffix}"
            )
            if permissions
            else None
        )
        root = await access.use(
            call.tenant,
            device.id,
            op_class,
            path,
            call.bot.id,
            check.use if check else ApprovalUse(call.task.id, op, operation_fingerprint(args)),
        )
        if root is None and op == "files.read" and not (check and check.use.explicit):
            root = await under_agent(call, device, path)
        if root is None:
            return await ask(call, device, op, path, args, context=suffix, check=check)
        if before_effect and op in ("shell.exec", "files.write"):
            await before_effect(call, device.id, op)
        try:
            if op == "agent.run":
                try:
                    return await invoke_agent(
                        ledger,
                        adapter,
                        call.tenant,
                        device,
                        bridge,
                        {**args, "allowed_root": root},
                        call.run,
                        clock,
                        ids,
                        timeout_s=timeout_s,
                        fence=bool(permissions and call.run.lease_expires_at),
                    )
                except AgentMissing:
                    raise ToolError("Agent session is no longer active") from None
            if prepare is not None:
                args = {**args, **await prepare(path, root)}
            if args.get("whole"):
                return await whole(call, device, path, root, timeout_s)
            outcome = await bridge.invoke(
                call.tenant,
                device.id,
                op,
                {**args, "allowed_root": root},
                run_id=call.run.id,
                lease_epoch=call.run.lease_epoch
                if permissions and call.run.lease_expires_at
                else None,
                timeout_s=timeout_s,
            )
        except DeviceOffline:
            raise offline(device) from None
        return outcome

    async def under_agent(call: ToolContext, device: DeviceView, path: str) -> str | None:
        """A local agent already reads this folder of its own device, so Mantle may for it too."""
        runtime = call.bot.runtime
        if runtime.get("kind") not in ("acp", "local_agent") or runtime.get("device_id") != str(
            device.id
        ):
            return None
        return await access.use(call.tenant, device.id, "agent", path, call.bot.id, consume=False)

    async def whole(
        call: ToolContext, device: DeviceView, path: str, root: str, timeout_s: float
    ) -> InvokeOutcome:
        """A file in several requests under one permission. It must not change in between."""
        data, version = b"", None
        while True:
            request: dict[str, JsonValue] = {
                "path": path,
                "offset": len(data),
                "length": WHOLE_CHUNK,
                "allowed_root": root,
                **({"version": version} if version is not None else {}),
            }
            outcome = await bridge.invoke(
                call.tenant,
                device.id,
                "files.read",
                request,
                run_id=call.run.id,
                lease_epoch=call.run.lease_epoch
                if permissions and call.run.lease_expires_at
                else None,
                timeout_s=timeout_s,
            )
            if not outcome.ok:
                return outcome
            part = cast(dict[str, JsonValue], outcome.data)
            piece = base64.b64decode(str(part.get("data", "")))
            data, version = data + piece, part.get("version")
            if part.get("eof") or not piece:
                return replace(
                    outcome,
                    data={"data": base64.b64encode(data).decode("ascii"), "eof": True, "offset": 0},
                )
            if len(data) >= MAX_WHOLE:
                raise ToolError(
                    f"The file is longer than {MAX_WHOLE // 1024**2} MB. Cite a smaller one, such "
                    "as the summary computed from it."
                )

    def failed(outcome: InvokeOutcome) -> ToolError:
        return ToolError(
            f"The device refused: {outcome.error or outcome.error_code}", trust="untrusted"
        )

    def administrator(call: ToolContext, device: DeviceView) -> str:
        if permissions is None or ADMIN not in device.features:
            return ""
        return {
            "allow": "; administrator: allowed, pass admin=true to device.run",
            "ask": "; administrator: pass admin=true to device.run and the owner is asked",
            "deny": "; administrator: not allowed by the owner",
        }[permissions.admin(call, device.id)]

    async def list_devices(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        found = allowed(call.bot, list(await bridge.devices(call.tenant)))
        noted = await notes.counts(call.tenant) if notes else {}
        about = await facts(call.tenant) if facts else {}
        lines = [
            f"- {d.name} ({d.id}) {'online' if d.online else 'offline'}"
            + ("; preferred, use it unless told otherwise" if d.id == call.bot.home_device else "")
            + (f"; can: {', '.join(sorted(d.features))}" if d.features else "")
            + administrator(call, d)
            + (f"\n  {about[d.id]}" if about.get(d.id) else "")
            + (f"\n  {noted[d.id]} notes: read them with device.notes" if d.id in noted else "")
            for d in found
        ]
        return ToolResult(
            "\n".join(lines) or "No devices are enrolled.",
            trust="untrusted" if found else "internal",
            references=tuple(f"device:{device.id}" for device in found),
        )

    async def list_files(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        device = await find(call, args["device"])
        outcome = await gated(call, device, "files.list", "path", {"path": args["path"]}, 30)
        if isinstance(outcome, ToolResult):
            return outcome
        if not outcome.ok:
            raise failed(outcome)
        data = cast(dict[str, JsonValue], outcome.data)
        entries = cast(list[dict[str, JsonValue]], data.get("entries", []))
        lines = [f"{e['kind']}\t{e['size']}\t{e['name']}" for e in entries]
        return ToolResult(
            "\n".join(lines) or "(empty)", trust="untrusted", references=(f"device:{device.id}",)
        )

    async def read_file(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        device = await find(call, args["device"])
        request: dict[str, JsonValue] = {
            "path": args["path"],
            "offset": args.get("offset", 0),
            "length": MAX_TEXT,
        }
        if args.get("whole"):
            # Asked for by ``research.cite`` only: the schema below does not have it.
            request = {"path": args["path"], "whole": True}
        outcome = await gated(call, device, "files.read", "path", request, 60)
        if isinstance(outcome, ToolResult):
            return outcome
        if not outcome.ok:
            raise failed(outcome)
        data = cast(dict[str, JsonValue], outcome.data)
        text = base64.b64decode(str(data.get("data", ""))).decode("utf-8", "replace")
        more = (
            ""
            if data.get("eof")
            else f"\n[more from offset {int(cast(int, data['offset'])) + MAX_TEXT}]"
        )
        return ToolResult(text + more, trust="untrusted", references=(f"device:{device.id}",))

    async def write_file(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        device = await find(call, args["device"])
        content = str(args["content"]).encode("utf-8")
        request: dict[str, JsonValue] = {
            "path": args["path"],
            "data": base64.b64encode(content).decode("ascii"),
            "mode": args.get("mode", "create"),
            "diff": True,
        }
        outcome = await gated(call, device, "files.write", "path", request, 60)
        if isinstance(outcome, ToolResult):
            return outcome
        if not outcome.ok:
            raise failed(outcome)
        data = outcome.data if isinstance(outcome.data, dict) else {}
        written: JsonObject = {
            "path": data.get("path") or args["path"],
            "op": "create" if request["mode"] == "create" else "edit",
        }
        # Clients before 0.3.2 say only that the file was written.
        change = changed_file(device.id, data.get("change")) or changed_file(device.id, written)
        return ToolResult(f"Wrote {len(content)} bytes.", files=(change,) if change else ())

    def project_env(call: ToolContext) -> dict[str, JsonValue]:
        """The SDK and its command line then work in this project without being told which."""
        scope = recorder.project(call) if recorder else None
        return {"env": {"MANTLE_SCOPE": scope}} if scope else {}

    async def run(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        device = await find(call, args["device"])
        timeout = float(cast(float, args.get("timeout_s", 600)))
        request: dict[str, JsonValue] = {
            "command": args["command"],
            "cwd": args["cwd"],
            "timeout_s": timeout,
        }
        if args.get("admin") is True:
            if permissions is None:
                raise ToolError(ADMIN_OFF)
            if ADMIN not in device.features:
                raise ToolError(
                    f"The Mantle client on {device.name} must be updated before a bot can be "
                    "administrator there"
                )
            request["admin"] = True
        if args.get("background") is True:
            return await leave_running(call, device, args, request)

        key = ids()
        patient = (
            background is not None
            and call.task.conversation_id is not None
            and PATIENCE in device.features
            and "admin" not in request
            and timeout > PATIENCE_S
        )

        async def prepare(cwd: str, root: str) -> dict[str, JsonValue]:
            waits: dict[str, JsonValue] = {"job_id": str(key), "patience_s": PATIENCE_S}
            return {**project_env(call), **(waits if patient else {})}

        outcome = await gated(call, device, "shell.exec", "cwd", request, timeout + 30, prepare)
        if isinstance(outcome, ToolResult):
            return outcome
        if not outcome.ok:
            raise failed(outcome)
        data = cast(dict[str, JsonValue], outcome.data)
        said = (
            f" after {data.get('duration_s')}s\n--- stdout (tail)\n{data.get('stdout_tail')}"
            f"\n--- stderr (tail)\n{data.get('stderr_tail')}"
        )
        if patient and data.get("background") is True:
            return await goes_on(call, device, args, key, timeout, said)
        summary = (
            f"exit {data.get('exit_code')}" + (" (timed out)" if data.get("timed_out") else "")
        ) + said
        return ToolResult(
            summary,
            ok=data.get("exit_code") == 0,
            trust="untrusted",
            references=(f"device:{device.id}",),
        )

    async def goes_on(
        call: ToolContext,
        device: DeviceView,
        args: Mapping[str, JsonValue],
        key: UUID,
        timeout: float,
        said: str,
    ) -> ToolResult:
        """It outlasted the wait. The device keeps it running, and its end wakes the bot."""
        assert background is not None
        command, cwd = str(args["command"]), str(args["cwd"])
        try:
            await background.start(
                call.tenant,
                BackgroundCommand(
                    key,
                    device.id,
                    call.bot.id,
                    call.task.id,
                    call.task.conversation_id,
                    call.task.scope_id,
                    " ".join(str(args.get("label") or command).split())[:MAX_LABEL],
                    command,
                    cwd,
                    clock.now() - timedelta(seconds=PATIENCE_S),
                    log_path=log_of(command, cwd),
                    epochs=epochs_of(command),
                    gpus=gpus_of(command),
                ),
            )
        except BackgroundMissing:
            raise ToolError("No such device") from None
        return ToolResult(
            f"Still running as {key}, not over yet. {STARTED} It is stopped {timeout:.0f}s after "
            f"it began, as timeout_s says. What it wrote so far,{said}",
            trust="untrusted",
            references=(f"device:{device.id}",),
        )

    async def leave_running(
        call: ToolContext,
        device: DeviceView,
        args: Mapping[str, JsonValue],
        request: dict[str, JsonValue],
    ) -> ToolResult:
        if background is None or call.task.conversation_id is None:
            raise ToolError("A background command needs a chat to wake you in")
        if BACKGROUND not in device.features:
            raise ToolError(
                f"The Mantle client on {device.name} must be updated before it can keep a command "
                "running for you"
            )
        command = str(args["command"])
        label = " ".join(str(args.get("label") or command).split())[:MAX_LABEL]
        minutes = args.get("expected_minutes")
        key = ids()
        scope = recorder.project(call) if recorder else None
        plan = plan_of(args["experiment"]) if args.get("experiment") is not None else None
        if scope is None and plan is not None:
            raise ToolError("Only a research project keeps experiment records")
        if scope is not None and plan is None and args.get("not_experiment") is not True:
            raise ToolError(SAY_WHICH)
        if recorder and scope and plan:
            await recorder.check(call, scope, plan)
        made: Recorded | None = None
        logs = BACKGROUND_SDK in device.features

        async def prepare(cwd: str, root: str) -> dict[str, JsonValue]:
            nonlocal made
            now = clock.now()
            if recorder and scope and plan:

                async def look(argv: list[str], folder: str) -> str | None:
                    return await quietly(call, device, argv, folder, root)

                code = await code_of(look, workdir(command, cwd))
                made = await recorder.record(
                    call,
                    scope,
                    plan,
                    Started(label, command, cwd, device, now, code, gpus_of(command)),
                )
            # On record before the device starts it, so an answer that gets lost loses nothing.
            try:
                await background.start(
                    call.tenant,
                    BackgroundCommand(
                        key,
                        device.id,
                        call.bot.id,
                        call.task.id,
                        call.task.conversation_id,
                        call.task.scope_id,
                        label,
                        command,
                        cwd,
                        now,
                        admin=request.get("admin") is True,
                        expected_s=round(60 * minutes)
                        if isinstance(minutes, int | float) and minutes > 0
                        else None,
                        variant_id=made.variant_id if made else None,
                        run_id=made.run_id if made else None,
                        log_path=place(workdir(command, cwd), plan.log)
                        if plan and plan.log
                        else log_of(command, cwd),
                        epochs=(plan and plan.epochs) or epochs_of(command),
                        gpus=gpus_of(command),
                        records_open=made is not None and logs,
                    ),
                )
            except BackgroundMissing:
                raise ToolError("No such device") from None
            sent: dict[str, JsonValue] = {"job_id": str(key), **project_env(call)}
            if recorder and scope and made and logs:
                sent["experiment"] = {
                    "run_id": str(made.run_id),
                    "scope": scope,
                    "variant": made.ref,
                    "context": await recorder.context(call, scope, made),
                }
            return sent

        request = {k: v for k, v in request.items() if k != "timeout_s"}
        request["background"] = True
        outcome = await gated(call, device, "shell.exec", "cwd", request, 60, prepare)
        if isinstance(outcome, ToolResult):
            return outcome
        if not outcome.ok:
            if outcome.error_code != "timeout":
                await background.abandon(call.tenant, key)
                if recorder and made:
                    await recorder.drop(call, made.run_id)
            raise failed(outcome)
        return ToolResult(
            f"Started on {device.name} as {key}. {STARTED}{told(made, logs)}",
            references=(f"device:{device.id}",),
        )

    async def quietly(
        call: ToolContext, device: DeviceView, argv: list[str], folder: str, root: str
    ) -> str | None:
        """A short read-only program beside a command that was just allowed there."""
        try:
            outcome = await bridge.invoke(
                call.tenant,
                device.id,
                "shell.exec",
                {"argv": [*argv], "cwd": folder, "timeout_s": 15, "allowed_root": root},
                run_id=call.run.id,
                lease_epoch=call.run.lease_epoch
                if permissions and call.run.lease_expires_at
                else None,
                timeout_s=20,
            )
        except (DeviceOffline, TimeoutError):
            return None
        data = outcome.data
        if not outcome.ok or not isinstance(data, dict) or data.get("exit_code") != 0:
            return None
        return str(data.get("stdout_tail") or "")

    async def run_agent(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        device = await find(call, args["device"])
        request: dict[str, JsonValue] = {
            "agent": args["agent"],
            "cwd": args["cwd"],
            "prompt": args["prompt"],
            "timeout_s": 3600,
        }
        outcome = await gated(call, device, "agent.run", "cwd", request, 3660)
        if isinstance(outcome, ToolResult):
            return outcome
        if not outcome.ok:
            raise failed(outcome)
        data = cast(dict[str, JsonValue], outcome.data)
        return ToolResult(
            f"{data.get('text') or '(no reply)'}\n[stop: {data.get('stop_reason')}, "
            f"tool calls: {data.get('tool_calls')}]",
            trust="untrusted",
            references=(f"device:{device.id}",),
            files=tuple(changed_files(device.id, data.get("files"))),
        )

    async def copy(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        source = await find(call, args["from_device"])
        target = await find(call, args["to_device"])
        source_path = checked(args["from_path"])
        target_path = checked(args["to_path"])
        overwrite = args.get("overwrite") is True
        for device in (source, target):
            if not device.online:
                raise offline(device)

        operation: dict[str, JsonValue] = {
            "from_device": str(source.id),
            "from_path": source_path,
            "to_device": str(target.id),
            "to_path": target_path,
            "overwrite": overwrite,
        }
        needs = (
            (source, "files.read", source_path, f" to {target.name}:{target_path}"),
            (target, "files.write", target_path, f" from {source.name}:{source_path}"),
        )
        checks = (
            {
                op: await permissions.device(
                    call,
                    device.id,
                    op,
                    {**operation, "path": path},
                    f"{describe(op, {'path': path})} on {device.name}{context}",
                )
                for device, op, path, context in needs
            }
            if permissions
            else {}
        )
        # Check both grants before consuming either.
        for device, op, path, context in needs:
            arguments = {**operation, "path": path}
            approval = (
                checks[op].use
                if op in checks
                else ApprovalUse(call.task.id, op, operation_fingerprint(arguments))
            )
            if not await access.use(
                call.tenant, device.id, OP_CLASSES[op], path, call.bot.id, approval, consume=False
            ):
                return await ask(call, device, op, path, arguments, context, checks.get(op))
        roots = []
        for device, op, path, _ in needs:
            approval = (
                checks[op].use
                if op in checks
                else ApprovalUse(
                    call.task.id, op, operation_fingerprint({**operation, "path": path})
                )
            )
            root = await access.use(
                call.tenant, device.id, OP_CLASSES[op], path, call.bot.id, approval
            )
            if root is None:
                raise ToolError("The folder grant changed; try again")
            roots.append(root)
        if before_effect:
            await before_effect(call, target.id, "files.write")
        try:
            copied = await copy_path(
                CheckedBridge(bridge, call.check_run) if call.check_run else bridge,
                call.tenant,
                source=source.id,
                source_path=source_path,
                target=target.id,
                target_path=target_path,
                run_id=call.run.id,
                overwrite=overwrite,
                source_root=roots[0],
                target_root=roots[1],
            )
        except TransferFailed as error:
            raise ToolError(f"The copy failed: {error.message}", trust="untrusted") from None
        except DeviceOffline:
            raise ToolError("A device went offline during the copy") from None
        what = (
            f"{copied.files} files ({copied.bytes} bytes)"
            if copied.folder
            else f"{copied.bytes} bytes"
        )
        placed = changed_file(
            target.id, {"path": copied.path, "op": "edit" if overwrite else "create"}
        )
        checked_note = ", checked against the source" if copied.verified else ""
        return ToolResult(
            f"Copied {what} to {target.name}:{copied.path}{checked_note}.",
            trust="untrusted",
            references=(f"device:{target.id}",),
            files=() if copied.folder or placed is None else (placed,),
        )

    device_arg: dict[str, JsonValue] = {"type": "string", "minLength": 1, "maxLength": 100}
    path_arg: dict[str, JsonValue] = {"type": "string", "minLength": 1, "maxLength": 1024}
    return [
        Tool(
            "devices.list",
            "List the owner's devices, whether they are online and what they can do.",
            {"type": "object", "properties": {}, "additionalProperties": False},
            "read",
            list_devices,
        ),
        Tool(
            "device.ls",
            "List a folder on a device.",
            {
                "type": "object",
                "properties": {"device": device_arg, "path": path_arg},
                "required": ["device", "path"],
                "additionalProperties": False,
            },
            "files.read",
            list_files,
            resolves_device=permissions is not None,
        ),
        Tool(
            "device.read",
            "Read a text file on a device (about 32,000 characters at a time).",
            {
                "type": "object",
                "properties": {
                    "device": device_arg,
                    "path": path_arg,
                    "offset": {"type": "integer", "minimum": 0},
                },
                "required": ["device", "path"],
                "additionalProperties": False,
            },
            "files.read",
            read_file,
            resolves_device=permissions is not None,
        ),
        Tool(
            "device.write",
            "Write a text file on a device; mode create (default), overwrite or append.",
            {
                "type": "object",
                "properties": {
                    "device": device_arg,
                    "path": path_arg,
                    "content": {"type": "string", "maxLength": 400_000},
                    "mode": {"type": "string", "enum": ["create", "overwrite", "append"]},
                },
                "required": ["device", "path", "content"],
                "additionalProperties": False,
            },
            "files.write",
            write_file,
            resolves_device=permissions is not None,
            timeout_s=90,
        ),
        Tool(
            "device.run",
            "Run a shell command in a folder on a device and get its exit code and output tail. "
            "With admin=true all of it runs as root. The owner is asked unless they already decided, "
            "so just try it when something needs it, and only then. sudo inside an ordinary command does not work. Whatever "
            "may take more than a few minutes (training, inference, evaluation, big downloads or "
            "builds) runs with background=true: the call returns at once, the command is not "
            "bound by timeout_s, and you are woken here when it ends. Do not use nohup or & for "
            "that, since nobody is told when such a command ends. A command still running after "
            f"{PATIENCE_S // 60} minutes goes on by itself in the same way, up to its timeout_s.",
            {
                "type": "object",
                "properties": {
                    "device": device_arg,
                    "command": {"type": "string", "minLength": 1, "maxLength": 8000},
                    "cwd": path_arg,
                    "timeout_s": {"type": "number", "minimum": 1, "maximum": 86400},
                    "admin": {"type": "boolean"},
                    "background": {"type": "boolean"},
                    "label": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_LABEL,
                        "description": "With background: what runs, in the user's language",
                    },
                    "expected_minutes": {
                        "type": "number",
                        "minimum": 0.5,
                        "maximum": 43_200,
                        "description": "With background: how long you expect it to take",
                    },
                    **(
                        {
                            "experiment": EXPERIMENT_SCHEMA,
                            "not_experiment": {
                                "type": "boolean",
                                "description": "With background in a research project: this is "
                                "not an experiment, so no record is written",
                            },
                        }
                        if recorder
                        else {}
                    ),
                },
                "required": ["device", "command", "cwd"],
                "additionalProperties": False,
            },
            "device.exec",
            run,
            resolves_device=permissions is not None,
            timeout_s=86_430,
        ),
        Tool(
            "device.copy",
            "Copy a file or folder from one of the user's devices to another (or within one).",
            {
                "type": "object",
                "properties": {
                    "from_device": device_arg,
                    "from_path": path_arg,
                    "to_device": device_arg,
                    "to_path": path_arg,
                    "overwrite": {"type": "boolean"},
                },
                "required": ["from_device", "from_path", "to_device", "to_path"],
                "additionalProperties": False,
            },
            "files.write",
            copy,
            resolves_device=permissions is not None,
            timeout_s=3_600,
        ),
        Tool(
            "device.agent",
            "Ask a coding agent (for example claude or codex) on a device to do a job in a "
            "folder and return its answer.",
            {
                "type": "object",
                "properties": {
                    "device": device_arg,
                    "agent": {"type": "string", "minLength": 1, "maxLength": 32},
                    "cwd": path_arg,
                    "prompt": {"type": "string", "minLength": 1, "maxLength": 50_000},
                },
                "required": ["device", "agent", "cwd", "prompt"],
                "additionalProperties": False,
            },
            "agent",
            run_agent,
            resolves_device=permissions is not None,
            timeout_s=3_700,
        ),
        *((build_sdk_tool(bridge=bridge, permissions=permissions),) if permissions else ()),
        *(
            (build_job_tool(bridge=bridge, store=background, clock=clock, recorder=recorder),)
            if background
            else ()
        ),
        *(
            build_note_tools(bridge=bridge, notes=notes, facts=facts, clock=clock, ids=ids)
            if notes and facts
            else ()
        ),
    ]

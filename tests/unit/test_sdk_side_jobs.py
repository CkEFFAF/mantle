"""``job run``: a script or command on another device, with its output back. The runner is really
started, as the queue worker of the device does it, against a local stand-in for the server."""

import base64
import io
import json
import os
import shlex
import subprocess
import tarfile
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from uuid import UUID

import mantle_sdk as sdk
import mantle_sdk._cli as cli
import mantle_sdk._job as jobs
import mantle_sdk._parts as parts
import pytest
from mantle_sdk._client import Client

SCOPE = f"user:{UUID(int=1)}/domain:research/project:lab"
SSG, TWO, IDEA, ITEM, RUN = (str(UUID(int=n)) for n in (0xA1, 0xB2, 3, 4, 5))


class Server:
    """What the project knows, for the SDK's transport and for the runner."""

    def __init__(self) -> None:
        self.ideas: list[dict] = [{"id": IDEA, "slug": "ops", "tags": ["运维"]}]
        self.variants: list[dict] = []
        self.sent: list[dict] = []
        self.item: dict = {}
        self.group = "queued"
        self.run: dict = {"status": "running", "summary": {}}
        self.online = True
        self.parts: dict[tuple[str, int], dict] = {}

    def __call__(self, method: str, path: str, body: object) -> tuple[int, object]:
        where = path.split("?")[0]
        if where == "/v1/research/queue":
            groups: dict[str, list] = {"running": [], "queued": [], "recent": []}
            if self.item:
                groups[self.group].append(self.item)
            devices = [
                {"device_id": SSG, "name": "SSG3090 GPU", "online": self.online},
                {"device_id": TWO, "name": "3090GPU服务器2", "online": True},
            ]
            return 200, {**groups, "devices": devices}
        if where == "/v1/research/ideas" and method == "GET":
            return 200, self.ideas
        if where == "/v1/research/ideas":
            self.ideas.append({"id": IDEA, "slug": body["slug"], "tags": body["tags"]})
            return 201, self.ideas[-1]
        if where.startswith("/v1/research/ideas/"):
            return 200, {"id": IDEA, "variants": self.variants}
        if where == "/v1/research/variants":
            self.variants.append({"id": str(UUID(int=9)), **body})
            return 201, self.variants[-1]
        if where == "/v1/research/resolve":
            return 200, {"idea_id": IDEA, "variant_id": str(UUID(int=9))}
        if where == "/v1/research/queue/items":
            self.sent.append(body)
            self.item = {"id": ITEM, "state": "queued", "run_id": None, **body}
            return 201, self.item
        if "/parts/" in where:
            way, seq = where.split("/")[-2], int(where.split("/")[-1])
            if method == "POST":
                return 200, self.parts.get((way, seq), {"data": None, "last": False})
            if self.group != "running":
                return 409, {}
            self.parts[way, seq] = body  # type: ignore[assignment]
            return 204, None
        if where.startswith("/v1/experiments/"):
            if method == "PATCH":
                self.run["summary"].update(body["summary"])
            return 200, self.run
        raise AssertionError((method, path))


@pytest.fixture
def server(monkeypatch: pytest.MonkeyPatch) -> Server:
    # Whether the machine that runs the tests has memory to spare is not the question here.
    monkeypatch.setitem(jobs.start.__kwdefaults__, "ram_gb", 0.25)
    monkeypatch.setenv("MANTLE_CONVERSATION_ID", str(UUID(int=7)))
    monkeypatch.setenv("MANTLE_BOT_ID", str(UUID(int=8)))
    return Server()


@pytest.fixture
def device(server: Server, tmp_path: Path) -> Iterator[object]:
    """Starts the submitted item like the worker: split, no shell, variables in the environment."""

    class Handler(BaseHTTPRequestHandler):
        def _pass(self) -> None:
            raw = self.rfile.read(int(self.headers["Content-Length"] or 0))
            assert self.headers["Authorization"] == "Bearer secret"
            status, said = server(self.command, self.path, json.loads(raw) if raw else None)
            reply = b"" if said is None else json.dumps(said).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        do_PATCH = do_PUT = do_POST = _pass

        def log_message(self, *_: object) -> None: ...

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=http.serve_forever, daemon=True).start()

    def start() -> subprocess.Popen[bytes]:
        env = {
            "PATH": os.environ["PATH"],
            "HOME": str(tmp_path),
            "MANTLE_URL": f"http://127.0.0.1:{http.server_port}",
            "MANTLE_TOKEN": "secret",
            "MANTLE_RUN_ID": RUN,
            "MANTLE_QUEUE_ITEM": ITEM,
            **server.sent[-1]["env"],
        }
        server.group = "running"
        server.item.update(state="running", run_id=RUN)
        command = shlex.split(server.sent[-1]["command"])
        return subprocess.Popen(command, env=env, cwd=tmp_path)

    yield start
    http.shutdown()
    http.server_close()


def _client(server: Server) -> Client:
    return sdk.connect(scope=SCOPE, transport=server)


def test_a_job_says_what_it_does_and_asks_for_no_gpu(server: Server) -> None:
    client = _client(server)
    jobs.start(client, "看  geo 日志", ["tail a.log"], device="ssg")
    (body,) = server.sent
    assert (body["mode"], body["gpus"], body["device_id"]) == ("cpu", 0, SSG)
    assert "reply_to" not in body  # Whoever asked waits for it; no bot is woken as well.
    assert [v["title"] for v in server.variants] == ["看 geo 日志"]
    assert len(body["command"]) <= 4000 and all(len(v) <= 512 for v in body["env"].values())
    jobs.start(client, "看 geo 日志", ["tail b.log"], device="服务器2")
    assert len(server.variants) == 1 and server.sent[1]["device_id"] == TWO


def test_the_idea_for_side_jobs_is_made_once(server: Server) -> None:
    server.ideas = []
    jobs.start(_client(server), "看日志", ["ls"], device=SSG)
    jobs.start(_client(server), "看日志", ["ls"], device=SSG)
    assert [i["tags"] for i in server.ideas] == [["运维"]]


@pytest.mark.parametrize(
    ("title", "command", "device", "said"),
    [
        ("看日志", ["ls"], "3090", "Several devices"),
        ("看日志", ["ls"], "laptop", "No device"),
        ("x", ["ls"], "ssg", "what the job does"),
        ("看日志", [], "ssg", "Give a command"),
    ],
)
def test_what_cannot_be_sent(
    server: Server, title: str, command: list[str], device: str, said: str
) -> None:
    with pytest.raises(sdk.MantleError, match=said):
        jobs.start(_client(server), title, command, device=device)
    assert server.sent == [] and server.variants == []


def test_a_silent_device_is_said_at_once(server: Server) -> None:
    server.online = False
    with pytest.raises(sdk.MantleError, match="nothing was sent"):
        jobs.start(_client(server), "看日志", ["ls"], device="ssg")
    assert server.sent == []


def test_a_script_too_long_to_send(server: Server, tmp_path: Path) -> None:
    script = tmp_path / "a.py"
    script.write_text("#" + os.urandom(20_000).hex())
    with pytest.raises(sdk.MantleError, match="too long"):
        jobs.start(_client(server), "分析", [], device="ssg", script=script)


def test_output_and_exit_code_come_back(server: Server, device, capsys) -> None:
    client = _client(server)
    item = jobs.start(client, "看日志", ["echo 你好 | cat; echo oops >&2; exit 3"], device="ssg")
    assert device().wait(20) == 3
    found = jobs.wait(client, item, 5)
    assert (found["state"], found["code"], found["output"]) == ("ended", 3, "你好\noops\n")
    assert jobs.show(found) == 3
    assert capsys.readouterr().out == "你好\noops\n"


def test_a_script_gets_its_arguments_and_long_output_is_cut(
    server: Server, device, tmp_path: Path
) -> None:
    script = tmp_path / "a.py"
    script.write_text("import sys\nfor i in range(20000): print(i, sys.argv[1])\n")
    client = _client(server)
    jobs.start(client, "分析", ["b c"], device="ssg", script=script)
    assert device().wait(20) == 0
    found = jobs.read(client, ITEM)
    assert found["cut"] and found["output"].endswith("19999 b c\n")
    assert len(json.dumps(server.run["summary"])) < 65_536
    assert Path(found["path"]).read_text().startswith("0 b c\n")
    assert Path(found["path"]).stat().st_mode & 0o77 == 0


def test_the_limit_ends_a_job(server: Server, device) -> None:
    client = _client(server)
    jobs.start(client, "看日志", ["echo a; sleep 60"], device="ssg", limit_s=1)
    device().wait(20)
    found = jobs.read(client, ITEM)
    assert (found["state"], found["output"]) == ("limit", "a\n") and jobs.show(found) == 1


def test_stop_ends_a_running_job_and_nothing_else(server: Server, device) -> None:
    client = _client(server)
    jobs.start(client, "看日志", ["sleep 60"], device="ssg", limit_s=50)
    process = device()
    assert jobs.stop(client, ITEM)["state"] == "stopping"
    process.wait(40)
    assert jobs.read(client, ITEM)["state"] == "stopped"
    server.item["env"] = {}  # An experiment.
    with pytest.raises(sdk.MantleError, match="not a side job"):
        jobs.stop(client, ITEM)


def test_waiting_ends_without_ending_the_job(server: Server, capsys) -> None:
    client = _client(server)
    item = jobs.start(client, "看日志", ["ls"], device="ssg")
    now = iter(range(100))
    found = jobs.wait(client, item, 3, sleep=lambda _: None, clock=lambda: next(now))
    assert jobs.show(found) == 75 and ITEM in capsys.readouterr().err
    server.group, server.item["run_id"] = "running", RUN
    server.run["status"] = "crashed"
    assert jobs.wait(client, item, 3)["state"] == "lost"


def test_the_command_line(server: Server, monkeypatch, capsys) -> None:
    monkeypatch.setattr(cli, "connect", lambda _scope: _client(server))
    assert cli.main(["job", "run", "看日志", "--device", "ssg", "--detach", "--", "ls -l"]) == 0
    assert json.loads(capsys.readouterr().out) == {"id": ITEM, "state": "queued"}
    assert cli.main(["job", "list"]) == 0 and cli.main(["job", "devices"]) == 0
    assert cli.main(["job", "run", "看日志", "--device", "nowhere", "--", "ls"]) == 1


def test_a_job_that_takes_more_memory_than_it_said_is_ended(
    server: Server, device, tmp_path: Path
) -> None:
    script = tmp_path / "a.py"
    script.write_text("import time\nx = bytearray(400 * 2**20)\nprint(len(x))\ntime.sleep(30)\n")
    client = _client(server)
    jobs.start(client, "分析", [], device="ssg", script=script, ram_gb=0.25)
    assert server.sent[0]["ram_gb"] == 0.25
    device().wait(25)
    found = jobs.read(client, ITEM)
    assert found["state"] == "memory" and jobs.show(found) == 1


def test_a_job_waits_for_memory_and_can_be_stopped_meanwhile(server: Server, device) -> None:
    client = _client(server)
    jobs.start(client, "分析", ["echo ran"], device="ssg", ram_gb=1000)
    server.run["summary"]["_job_stop"] = True
    device().wait(20)
    found = jobs.read(client, ITEM)
    assert found["state"] == "stopped" and "too little free memory" in found["output"]
    assert "ran" not in found["output"]


def _starts(server: Server, device, monkeypatch: pytest.MonkeyPatch) -> None:
    """The worker takes the item as soon as it is there."""
    real = jobs.start

    def start(*args, **more):
        item = dict(real(*args, **more))
        process = device()
        threading.Thread(target=process.wait, daemon=True).start()
        return item

    monkeypatch.setattr(jobs, "start", start)
    monkeypatch.setattr(jobs, "POLL_S", 0.1)


def test_files_go_to_the_device_and_come_back(
    server: Server, device, tmp_path: Path, monkeypatch
) -> None:
    _starts(server, device, monkeypatch)
    here, there, back = tmp_path / "here", tmp_path / "there", tmp_path / "back"
    (here / "sub").mkdir(parents=True)
    big = os.urandom(2_500_000)
    (here / "sub" / "图.npz").write_bytes(big)
    (here / "run.sh").write_text("echo hi\n")
    (here / "run.sh").chmod(0o755)
    client, files = _client(server), [str(here / "sub"), str(here / "run.sh")]
    sent = jobs.put(client, files, device="ssg", to=str(there))
    assert (sent["state"], sent["code"]) == ("ended", 0)
    assert (there / "sub" / "图.npz").read_bytes() == big and os.access(there / "run.sh", os.X_OK)

    server.parts, server.run = {}, {"status": "running", "summary": {}}
    again = jobs.put(client, files, device="ssg", to=str(there))
    assert again["code"] == 1 and "already there" in again["output"]

    server.parts, server.run = {}, {"status": "running", "summary": {}}
    got = jobs.get(client, [str(there / "sub" / "*.npz")], device="ssg", to=str(back))
    assert got["code"] == 0 and (back / "图.npz").read_bytes() == big


def test_a_missing_file_is_said(server: Server, device, tmp_path: Path, monkeypatch) -> None:
    _starts(server, device, monkeypatch)
    client = _client(server)
    with pytest.raises(sdk.MantleError, match="no such file"):
        jobs.put(client, [str(tmp_path / "none")], device="ssg", to="x")
    assert server.sent == []
    found = jobs.get(client, ["none*"], device="ssg", to=str(tmp_path))
    assert found["code"] == 1 and "no such file: none*" in found["output"]


def _archive(name: str, kind: bytes = tarfile.REGTYPE, link: str = "") -> io.BytesIO:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w:gz") as tar:
        info = tarfile.TarInfo(name)
        info.type, info.linkname = kind, link
        tar.addfile(info)
    raw.seek(0)
    return raw


def test_an_archive_cannot_reach_outside_its_folder(tmp_path: Path) -> None:
    folder = tmp_path / "in"
    folder.mkdir()
    (folder / "out").symlink_to(tmp_path)
    for bad in (
        _archive("../a"),
        _archive("/tmp/a"),
        _archive("b/../../a"),
        _archive("out/a"),
        _archive("a", tarfile.SYMTYPE, "/etc/passwd"),
        _archive("a", tarfile.LNKTYPE, "b"),
    ):
        with pytest.raises(parts.TransferError):
            parts.unpack(bad, str(folder), True)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["in"]


def test_damaged_files_are_not_written() -> None:
    sent: dict[int, dict] = {}

    def call(method: str, seq: int, body: object) -> tuple[int, object]:
        if method == "PUT":
            sent[seq] = body  # type: ignore[assignment]
            return 204, None
        return 200, sent.get(seq, {"data": None})

    parts.send(call, io.BytesIO(b"x" * 100))
    out = io.BytesIO()
    parts.receive(call, out)
    assert out.read() == b"x" * 100
    sent[0]["data"] = base64.b64encode(b"y" * 100).decode()
    with pytest.raises(parts.TransferError, match="damaged"):
        parts.receive(call, io.BytesIO())

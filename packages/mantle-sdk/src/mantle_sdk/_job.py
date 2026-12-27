"""Side jobs: read a log, run an analysis, look at files on another device, and get the output back.

They are no experiments. Each one says what it does, runs on no GPU, is listed under 后台任务 in the
queue panel, ends by itself after a time limit, and returns its output to whoever asked.

The queue worker of the device starts a small runner (``_RUNNER``), sent along with the item, so an
older client on that device is enough. Output and exit code are kept in the summary of the run.
"""

from __future__ import annotations

import base64
import hashlib
import json
import shlex
import sys
import tarfile
import tempfile
import time
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import _parts
from ._client import Client
from ._run import MantleError

TAG = "运维"
KEY = "_job"
_CHUNK, _CHUNKS = 500, 28  # An item carries 32 variables of 512 characters.
POLL_S = 3.0

# Runs on the device with its python3 (3.6 or later) and nothing else. It reads the job, sends the
# tail of the output while it runs, and stops the command at the limit or when asked to.
_RUNNER = r"""
import base64,json,os,signal,subprocess,sys,tempfile,threading,time,urllib.request,zlib
E=os.environ
J=json.loads(zlib.decompress(base64.b64decode("".join(E.pop("MANTLE_JOB_%d"%i) for i in range(int(E.pop("MANTLE_JOB_N")))))).decode())
KEEP=36000
home=os.path.join(os.path.expanduser("~"),".cache","mantle-jobs")
os.makedirs(home,mode=0o700,exist_ok=True)
for f in os.listdir(home):
    p=os.path.join(home,f)
    if os.path.isfile(p) and time.time()-os.path.getmtime(p)>7*86400: os.remove(p)
path=os.path.join(home,E["MANTLE_RUN_ID"]+".log")
def tail():
    size=os.path.getsize(path)
    with open(path,"rb") as f:
        f.seek(max(0,size-KEEP)); raw=f.read()
    text=raw.decode("utf-8","replace").replace("\0","")
    while len(json.dumps(text,ensure_ascii=False).encode("utf-8"))>48000: text=text[len(text)//8+1:]
    return text,size
def send(**more):
    text,size=tail()
    body={"summary":{"_job":dict(output=text,bytes=size,cut=len(text.encode("utf-8"))<size,path=path,**more)}}
    q=urllib.request.Request(E["MANTLE_URL"].rstrip("/")+"/v1/experiments/"+E["MANTLE_RUN_ID"],json.dumps(body).encode(),{"Authorization":"Bearer "+E["MANTLE_TOKEN"],"Content-Type":"application/json"},method="PATCH")
    return json.loads(urllib.request.urlopen(q,timeout=30).read().decode())
script=None
cmd=J["cmd"]
if J.get("script") is not None:
    fd,script=tempfile.mkstemp(suffix=J["suffix"]); os.write(fd,J["script"].encode("utf-8")); os.close(fd)
    cmd=[script if c=="{script}" else c for c in cmd]
why="ended"; code=127; need=J["ram"]*2**20
def short():
    try: m={x.split(":")[0]:int(x.split()[1]) for x in open("/proc/meminfo")}; return m["MemAvailable"]<need+min(2*2**20,m["MemTotal"]/16)
    except Exception: return False
def used():
    kb=0
    for p in os.listdir("/proc") if os.path.isdir("/proc") else ():
        if not p.isdigit(): continue
        try:
            if os.getsid(int(p))!=child.pid: continue
            try: kb+=next(int(x.split()[1]) for x in open("/proc/%s/smaps_rollup"%p) if x.startswith("Pss:"))
            except Exception: kb+=int(open("/proc/%s/statm"%p).read().split()[1])*4
        except Exception: pass
    return kb
with open(path,"wb") as out:
    os.chmod(path,0o600)
    # Some stays free for what already runs, at most 2 GB. If the machine runs out anyway, this goes first.
    child=None; until=time.time()+J.get("patience",600); told=False
    while short() and time.time()<until:
        if not told:
            told=True; out.write(b"waiting: too little free memory on this device\n"); out.flush()
        try:
            if send(state="running")["summary"].get("_job_stop"): why="stopped"; cmd=None; break
        except Exception: pass
        time.sleep(5)
    if cmd and short(): why="busy"; cmd=None
    try:
        with open("/proc/self/oom_score_adj","w") as f: f.write("1000")
    except OSError: pass
    if cmd:
      try: child=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=out,stderr=subprocess.STDOUT,start_new_session=True,env=dict(E,PYTHONUNBUFFERED="1"))
      except OSError as e: out.write(("cannot start: %s\n"%e).encode())
def end(sig):
    try: os.killpg(child.pid,sig)
    except OSError: pass
def leave(*_):
    global why
    why="stopped"; end(signal.SIGTERM)
if child:
    signal.signal(signal.SIGTERM,leave)
    began=last=time.time(); seen=-1; asked=None
    while child.poll() is None:
        time.sleep(0.5); now=time.time()
        if asked is None and why=="ended" and now-began>J["limit"]: why="limit"; end(signal.SIGTERM)
        if why=="ended" and used()>need: why="memory"; end(signal.SIGKILL)
        if why!="ended":
            asked=asked or now
            if now-asked>10: end(signal.SIGKILL)
        size=os.path.getsize(path)
        if now-last>(5 if size!=seen else 15):
            last,seen=now,size
            try:
                if send(state="running")["summary"].get("_job_stop") and why=="ended": leave()
            except Exception: pass
    code=child.returncode
if script: os.remove(script)
for wait in (0,2,5,15,30):
    time.sleep(wait)
    try: send(state=why,code=code); break
    except Exception as e: print("could not send the output:",type(e).__name__,flush=True)
sys.exit(code if 0<=code<256 else 1)
"""


def _pack(job: dict[str, Any]) -> dict[str, str]:
    raw = zlib.compress(json.dumps(job, ensure_ascii=False).encode("utf-8"), 9)
    text = base64.b64encode(raw).decode("ascii")
    parts = [text[i : i + _CHUNK] for i in range(0, len(text), _CHUNK)]
    if len(parts) > _CHUNKS:
        raise MantleError(
            "The script is too long to send (about 10 kB compressed). Save it on the device first"
        )
    return {"MANTLE_JOB_N": str(len(parts)), **{f"MANTLE_JOB_{i}": p for i, p in enumerate(parts)}}


def _boot() -> str:
    code = base64.b64encode(zlib.compress(_RUNNER.encode("utf-8"), 9)).decode("ascii")
    return "python3 -c " + shlex.quote(
        f'import base64,zlib;exec(zlib.decompress(base64.b64decode("{code}")).decode())'
    )


def _devices(client: Client) -> list[dict[str, Any]]:
    return [d for d in client.queue().get("devices", []) if isinstance(d, dict)]


def _device(client: Client, said: str) -> dict[str, Any]:
    """By id, the end of an id, or a part of the name."""
    rows = _devices(client)
    want = said.strip().casefold()
    exact = [d for d in rows if want in (d["device_id"], str(d.get("name") or "").casefold())]
    found = exact or [
        d
        for d in rows
        if want and (d["device_id"].endswith(want) or want in str(d.get("name") or "").casefold())
    ]
    if len(found) == 1:
        return found[0]
    known = ", ".join(f"{d.get('name') or '?'} ({d['device_id'][-6:]})" for d in rows) or "none"
    raise MantleError(
        f"{'Several devices match' if found else 'No device matches'} {said!r}. "
        f"Devices with a queue worker: {known}"
    )


def _place(client: Client, title: str) -> str:
    """The variant that stands for this title, under the project's idea for side jobs."""
    idea = next((i for i in client.ideas() if TAG in i.get("tags", [])), None)
    if idea is None:
        idea = client.idea_create(
            "side-jobs", "后台任务", origin="读日志、离线分析等，不是实验。", tags=[TAG]
        )
    slug = "job-" + hashlib.sha256(title.encode("utf-8")).hexdigest()[:10]
    ref = f"{idea['slug']}/{slug}"
    if any(v.get("slug") == slug for v in client.idea(idea["id"]).get("variants", [])):
        return ref
    try:
        client.variant_derive(idea["slug"], slug, title)
    except MantleError:
        # Another session may have made the same one a moment ago.
        if not client.resolve(ref).get("variant_id"):
            raise
    return ref


def start(
    client: Client,
    title: str,
    command: list[str],
    *,
    device: str,
    workdir: str = "~",
    script: Path | None = None,
    python: str = "python3",
    limit_s: int = 1800,
    ram_gb: float = 2,
) -> dict[str, Any]:
    title = " ".join(title.split())
    if not 2 <= len(title) <= 80:
        raise MantleError("Say in 2 to 80 characters what the job does")
    if not 1 <= limit_s <= 86400:
        raise MantleError("The limit is at most 1d")
    if not command and script is None:
        raise MantleError("Give a command after --, or --script FILE")
    if not 0.25 <= ram_gb <= 1024:
        raise MantleError("Memory is between 0.25 and 1024 GB")
    job: dict[str, Any] = {"cmd": command, "limit": limit_s, "ram": ram_gb}
    if script is not None:
        try:
            job["script"] = script.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            raise MantleError(f"Cannot read {script}") from None
        job["suffix"] = script.suffix[:10]
        first = ["bash"] if script.suffix == ".sh" else [python]
        job["cmd"] = [*first, "{script}", *command]
    elif len(command) == 1:
        job["cmd"] = ["bash", "-c", command[0]]  # One quoted string is a line of shell.
    env = _pack(job)
    place = _device(client, device)
    if not place["online"]:
        raise MantleError(f"{place.get('name') or device} is not taking work now; nothing was sent")
    return client.queue_submit(
        _place(client, title),
        _boot(),
        workdir,
        mode="cpu",
        gpus=0,
        ram_gb=ram_gb,
        device_id=place["device_id"],
        estimated_seconds=None,
        env=env,
        report=False,
    )


def _find(client: Client, item_id: str) -> dict[str, Any] | None:
    queue = client.queue()
    for group in ("running", "queued", "recent"):
        for item in queue.get(group, []):
            if item["id"] == item_id:
                return dict(item)
    return None


def _run(client: Client, run_id: str) -> tuple[dict[str, Any], bool]:
    """What the job said, and whether the run is over."""
    row = client._object("GET", f"/v1/experiments/{run_id}")
    said = row.get("summary", {}).get(KEY)
    return (said if isinstance(said, dict) else {}), row.get("status") != "running"


def result(item: dict[str, Any], said: dict[str, Any], over: bool) -> dict[str, Any]:
    state = said.get("state") or ("lost" if over else item.get("state", "running"))
    if over and state == "running":
        state = "lost"  # The run ended and its runner never said so.
    return {
        "id": item["id"],
        "run_id": item.get("run_id"),
        "state": state,
        "code": said.get("code"),
        "output": said.get("output", ""),
        "cut": bool(said.get("cut")),
        "path": said.get("path"),
        "note": item.get("note") or item.get("waiting") or "",
    }


def read(client: Client, item_id: str) -> dict[str, Any]:
    item = _find(client, item_id)
    if item is None:
        # Older than the queue remembers: a run id is enough.
        said, over = _run(client, item_id)
        return result({"id": item_id, "run_id": item_id}, said, over)
    if not item.get("run_id"):
        return result(item, {}, False)
    said, over = _run(client, item["run_id"])
    return result(item, said, over)


def wait(
    client: Client,
    item: dict[str, Any],
    seconds: float,
    *,
    say: Callable[[str], None] = lambda _: None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Until the job is over or ``seconds`` passed. It goes on when the wait ends."""
    until, now, told = clock() + seconds, item, ""
    while True:
        if not now.get("run_id"):
            now = _find(client, item["id"]) or now
            why = str(now.get("waiting") or "")
            if why and why not in ("soon", told):
                told = why
                say(f"waiting: {why}")
            if now.get("state") in ("cancelled", "failed_to_start"):
                return result(now, {}, False)
        if now.get("run_id"):
            said, over = _run(client, now["run_id"])
            if over or said.get("state") not in (None, "running"):
                return result(now, said, over)
        if clock() >= until:
            return result(now, said if now.get("run_id") else {}, False)
        sleep(POLL_S)


def stop(client: Client, item_id: str) -> dict[str, Any]:
    item = _find(client, item_id)
    if item is None:
        raise MantleError("No such job in the queue")
    if item["state"] == "queued":
        client.queue_cancel(item_id)
        return {"id": item_id, "state": "cancelled"}
    if item["state"] not in ("running", "dispatching") or not item.get("run_id"):
        raise MantleError("The job is not running")
    if "MANTLE_JOB_N" not in item.get("env", {}):
        raise MantleError("This is not a side job; experiments are stopped in Mantle")
    client._object("PATCH", f"/v1/experiments/{item['run_id']}", {"summary": {"_job_stop": True}})
    return {"id": item_id, "state": "stopping"}


def listing(client: Client) -> list[dict[str, Any]]:
    queue = client.queue()
    names = {d["device_id"]: d.get("name") for d in queue.get("devices", [])}
    online = {d["device_id"]: d["online"] for d in queue.get("devices", [])}
    titles: dict[str, str] = {}
    for idea in client.ideas():
        if TAG in idea.get("tags", []):
            for v in client.idea(idea["id"]).get("variants", []):
                titles[v["id"]] = v["title"]
    return [
        {
            "id": i["id"],
            "title": titles[i["variant_id"]],
            "device": names.get(i["device_id"]) or i["device_id"],
            "state": "silent"
            if i["state"] == "running" and not online.get(i["device_id"], True)
            else i.get("outcome") or i["state"],
            "started_at": i.get("started_at"),
        }
        for group in ("running", "queued", "recent")
        for i in queue.get(group, [])
        if i["variant_id"] in titles
    ]


def _transfer(client: Client, item: dict[str, Any], way: str) -> tuple[Any, Callable[[], bool]]:
    """How to pass parts for this job, and whether it is still waiting for its turn."""

    def call(method: str, seq: int, body: Any) -> tuple[int, Any]:
        path = f"/v1/research/queue/items/{item['id']}/parts/{way}/{seq}"
        return client._send(method, path, body)

    seen = {"at": 0.0, "waits": True}

    def waits() -> bool:
        if time.monotonic() - seen["at"] < POLL_S:
            return bool(seen["waits"])
        now = _find(client, item["id"]) or {}
        seen["at"], seen["waits"] = time.monotonic(), now.get("state") in ("queued", "dispatching")
        if now.get("state") not in ("queued", "dispatching", "running"):
            raise _parts.TransferError("the job on the device ended early")
        return bool(seen["waits"])

    return call, waits


def put(
    client: Client, files: list[str], *, device: str, to: str, force: bool = False
) -> dict[str, Any]:
    """Files or folders from here into a folder on the device."""
    with tempfile.TemporaryFile() as archive:
        try:
            _parts.pack(files, archive)
        except (_parts.TransferError, OSError) as error:
            raise MantleError(str(error)) from None
        item = start(
            client,
            "传文件到设备",
            ["receive", *(["--force"] if force else []), to],
            device=device,
            script=Path(_parts.__file__),
            limit_s=3600,
            ram_gb=0.5,
        )
        call, waits = _transfer(client, item, "to-device")
        try:
            _parts.send(call, archive, waits)
        except _parts.TransferError as error:
            return _why(client, item, error)
    return wait(client, item, 300)


def get(
    client: Client,
    files: list[str],
    *,
    device: str,
    to: str,
    workdir: str = "~",
    force: bool = False,
) -> dict[str, Any]:
    """Files, folders or patterns from the device into a folder here."""
    item = start(
        client,
        "从设备取文件",
        ["send", *files],
        device=device,
        workdir=workdir,
        script=Path(_parts.__file__),
        limit_s=3600,
        ram_gb=0.5,
    )
    call, waits = _transfer(client, item, "from-device")
    with tempfile.TemporaryFile() as archive:
        try:
            _parts.receive(call, archive, waits)
        except _parts.TransferError as error:
            return _why(client, item, error)
        try:
            made = _parts.unpack(archive, to, force)
        except (_parts.TransferError, OSError, tarfile.TarError) as error:
            raise MantleError(str(error)) from None
    return {**result(item, {"state": "ended", "code": 0}, True), "output": "\n".join(made)}


def _why(client: Client, item: dict[str, Any], error: Exception) -> dict[str, Any]:
    """What the device said about it, if it said anything."""
    said = wait(client, item, 15)
    if said["output"] or said["state"] not in ("ended", "running"):
        return said if said["code"] != 0 else {**said, "code": 1}
    raise MantleError(str(error))


def show(found: dict[str, Any]) -> int:
    """Output on stdout, everything else on stderr. The exit code is the job's own."""
    text = found["output"]
    if text:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")
        sys.stdout.flush()

    def note(line: str) -> None:
        print(f"mantle: {line}", file=sys.stderr)

    if found["cut"]:
        note(f"only the end is shown; all of it is on the device in {found['path']}")
    state, code = found["state"], found["code"]
    if state == "ended":
        if code:
            note(f"exit code {code}")
        return code if isinstance(code, int) and 0 <= code < 256 else 1
    more = f" ({found['note']})" if found["note"] else ""
    if state in ("running", "queued", "dispatching"):
        note(f"still {state}{more}. Read it later: mantle device sdk job read {found['id']}")
        return 75  # EX_TEMPFAIL: not an answer yet.
    said = {
        "limit": "stopped at its time limit (--limit)",
        "memory": "ended because it used more memory than it said (--ram)",
        "busy": "not started: the device had too little free memory for 10 minutes",
        "lost": "the device stopped answering or the process is gone",
        "failed_to_start": "could not start",
    }
    note(said.get(state, state) + more)
    return 1

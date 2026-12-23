"""Terminal, browser and desktop sessions with real shells, a real browser and a real screen."""

import asyncio
import base64
import http.server
import os
import re
import sys
import threading
import time
from contextlib import suppress
from urllib.parse import unquote

import pytest
from mantle_device import remote, remote_browser
from mantle_device.errors import OperationError
from mantle_device.operations import Operations
from mantle_device.remote import Choices, Remotes, available, choose, stop_all


class Viewer:
    """The gateway's side: numbered writes, acknowledged reads."""

    def __init__(self, remotes, handle):
        self.remotes, self.handle, self.n, self.ack, self.text = remotes, handle, 0, 0, ""
        self.events = []

    async def write(self, *items):
        self.n += 1
        await self.remotes.run(
            "remote.write", {"handle": self.handle, "n": self.n, "items": list(items)}
        )

    async def read(self):
        reply = await self.remotes.run("remote.read", {"handle": self.handle, "ack": self.ack})
        self.ack = reply.get("seq", self.ack)
        for event in reply.get("events", []):
            self.events.append(event)
            if event["t"] == "data":
                self.text += base64.b64decode(event["d"]).decode("utf-8", "replace")
        return reply

    async def until(self, found, seconds=25):
        async with asyncio.timeout(seconds):
            while not found(self):
                reply = await self.read()
                assert "ended" not in reply, self.text[-500:]


async def begin(directory, kind, **args):
    remotes = Remotes(directory)
    return Viewer(remotes, (await remotes.run("remote.open", {"kind": kind, **args}))["handle"])


@pytest.fixture(autouse=True)
def silent(monkeypatch):
    """No windows on the screen of whoever runs the tests."""
    from mantle_device import remote_desktop

    monkeypatch.setattr(remote_desktop, "show_notice", lambda stop: lambda: None)


async def test_a_shell_answers_knows_its_size_and_ends_with_exit(tmp_path, monkeypatch):
    monkeypatch.setenv("MANTLE_PRIVATE", "do-not-show")
    shell = await begin(tmp_path, "terminal", cols=97, rows=31)
    ask = "echo a$((6*7))b" if os.name != "nt" else "echo a$(6*7)b"
    await shell.write({"t": "data", "d": ask + "\r"})
    await shell.until(lambda s: "a42b" in s.text)
    size = "stty size" if os.name != "nt" else 'echo "$([Console]::WindowWidth)x"'
    await shell.write({"t": "data", "d": size + "\r"})
    await shell.until(lambda s: ("31 97" if os.name != "nt" else "97x") in s.text)
    await shell.write({"t": "size", "cols": 60, "rows": 20}, {"t": "data", "d": size + "\r"})
    await shell.until(lambda s: ("20 60" if os.name != "nt" else "60x") in s.text)
    names = "env" if os.name != "nt" else "Get-ChildItem env: | Format-Table Name,Value"
    await shell.write({"t": "data", "d": names + "; echo do''ne\r"})
    await shell.until(lambda s: "done" in s.text)
    assert "do-not-show" not in shell.text
    await shell.write({"t": "data", "d": "exit\r"})
    async with asyncio.timeout(20):
        while "ended" not in (reply := await shell.read()):
            pass
    assert reply == {"ended": "exited"}
    await shell.remotes.run("remote.close", {"handle": shell.handle})


@pytest.mark.skipif(os.name == "nt", reason="POSIX job control")
async def test_closing_ends_background_commands_like_a_closed_ssh_window(tmp_path):
    shell = await begin(tmp_path, "terminal")
    await shell.write({"t": "data", "d": "sleep 300; echo st''opped\r"})
    await asyncio.sleep(0.6)
    await shell.write({"t": "data", "d": "\x03"})
    await shell.write({"t": "data", "d": "echo now''here\r"})
    await shell.until(lambda s: "nowhere" in s.text)
    await shell.write({"t": "data", "d": "sleep 301 & echo pid=$!=\r"})
    await shell.until(lambda s: re.search(r"pid=(\d+)=", s.text))
    pid = int(re.search(r"pid=(\d+)=", shell.text)[1])
    await shell.remotes.run("remote.close", {"handle": shell.handle})
    for _ in range(40):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.1)
    else:
        pytest.fail("A background command outlived its terminal")
    with pytest.raises(OperationError) as gone:
        await shell.read()
    assert gone.value.code == "not_found"


class Script:
    """A view without a system behind it."""

    ended = None

    def __init__(self):
        self.out, self.got, self.closed = asyncio.Queue(), [], False

    async def next(self):
        return [await self.out.get()]

    async def handle(self, item):
        self.got.append(item)

    async def close(self):
        self.closed = True


@pytest.fixture
async def scripted(tmp_path, monkeypatch):
    from mantle_device import remote_terminal

    views = []

    async def make(directory, args):
        views.append(Script())
        return views[-1]

    monkeypatch.setattr(remote_terminal, "open_terminal", make)
    monkeypatch.setattr(remote_terminal, "obstacle", lambda: None)
    viewer = await begin(tmp_path, "terminal")
    yield viewer, views
    for handle in list(viewer.remotes._open):
        await viewer.remotes.run("remote.close", {"handle": handle})


async def test_a_lost_reply_is_sent_again_and_a_repeated_write_counts_once(scripted):
    viewer, (view,) = scripted
    view.out.put_nowait({"t": "x", "v": 1})
    ask = {"handle": viewer.handle, "ack": 0}
    first = await viewer.remotes.run("remote.read", ask)
    assert await viewer.remotes.run("remote.read", ask) == first
    view.out.put_nowait({"t": "x", "v": 2})
    second = await viewer.remotes.run("remote.read", {**ask, "ack": first["seq"]})
    assert second["events"] == [{"t": "x", "v": 2}]
    write = {"handle": viewer.handle, "n": 1, "items": [{"t": "data", "d": "a"}]}
    await viewer.remotes.run("remote.write", write)
    await viewer.remotes.run("remote.write", write)
    assert len(view.got) == 1
    for bad in ({"n": 2, "items": "x"}, {"n": 2, "items": [1]}, {"n": 0, "items": []}):
        with pytest.raises(OperationError):
            await viewer.remotes.run("remote.write", {"handle": viewer.handle, **bad})


async def test_the_person_at_the_device_can_end_everything(scripted, tmp_path):
    viewer, (view,) = scripted
    stop_all(tmp_path)
    for _ in range(50):
        if view.closed:
            break
        await asyncio.sleep(0.1)
    assert view.closed and not viewer.remotes._open
    # What was opened before counts; a new session may start.
    await asyncio.sleep(0.02)
    again = await viewer.remotes.run("remote.open", {"kind": "terminal"})
    choose(tmp_path, "terminal", False)
    await asyncio.sleep(1.5)
    with pytest.raises(OperationError):
        await viewer.remotes.run("remote.read", {"handle": again["handle"]})
    with pytest.raises(OperationError) as refused:
        await viewer.remotes.run("remote.open", {"kind": "terminal"})
    assert (refused.value.code, str(refused.value)) == ("forbidden", "off")


async def test_unwatched_and_overlong_sessions_end_and_there_is_a_limit(scripted, monkeypatch):
    viewer, views = scripted
    for _ in range(remote.MAX_OPEN - 1):
        await viewer.remotes.run("remote.open", {"kind": "terminal"})
    with pytest.raises(OperationError) as many:
        await viewer.remotes.run("remote.open", {"kind": "terminal"})
    assert many.value.code == "rate_limited"
    sessions = list(viewer.remotes._open.values())
    sessions[0].read_at -= remote.UNREAD_S + 1
    sessions[1].started -= remote.LONGEST_S + 1
    await asyncio.sleep(1.6)
    assert [view.closed for view in views] == [True, True, False, False]


def test_an_unreadable_choice_closes_everything(tmp_path):
    choose(tmp_path, "desktop", True)
    assert Choices.load(tmp_path).allows("desktop")
    (tmp_path / remote.STATE).write_text("{")
    assert not any(Choices.load(tmp_path).allows(kind) for kind in remote.KINDS)


async def test_the_desktop_waits_for_consent_and_only_the_device_can_give_it(tmp_path, monkeypatch):
    from mantle_device import remote_desktop

    monkeypatch.setattr(remote_desktop, "obstacle", lambda: None)
    remotes = Remotes(tmp_path)
    assert (await remotes.run("remote.status", {}))["kinds"]["desktop"] == "ask"
    with pytest.raises(OperationError) as refused:
        await remotes.run("remote.open", {"kind": "desktop"})
    assert str(refused.value) == "ask"
    for answer in (False, True):
        monkeypatch.setattr(remote_desktop, "ask", lambda answer=answer: answer)
        assert await remotes.run("remote.ask", {"kind": "desktop"}) == {"allowed": answer}
        assert Choices.load(tmp_path).desktop is answer
    with pytest.raises(OperationError):
        await remotes.run("remote.ask", {"kind": "terminal"})


@pytest.mark.parametrize(
    ("typed", "opened"),
    [
        ("localhost:6006", "http://localhost:6006"),
        ("192.168.3.30:8888/lab", "http://192.168.3.30:8888/lab"),
        ("nas/files", "http://nas/files"),
        ("example.com", "https://example.com"),
        ("http://example.com/a?b", "http://example.com/a?b"),
        ("about:blank", "about:blank"),
    ],
)
def test_addresses_as_people_type_them(typed, opened):
    assert remote_browser.address(typed) == opened


@pytest.mark.parametrize(
    "bad", ["", None, "file:///etc/passwd", "chrome://settings", "a\nb", "://"]
)
def test_only_web_addresses_open(bad):
    with pytest.raises(OperationError):
        remote_browser.address(bad)


PAGE = b"""<!doctype html><title>start</title><body style="margin:0;background:#fff">
<input id=i autofocus style="position:absolute;left:0;top:0;width:300px;height:40px">
<button onclick="document.title='said '+i.value;fetch('/said?'+encodeURIComponent(i.value))"
 style="position:absolute;left:0;top:100px;width:200px;height:60px">go</button>
<a href="/other" target=_blank style="position:absolute;left:0;top:200px;font-size:40px">other</a>"""


@pytest.mark.skipif(remote_browser.obstacle() is not None, reason="No browser to run here")
async def test_a_browser_shows_a_local_page_and_takes_mouse_keys_and_text(tmp_path):
    seen = []

    class Local(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(unquote(self.path))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(PAGE)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Local)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    started = time.monotonic()
    page = await begin(tmp_path, "browser", w=800, h=600, url=f"127.0.0.1:{server.server_port}")
    print(f"browser ready after {time.monotonic() - started:.1f} s")
    try:

        def tabs(viewer):
            return next((e["tabs"] for e in reversed(viewer.events) if e["t"] == "tabs"), [])

        await page.until(lambda p: any(t["title"] == "start" for t in tabs(p)))
        await page.until(lambda p: any(e["t"] == "frame" for e in p.events))
        frame = next(e for e in page.events if e["t"] == "frame")
        assert base64.b64decode(frame["d"])[:3] == b"\xff\xd8\xff" and frame["w"] == 800

        # The window is made smaller, several times in a row as when it is dragged.
        await page.write({"t": "size", "w": 700, "h": 500})
        await page.write({"t": "size", "w": 640, "h": 480}, {"t": "size", "w": 600, "h": 400})
        await page.until(lambda p: any(e["t"] == "frame" and e["w"] == 600 for e in p.events))

        def click(x, y):
            at = {"t": "mouse", "x": x, "y": y, "b": "left", "c": 1}
            return {**at, "k": "down", "bs": 1}, {**at, "k": "up"}

        await page.write(*click(20, 20))
        await page.write(
            {"t": "key", "k": "down", "key": "a", "code": "KeyA", "vk": 65, "text": "a"},
            {"t": "key", "k": "up", "key": "a", "code": "KeyA", "vk": 65},
            {"t": "text", "s": "中文"},
        )
        await page.write(*click(50, 130))
        await page.until(lambda p: any(t["title"] == "said a中文" for t in tabs(p)))
        await page.write(*click(30, 225))  # A link into a new tab, which then is the one shown.
        await page.until(lambda p: len(tabs(p)) >= 2 and "/other" in seen)
        await page.until(
            lambda p: any(
                t["url"].endswith("/other")
                and t["id"] == [e for e in p.events if e["t"] == "tabs"][-1]["active"]
                for t in tabs(p)
            )
        )
        with pytest.raises(OperationError):
            await page.write({"t": "go", "url": "file:///etc/passwd"})
    finally:
        process = page.remotes._open[page.handle].view.pipe.process
        await page.remotes.run("remote.close", {"handle": page.handle})
        server.shutdown()
    assert process.poll() is not None


@pytest.mark.skipif(sys.platform != "win32", reason="The Windows screen")
async def test_the_windows_screen_is_shown_and_takes_input(tmp_path):
    choose(tmp_path, "desktop", True)
    assert available(tmp_path)["desktop"] == "ready"
    screen = await begin(tmp_path, "desktop")
    try:
        await screen.until(lambda s: any(e["t"] == "screen" for e in s.events))
        if screen.events[0]["locked"]:
            pytest.skip("This machine has no open desktop")
        await screen.until(lambda s: any(e["t"] == "frame" for e in s.events))
        frame = next(e for e in screen.events if e["t"] == "frame")
        assert base64.b64decode(frame["d"])[:3] == b"\xff\xd8\xff"
        await screen.write(
            {"t": "mouse", "k": "move", "x": frame["w"] // 2, "y": frame["h"] // 2},
            {"t": "key", "k": "down", "vk": 16},
            {"t": "key", "k": "up", "vk": 16},
        )
        import ctypes
        from ctypes import wintypes

        spot = wintypes.POINT()
        await asyncio.sleep(0.2)
        ctypes.windll.user32.GetCursorPos(ctypes.byref(spot))
        wide = ctypes.windll.user32.GetSystemMetrics(0)
        assert abs(spot.x - wide / 2) < wide * 0.02
    finally:
        await screen.remotes.run("remote.close", {"handle": screen.handle})


async def test_the_operations_carry_sessions_and_older_gateways_never_see_them(tmp_path):
    operations = Operations(tmp_path)
    assert "remote.v1" in operations.features()

    async def quiet(level, message):
        pass

    assert set((await operations.run("remote.status", {}, quiet))["kinds"]) == set(remote.KINDS)
    with pytest.raises(OperationError):
        await operations.run("remote.other", {}, quiet)
    with suppress(OperationError):
        operations.close_transfers()

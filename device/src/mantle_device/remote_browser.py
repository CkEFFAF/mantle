"""A browser of its own on this device, shown and driven through the DevTools pipe.

It runs without a window and with its own profile, never with the user's. The pipe is private to
this process: a debugging port would be open to everyone else who uses the machine.
"""

import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from contextlib import suppress
from ipaddress import ip_address
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .errors import OperationError
from .quiet import NO_WINDOW
from .remote import clean_environment, number, refuse

ANSWER_S = 15.0
MAX_MESSAGE = 64 * 1024 * 1024
LARGE_FRAME = 850_000
"""One frame has to fit into one reply on the device connection."""
_START = "import os,sys\nr,w=int(sys.argv[1]),int(sys.argv[2])\n" + (
    "a=os.dup(r) if r in (3,4) else r\nb=os.dup(w) if w in (3,4) else w\n"
    "while a in (3,4): a=os.dup(a)\n"
    "while b in (3,4): b=os.dup(b)\n"
    "os.dup2(a,3);os.dup2(b,4)\nos.execv(sys.argv[3],sys.argv[3:])"
)
_NAMES = (
    "google-chrome-stable",
    "google-chrome",
    "chromium",
    "chromium-browser",
    "microsoft-edge-stable",
    "microsoft-edge",
)
BUTTONS = ("left", "middle", "right", "back", "forward")


def executable() -> str | None:
    if sys.platform == "win32":
        places = []
        for base in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA"):
            if root := os.environ.get(base):
                places += [
                    Path(root, "Google/Chrome/Application/chrome.exe"),
                    Path(root, "Microsoft/Edge/Application/msedge.exe"),
                ]
        places.sort(key=lambda p: p.name)  # Chrome first.
        return next((str(place) for place in places if place.is_file()), None)
    if sys.platform == "darwin":
        for name in ("Google Chrome", "Chromium", "Microsoft Edge"):
            place = Path(f"/Applications/{name}.app/Contents/MacOS/{name}")
            if place.is_file():
                return str(place)
    return next((found for name in _NAMES if (found := shutil.which(name))), None)


def obstacle() -> str | None:
    if executable() is None:
        return "missing"
    # A browser refuses to protect itself from pages when it runs as root. Leave it closed.
    return "root" if sys.platform != "win32" and os.geteuid() == 0 else None


def address(raw: object) -> str:
    """A web address as typed. Local services speak HTTP, everything else HTTPS."""
    text = raw.strip() if isinstance(raw, str) else ""
    if not text or len(text) > 4096 or not text.isprintable():
        raise refuse("Invalid address")
    if text == "about:blank":
        return text
    if not re.match(r"[A-Za-z][A-Za-z0-9+.-]*://", text):
        host = re.split(r"[/?#]", text, maxsplit=1)[0]
        name = host.rsplit(":", 1)[0].strip("[]") if ":" in host else host
        local = name == "localhost" or "." not in name
        with suppress(ValueError):
            ip_address(name)
            local = True
        text = ("http://" if local else "https://") + text
    parts = urlsplit(text)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise refuse("Only web addresses can be opened")
    return text


class _Pipe:
    """Numbered requests and events over the two DevTools descriptors."""

    def __init__(self, program: str, profile: Path, on_event: Any) -> None:
        self._loop = asyncio.get_running_loop()
        self._on_event = on_event
        self._waiting: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._count = 0
        self._sending = asyncio.Lock()
        self.gone = asyncio.Event()
        there_in, self._write = os.pipe()
        self._read, there_out = os.pipe()
        flags = [
            "--headless=new",
            "--remote-debugging-pipe",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-dev-shm-usage",
            "--mute-audio",
            "about:blank",
        ]
        options: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "env": clean_environment(),
        }
        try:
            if sys.platform == "win32":
                import msvcrt

                handles = [msvcrt.get_osfhandle(fd) for fd in (there_in, there_out)]
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                flags.insert(2, f"--remote-debugging-io-pipes={handles[0]},{handles[1]}")
                start = subprocess.STARTUPINFO(lpAttributeList={"handle_list": handles})
                self.process = subprocess.Popen(
                    [program, *flags], startupinfo=start, creationflags=NO_WINDOW, **options
                )
            else:
                self.process = subprocess.Popen(
                    [
                        sys.executable,
                        "-ISc",
                        _START,
                        str(there_in),
                        str(there_out),
                        program,
                        *flags,
                    ],
                    pass_fds=(there_in, there_out),
                    start_new_session=True,
                    **options,
                )
        except BaseException:
            os.close(self._write)
            os.close(self._read)
            raise
        finally:
            os.close(there_in)
            os.close(there_out)
        threading.Thread(target=self._pump, name="mantle-browser", daemon=True).start()

    def _pump(self) -> None:
        held = bytearray()
        try:
            while data := os.read(self._read, 256 * 1024):
                held += data
                while (end := held.find(b"\0")) >= 0:
                    message = json.loads(held[:end])
                    del held[: end + 1]
                    self._loop.call_soon_threadsafe(self._take, message)
                if len(held) > MAX_MESSAGE:
                    break
        except (OSError, ValueError, RuntimeError):
            pass
        with suppress(OSError):
            os.close(self._read)
        with suppress(RuntimeError):
            self._loop.call_soon_threadsafe(self._lost)

    def _lost(self) -> None:
        self.gone.set()
        for future in self._waiting.values():
            if not future.done():
                future.set_exception(refuse("The browser has ended", "not_found"))
        self._waiting.clear()

    def _take(self, message: dict[str, Any]) -> None:
        if "id" in message:
            future = self._waiting.pop(message["id"], None)
            if future is not None and not future.done():
                if "error" in message:
                    future.set_exception(refuse("The browser refused this", "state_conflict"))
                else:
                    future.set_result(message.get("result", {}))
        else:
            self._on_event(message)

    async def send(self, method: str, session: str | None = None, **params: Any) -> int:
        if self.gone.is_set():
            raise refuse("The browser has ended", "not_found")
        self._count += 1
        number_ = self._count
        message: dict[str, Any] = {"id": number_, "method": method, "params": params}
        if session:
            message["sessionId"] = session
        data = json.dumps(message).encode() + b"\0"
        async with self._sending:
            await asyncio.to_thread(self._put, data)
        return number_

    def _put(self, data: bytes) -> None:
        while data:
            data = data[os.write(self._write, data) :]

    async def call(self, method: str, session: str | None = None, **params: Any) -> dict[str, Any]:
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        number_ = self._count + 1
        self._waiting[number_] = future
        try:
            async with asyncio.timeout(ANSWER_S):
                await self.send(method, session, **params)
                return await future
        except TimeoutError:
            raise refuse("The browser did not answer", "service_unavailable") from None
        finally:
            self._waiting.pop(number_, None)
            future.cancel()

    def close(self) -> None:
        with suppress(OSError):
            os.close(self._write)  # Chrome leaves when its pipe closes.
        try:
            self.process.wait(4)
        except subprocess.TimeoutExpired:
            self.process.kill()
            with suppress(subprocess.TimeoutExpired):
                self.process.wait(4)


class Browser:
    def __init__(self, width: int, height: int) -> None:
        self.ended: str | None = None
        self._size = (width, height)
        self._news = asyncio.Event()
        self._frame: tuple[str, str, int] | None = None
        self._facts: dict[str, dict[str, Any]] = {}
        self._tabs: dict[str, dict[str, str]] = {}
        self._sessions: dict[str, str] = {}
        self._active: str | None = None
        self._quality = 80
        self._looking = False
        self._changing = asyncio.Lock()
        self._chores: set[asyncio.Task[None]] = set()
        self.pipe: _Pipe

    async def start(self, program: str, profile: Path, url: str) -> None:
        self.pipe = _Pipe(program, profile, self._event)
        self._chore(self._watch())
        await self.pipe.call("Target.setDiscoverTargets", discover=True)
        await self.pipe.call("Browser.setDownloadBehavior", behavior="deny")
        found = (await self.pipe.call("Target.getTargets"))["targetInfos"]
        page = next((info["targetId"] for info in found if info["type"] == "page"), None)
        if page is None:
            page = (await self.pipe.call("Target.createTarget", url="about:blank"))["targetId"]
        await self._show(page)
        if url != "about:blank":
            self._chore(self._go(url))

    async def _watch(self) -> None:
        await self.pipe.gone.wait()
        self.ended = self.ended or "exited"
        self._news.set()

    def _chore(self, work: Any) -> None:
        async def quietly() -> None:
            with suppress(Exception):
                await work

        task = asyncio.create_task(quietly())
        self._chores.add(task)
        task.add_done_callback(self._chores.discard)

    def _tell(self, fact: str, **values: Any) -> None:
        self._facts[fact] = {"t": fact, **values}
        self._news.set()

    def _show_tabs(self) -> None:
        tabs = [{"id": key, **tab} for key, tab in self._tabs.items()][:40]
        self._tell("tabs", tabs=tabs, active=self._active)

    def _look(self) -> None:
        """Chrome does not announce new titles. Ask after a page changed, at most twice a second."""
        if not self._looking:
            self._looking = True
            self._chore(self._names())

    async def _names(self) -> None:
        await asyncio.sleep(0.5)
        self._looking = False
        found = (await self.pipe.call("Target.getTargets"))["targetInfos"]
        before = {key: dict(tab) for key, tab in self._tabs.items()}
        for info in found:
            if info["targetId"] in self._tabs:
                self._tabs[info["targetId"]] = self._name(info)
        if self._tabs != before:
            self._show_tabs()

    @staticmethod
    def _name(info: dict[str, Any]) -> dict[str, str]:
        return {"title": str(info.get("title", ""))[:300], "url": str(info.get("url", ""))[:4096]}

    def _event(self, message: dict[str, Any]) -> None:
        method, params = message.get("method"), message.get("params", {})
        if method in ("Target.targetCreated", "Target.targetInfoChanged"):
            info = params["targetInfo"]
            if info.get("type") == "page":
                new = info["targetId"] not in self._tabs
                self._tabs[info["targetId"]] = self._name(info)
                if new and info.get("openerId"):  # A link that opens in a new tab.
                    self._chore(self._show(info["targetId"]))
                self._show_tabs()
        elif method == "Target.targetDestroyed":
            key = params["targetId"]
            if self._tabs.pop(key, None) is not None:
                self._sessions.pop(key, None)
                if key == self._active:
                    self._active = None
                    self._chore(self._other())
                self._show_tabs()
        elif method == "Page.screencastFrame":
            session = str(message.get("sessionId"))
            old, self._frame = self._frame, (params["data"], session, params["sessionId"])
            if old is not None:
                self._chore(self._seen(old))
            self._look()
            self._news.set()
        elif method == "Page.loadEventFired":
            self._look()
        elif method == "Page.javascriptDialogOpening":
            session = message.get("sessionId")
            # Nothing else in the page moves until this is answered. "Leave the page?" is a yes.
            leaving = params.get("type") == "beforeunload"
            self._chore(
                self.pipe.send("Page.handleJavaScriptDialog", session, accept=leaving)  # type: ignore[arg-type]
            )
            if not leaving:
                self._tell("dialog", text=str(params.get("message", ""))[:500])

    async def _seen(self, frame: tuple[str, str, int]) -> None:
        await self.pipe.send("Page.screencastFrameAck", frame[1], sessionId=frame[2])

    async def _other(self) -> None:
        if self._tabs:
            await self._show(next(iter(self._tabs)))
        else:
            made = await self.pipe.call("Target.createTarget", url="about:blank")
            await self._show(made["targetId"])

    async def _show(self, target: str) -> None:
        async with self._changing:
            old = self._sessions.get(self._active or "")
            if target not in self._sessions:
                got = await self.pipe.call("Target.attachToTarget", targetId=target, flatten=True)
                self._sessions[target] = got["sessionId"]
                await self.pipe.call("Page.enable", got["sessionId"])
            if old and self._active != target:
                with suppress(Exception):
                    await self.pipe.call("Page.stopScreencast", old)
            self._active, self._frame = target, None
            await self.pipe.call("Target.activateTarget", targetId=target)
            await self._cast()
        self._show_tabs()

    async def _cast(self) -> None:
        session, (width, height) = self._session(), self._size
        await self.pipe.call(
            "Emulation.setDeviceMetricsOverride",
            session,
            width=width,
            height=height,
            deviceScaleFactor=1,
            mobile=False,
        )
        for last in (False, False, False, False, True):
            # Chrome refuses to start again while it is sending, so a new size needs a stop first.
            # It also refuses for a moment while a page is being replaced by the next one.
            try:
                await self.pipe.call("Page.stopScreencast", session)
                await self.pipe.call(
                    "Page.startScreencast",
                    session,
                    format="jpeg",
                    quality=self._quality,
                    maxWidth=width,
                    maxHeight=height,
                )
                return
            except OperationError as error:
                if last or error.code != "state_conflict":
                    raise
            await asyncio.sleep(0.2)

    def _session(self) -> str:
        session = self._sessions.get(self._active or "")
        if session is None:
            raise refuse("No page is open", "state_conflict")
        return session

    async def next(self) -> list[dict[str, Any]]:
        await self._news.wait()
        events, self._facts = list(self._facts.values()), {}
        frame, self._frame = self._frame, None
        if self.ended is None:
            self._news.clear()
        if frame is not None:
            if len(frame[0]) > LARGE_FRAME:
                self._quality = 30
                self._chore(self._cast())
            else:
                width, height = self._size
                events.append({"t": "frame", "d": frame[0], "w": width, "h": height})
            self._chore(self._seen(frame))
        return events

    async def _go(self, url: str) -> None:
        got = await self.pipe.call("Page.navigate", self._session(), url=url)
        if got.get("errorText"):
            self._tell("failed", url=url, why=str(got["errorText"])[:200])

    async def _step(self, by: int) -> None:
        session = self._session()
        past = await self.pipe.call("Page.getNavigationHistory", session)
        at = past["currentIndex"] + by
        if 0 <= at < len(past["entries"]):
            await self.pipe.call(
                "Page.navigateToHistoryEntry", session, entryId=past["entries"][at]["id"]
            )

    async def handle(self, item: dict[str, Any]) -> None:
        kind = item.get("t")
        if kind == "mouse":
            await self._mouse(item)
        elif kind == "key":
            await self._key(item)
        elif kind == "text" and isinstance(item.get("s"), str):
            await self.pipe.send("Input.insertText", self._session(), text=item["s"][:100_000])
        elif kind == "size":
            self._size = (number(item.get("w"), 200, 3840), number(item.get("h"), 150, 2160))
            await self._cast()
        elif kind == "go":
            self._chore(self._go(address(item.get("url"))))
        elif kind in ("back", "forward"):
            await self._step(-1 if kind == "back" else 1)
        elif kind == "reload":
            await self.pipe.send("Page.reload", self._session())
        elif kind == "tab_new":
            made = await self.pipe.call("Target.createTarget", url="about:blank")
            await self._show(made["targetId"])
        elif kind == "tab" and item.get("id") in self._tabs:
            await self._show(item["id"])
        elif kind == "tab_close" and item.get("id") in self._tabs:
            await self.pipe.send("Target.closeTarget", targetId=item["id"])
        else:
            raise refuse("Invalid browser input")

    async def _mouse(self, item: dict[str, Any]) -> None:
        act = {"move": "mouseMoved", "down": "mousePressed", "up": "mouseReleased"}.get(
            str(item.get("k")), "mouseWheel"
        )
        params: dict[str, Any] = {
            "type": act,
            "x": number(item.get("x"), 0, 10_000),
            "y": number(item.get("y"), 0, 10_000),
            "modifiers": number(item.get("m", 0), 0, 15),
            "buttons": number(item.get("bs", 0), 0, 31),
        }
        if act == "mouseWheel":
            params |= {
                "deltaX": number(item.get("dx", 0), -10_000, 10_000),
                "deltaY": number(item.get("dy", 0), -10_000, 10_000),
            }
        else:
            button = item.get("b")
            params["button"] = button if button in BUTTONS else "none"
            params["clickCount"] = number(item.get("c", 0), 0, 3)
        await self.pipe.send("Input.dispatchMouseEvent", self._session(), **params)

    async def _key(self, item: dict[str, Any]) -> None:
        key, code, text = (item.get(name, "") for name in ("key", "code", "text"))
        if not all(isinstance(v, str) and len(v) <= 40 for v in (key, code, text)):
            raise refuse("Invalid key")
        down = item.get("k") == "down"
        params: dict[str, Any] = {
            "type": ("keyDown" if text else "rawKeyDown") if down else "keyUp",
            "key": key,
            "code": code,
            "windowsVirtualKeyCode": number(item.get("vk", 0), 0, 255),
            "modifiers": number(item.get("m", 0), 0, 15),
        }
        if down and text:
            params["text"] = text
        await self.pipe.send("Input.dispatchKeyEvent", self._session(), **params)

    async def close(self) -> None:
        self.ended = self.ended or "closed"
        self._news.set()
        with suppress(Exception):
            # Closing it properly keeps the sign-ins of this profile.
            await self.pipe.call("Browser.close")
        await asyncio.to_thread(self.pipe.close)
        for chore in list(self._chores):
            chore.cancel()


async def open_browser(directory: Path, args: dict[str, Any]) -> Browser:
    program = await asyncio.to_thread(executable)
    if program is None:
        raise refuse("missing", "forbidden")
    url = address(args.get("url") or "about:blank")
    browser = Browser(number(args.get("w", 1280), 200, 3840), number(args.get("h", 800), 150, 2160))
    profile = directory / "remote-browser"
    profile.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        await browser.start(program, profile, url)
    except Exception:
        if hasattr(browser, "pipe"):
            await browser.close()
        raise refuse("The browser did not start", "service_unavailable") from None
    return browser

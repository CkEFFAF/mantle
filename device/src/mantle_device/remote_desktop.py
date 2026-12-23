"""The screen of a Windows computer, with its mouse and keyboard, through system libraries.

Nothing is seen or touched before someone at the computer has allowed it once. While any session
runs, a small window on that computer says so; closing the window ends the session.
"""

import asyncio
import base64
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .remote import number, refuse

WIDEST = 1600
PAUSE_S = 0.12
QUIET_S = 0.25
ASK_S = 60
_BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010), "middle": (0x0020, 0x0040)}
# Keys that share a code with the number pad need the extended mark.
_EXTENDED = frozenset({33, 34, 35, 36, 37, 38, 39, 40, 44, 45, 46, 91, 92, 93, 111, 144, 163, 165})


def obstacle() -> str | None:
    return None if sys.platform == "win32" else "missing"


def ask() -> bool:
    """A question on the screen of this computer. No answer within a minute means no."""
    if sys.platform != "win32":
        return False
    import ctypes

    text = (
        "Mantle 请求查看并控制这台电脑的桌面。\n\n"
        "允许后，你的 Mantle 账号可以在网页上看到屏幕，并使用鼠标和键盘。每次打开都要再次验证身份，"
        "控制期间这里会一直显示提示。\n\n"
        "不是你本人发起的，请选“否”。以后可以用 mantle device remote disallow desktop 关闭。"
    )
    # Yes/No, warning sign, "No" preselected, above other windows.
    flags = 0x4 | 0x30 | 0x100 | 0x40000 | 0x10000
    answer = ctypes.windll.user32.MessageBoxTimeoutW(
        None, text, "Mantle 远程桌面", flags, 0, ASK_S * 1000
    )
    return bool(answer == 6)


def show_notice(stop: Callable[[], None]) -> Callable[[], None]:
    """Say on the screen that this computer is in use from afar. Returns what takes it away."""
    if sys.platform != "win32":
        return lambda: None
    import ctypes
    import secrets

    user = ctypes.windll.user32
    user.FindWindowW.restype = ctypes.c_void_p
    user.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    user.SetWindowPos.argtypes = [
        ctypes.c_void_p,
        ctypes.c_void_p,
        *[ctypes.c_int] * 4,
        ctypes.c_uint,
    ]
    title = f"Mantle 正在远程控制 · {secrets.token_hex(2)}"
    over = threading.Event()

    def show() -> None:
        text = "这台电脑正在通过 Mantle 被远程使用。\n点“确定”立即断开。"
        user.MessageBoxW(None, text, title, 0x40 | 0x40000)
        if not over.is_set():
            stop()

    def corner() -> None:
        for _ in range(40):
            if over.wait(0.05):
                return
            if window := user.FindWindowW(None, title):
                # Lower right corner, above other windows, without taking the keyboard.
                left, top = user.GetSystemMetrics(0) - 420, user.GetSystemMetrics(1) - 260
                user.SetWindowPos(
                    window, ctypes.c_void_p(-1), max(0, left), max(0, top), 0, 0, 0x11
                )
                return

    def hide() -> None:
        over.set()
        for _ in range(20):
            window = user.FindWindowW(None, title)
            if not window:
                return
            user.PostMessageW(window, 0x0010, None, None)
            time.sleep(0.05)

    threading.Thread(target=show, name="mantle-notice", daemon=True).start()
    threading.Thread(target=corner, name="mantle-notice-place", daemon=True).start()
    return hide


class Desktop:
    def __init__(self) -> None:
        from .remote_screen import Screen, per_monitor

        self.ended: str | None = None
        # Screen coordinates are only true on a thread that knows about display scaling.
        self._worker = ThreadPoolExecutor(1, "mantle-desktop", initializer=per_monitor)
        self._screen = Screen(WIDEST)
        self._sent: tuple[int, int] | None = None
        self._told: dict[str, Any] | None = None
        self._size = (1, 1)
        self._last = 0.0
        self._down: set[tuple[str, Any]] = set()

    async def _do[T](self, work: Callable[[], T]) -> T:
        return await asyncio.get_running_loop().run_in_executor(self._worker, work)

    async def next(self) -> list[dict[str, Any]]:
        while self.ended is None:
            await asyncio.sleep(max(0.0, self._last + PAUSE_S - time.monotonic()))
            self._last = time.monotonic()
            try:
                shot = await self._do(lambda: self._screen.shot(self._sent))
            except OSError:
                # The lock screen and permission prompts belong to Windows alone.
                shot = None
            locked = shot is None
            events: list[dict[str, Any]] = []
            state = {
                "t": "screen",
                "locked": locked,
                "screens": self._screen.count,
                "at": self._screen.index,
            }
            if state != self._told:
                self._told = state
                events.append(state)
            if shot is not None and shot.image:
                self._sent, self._size = shot.mark, (shot.width, shot.height)
                data = base64.b64encode(shot.image).decode("ascii")
                events.append({"t": "frame", "d": data, "w": shot.width, "h": shot.height})
            if events:
                return events
            await asyncio.sleep(1.0 if locked else QUIET_S)
        return []

    async def handle(self, item: dict[str, Any]) -> None:
        kind = item.get("t")
        if kind == "mouse":
            x, y = number(item.get("x"), 0, 20_000), number(item.get("y"), 0, 20_000)
            act, button = item.get("k"), str(item.get("b"))
            flags = data = 0
            if act in ("down", "up"):
                if button not in _BUTTONS:
                    return
                flags = _BUTTONS[button][act == "up"]
                self._hold(("mouse", button), act == "down")
            elif act == "wheel":
                flags, data = 0x0800, -number(item.get("dy", 0), -10_000, 10_000)
            size = self._size
            await self._do(lambda: self._screen.mouse(x / size[0], y / size[1], flags, data))
        elif kind == "key":
            code, down = number(item.get("vk"), 1, 254), item.get("k") == "down"
            self._hold(("key", code), down)
            await self._do(lambda: self._screen.key(code, down, code in _EXTENDED))
        elif kind == "text" and isinstance(text := item.get("s"), str):
            await self._do(lambda: self._screen.text(text[:10_000]))
        elif kind == "screen":
            index = number(item.get("at"), 0, 15)
            await self._do(lambda: self._screen.choose(index))
            self._sent = None
        elif kind != "size":  # The picture is scaled where it is shown.
            raise refuse("Invalid desktop input")

    def _hold(self, what: tuple[str, Any], down: bool) -> None:
        (self._down.add if down else self._down.discard)(what)

    async def close(self) -> None:
        self.ended = self.ended or "closed"

        def release() -> None:
            # A key held when the link broke must not stay down for whoever sits there.
            for kind, value in self._down:
                if kind == "key":
                    self._screen.key(value, False, value in _EXTENDED)
                else:
                    self._screen.release(_BUTTONS[value][1])

        await self._do(release)
        self._worker.shutdown(wait=False)


async def open_desktop(args: dict[str, Any]) -> Desktop:
    try:
        return Desktop()
    except OSError:
        raise refuse("The screen cannot be read", "service_unavailable") from None

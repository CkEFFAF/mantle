"""Pictures of a Windows screen as JPEG, and synthetic mouse and keyboard input."""

import ctypes
import zlib
from ctypes import wintypes as w
from dataclasses import dataclass

_u = ctypes.WinDLL("user32", use_last_error=True)
_g = ctypes.WinDLL("gdi32", use_last_error=True)
_p = ctypes.WinDLL("gdiplus")
_o = ctypes.WinDLL("ole32")
_k = ctypes.WinDLL("kernel32", use_last_error=True)
_Pointer = ctypes.c_void_p


class _Header(ctypes.Structure):
    _fields_ = [
        ("size", w.DWORD),
        ("width", w.LONG),
        ("height", w.LONG),
        ("planes", w.WORD),
        ("bits", w.WORD),
        ("compression", w.DWORD),
        ("image", w.DWORD),
        ("xppm", w.LONG),
        ("yppm", w.LONG),
        ("used", w.DWORD),
        ("important", w.DWORD),
    ]


class _Guid(ctypes.Structure):
    _fields_ = [("a", w.DWORD), ("b", w.WORD), ("c", w.WORD), ("d", ctypes.c_ubyte * 8)]


class _Parameter(ctypes.Structure):
    _fields_ = [("guid", _Guid), ("count", w.ULONG), ("type", w.ULONG), ("value", _Pointer)]


class _Parameters(ctypes.Structure):
    _fields_ = [("count", w.UINT), ("first", _Parameter)]


class _Startup(ctypes.Structure):
    _fields_ = [("version", w.UINT), ("debug", _Pointer), ("a", w.BOOL), ("b", w.BOOL)]


class _Mouse(ctypes.Structure):
    _fields_ = [
        ("dx", w.LONG),
        ("dy", w.LONG),
        ("data", w.DWORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class _Key(ctypes.Structure):
    _fields_ = [
        ("vk", w.WORD),
        ("scan", w.WORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("extra", ctypes.c_size_t),
    ]


class _Either(ctypes.Union):
    _fields_ = [("mouse", _Mouse), ("key", _Key)]


class _Input(ctypes.Structure):
    _fields_ = [("type", w.DWORD), ("of", _Either)]


class _Cursor(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("flags", w.DWORD), ("cursor", _Pointer), ("at", w.POINT)]


_JPEG = _Guid(
    0x557CF401, 0x1A04, 0x11D3, (ctypes.c_ubyte * 8)(0x9A, 0x73, 0, 0, 0xF8, 0x1E, 0xF3, 0x2E)
)
_QUALITY = _Guid(
    0x1D5BE4B5, 0xFA4A, 0x452D, (ctypes.c_ubyte * 8)(0x9C, 0xDD, 0x5D, 0xB3, 0x51, 5, 0xE7, 0xEB)
)

for _call, _returns, _takes in (
    (_u.GetDC, _Pointer, [_Pointer]),
    (_u.ReleaseDC, ctypes.c_int, [_Pointer, _Pointer]),
    (_u.EnumDisplayMonitors, w.BOOL, [_Pointer, _Pointer, _Pointer, w.LPARAM]),
    (_u.SetThreadDpiAwarenessContext, _Pointer, [_Pointer]),
    (_u.GetCursorInfo, w.BOOL, [_Pointer]),
    (
        _u.DrawIconEx,
        w.BOOL,
        [
            _Pointer,
            ctypes.c_int,
            ctypes.c_int,
            _Pointer,
            ctypes.c_int,
            ctypes.c_int,
            w.UINT,
            _Pointer,
            w.UINT,
        ],
    ),  # fmt: skip
    (_u.SendInput, w.UINT, [w.UINT, _Pointer, ctypes.c_int]),
    (_u.OpenInputDesktop, _Pointer, [w.DWORD, w.BOOL, w.DWORD]),
    (_u.CloseDesktop, w.BOOL, [_Pointer]),
    (_g.CreateCompatibleDC, _Pointer, [_Pointer]),
    (_g.DeleteDC, w.BOOL, [_Pointer]),
    (_g.CreateDIBSection, _Pointer, [_Pointer, _Pointer, w.UINT, _Pointer, _Pointer, w.DWORD]),
    (_g.SelectObject, _Pointer, [_Pointer, _Pointer]),
    (_g.DeleteObject, w.BOOL, [_Pointer]),
    (_g.SetStretchBltMode, ctypes.c_int, [_Pointer, ctypes.c_int]),
    (_g.SetBrushOrgEx, w.BOOL, [_Pointer, ctypes.c_int, ctypes.c_int, _Pointer]),
    (
        _g.StretchBlt,
        w.BOOL,
        [_Pointer, *[ctypes.c_int] * 4, _Pointer, *[ctypes.c_int] * 4, w.DWORD],
    ),
    (_p.GdiplusStartup, ctypes.c_int, [_Pointer, _Pointer, _Pointer]),
    (
        _p.GdipCreateBitmapFromScan0,
        ctypes.c_int,
        [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, _Pointer, _Pointer],
    ),  # fmt: skip
    (_p.GdipSaveImageToStream, ctypes.c_int, [_Pointer, _Pointer, _Pointer, _Pointer]),
    (_p.GdipDisposeImage, ctypes.c_int, [_Pointer]),
    (_o.CreateStreamOnHGlobal, ctypes.c_long, [_Pointer, w.BOOL, _Pointer]),
    (_o.GetHGlobalFromStream, ctypes.c_long, [_Pointer, _Pointer]),
    (_k.GlobalLock, _Pointer, [_Pointer]),
    (_k.GlobalUnlock, w.BOOL, [_Pointer]),
    (_k.GlobalSize, ctypes.c_size_t, [_Pointer]),
):
    _call.restype, _call.argtypes = _returns, _takes

_Found = ctypes.WINFUNCTYPE(w.BOOL, _Pointer, _Pointer, ctypes.POINTER(w.RECT), w.LPARAM)


def per_monitor() -> None:
    _u.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))


@dataclass(frozen=True, slots=True)
class Shot:
    width: int
    height: int
    mark: tuple[int, int]
    image: bytes
    """Empty when nothing changed."""


def _encode(width: int, height: int, bits: int, quality: int) -> bytes:
    bitmap, stream, memory = _Pointer(), _Pointer(), _Pointer()
    if _p.GdipCreateBitmapFromScan0(width, height, width * 4, 0x22009, bits, ctypes.byref(bitmap)):
        raise OSError("No bitmap")
    try:
        if _o.CreateStreamOnHGlobal(None, True, ctypes.byref(stream)) < 0:
            raise OSError("No memory")
        try:
            value = w.ULONG(quality)
            wanted = _Parameters(1, _Parameter(_QUALITY, 1, 4, ctypes.addressof(value)))
            if (
                _p.GdipSaveImageToStream(bitmap, stream, ctypes.byref(_JPEG), ctypes.byref(wanted))
                or _o.GetHGlobalFromStream(stream, ctypes.byref(memory)) < 0
            ):
                raise OSError("No picture")
            place = _k.GlobalLock(memory)
            try:
                data = ctypes.string_at(place, _k.GlobalSize(memory))
            finally:
                _k.GlobalUnlock(memory)
        finally:
            # IUnknown::Release is the third entry of every COM object's table.
            table = ctypes.cast(stream, ctypes.POINTER(ctypes.POINTER(_Pointer))).contents
            ctypes.WINFUNCTYPE(w.ULONG, _Pointer)(table[2] or 0)(stream)
    finally:
        _p.GdipDisposeImage(bitmap)
    return data[: data.rfind(b"\xff\xd9") + 2]


class Screen:
    def __init__(self, widest: int) -> None:
        self.widest = widest
        self.index = 0
        self.count = 1
        self._area = (0, 0, 1, 1)
        token = ctypes.c_size_t()
        if _p.GdiplusStartup(ctypes.byref(token), ctypes.byref(_Startup(1)), None):
            raise OSError("No GDI+")

    def choose(self, index: int) -> None:
        self.index = index

    def _areas(self) -> list[tuple[int, int, int, int]]:
        found: list[tuple[int, int, int, int]] = []

        def one(_m: object, _d: object, area: "ctypes._Pointer[w.RECT]", _x: int) -> bool:
            r = area.contents
            found.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
            return True

        _u.EnumDisplayMonitors(None, None, _Found(one), 0)
        # The main screen starts at the origin and comes first.
        return sorted(found, key=lambda a: (a[:2] != (0, 0), a))

    def shot(self, before: tuple[int, int] | None) -> Shot:
        desk = _u.OpenInputDesktop(0, False, 0x0001 | 0x0080)
        if not desk:
            raise OSError("The screen is locked")
        _u.CloseDesktop(desk)
        areas = self._areas()
        if not areas:
            raise OSError("No screen")
        self.count, self.index = len(areas), min(self.index, len(areas) - 1)
        self._area = left, top, wide, high = areas[self.index]
        width = min(wide, self.widest)
        height = max(1, round(high * width / wide))
        screen, bits = _u.GetDC(None), _Pointer()
        if not screen:
            raise OSError("No screen")
        memory = _g.CreateCompatibleDC(screen)
        header = _Header(ctypes.sizeof(_Header), width, -height, 1, 32)
        picture = _g.CreateDIBSection(memory, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        try:
            if not picture or not bits.value:
                raise OSError("No memory")
            old = _g.SelectObject(memory, picture)
            _g.SetStretchBltMode(memory, 4)
            _g.SetBrushOrgEx(memory, 0, 0, None)
            done = _g.StretchBlt(
                memory, 0, 0, width, height, screen, left, top, wide, high, 0x00CC0020 | 0x40000000
            )
            if done:
                self._draw_cursor(memory, left, top, width / wide)
                _g.GdiFlush()
                size = width * height * 4
                mark = (zlib.crc32((ctypes.c_ubyte * size).from_address(bits.value)), size)
                image = b"" if mark == before else _encode(width, height, bits.value, 60)
                if len(image) > 600_000:
                    image = _encode(width, height, bits.value, 25)
            _g.SelectObject(memory, old)
            if not done:
                raise OSError("The screen cannot be read")
        finally:
            if picture:
                _g.DeleteObject(picture)
            _g.DeleteDC(memory)
            _u.ReleaseDC(None, screen)
        return Shot(width, height, mark, image)

    def _draw_cursor(self, memory: int, left: int, top: int, scale: float) -> None:
        cursor = _Cursor(ctypes.sizeof(_Cursor))
        if _u.GetCursorInfo(ctypes.byref(cursor)) and cursor.flags & 1 and cursor.cursor:
            x, y = int((cursor.at.x - left) * scale), int((cursor.at.y - top) * scale)
            _u.DrawIconEx(memory, x, y, cursor.cursor, 0, 0, 0, None, 0x0003)

    def _send(self, *items: _Input) -> None:
        batch = (_Input * len(items))(*items)
        _u.SendInput(len(items), batch, ctypes.sizeof(_Input))

    def mouse(self, x: float, y: float, flags: int, data: int) -> None:
        """``x`` and ``y`` are shares of the shown screen, whatever its size and scaling."""
        left, top, wide, high = self._area
        all_x, all_y, all_wide, all_high = (_u.GetSystemMetrics(i) for i in (76, 77, 78, 79))
        spot = left + min(max(x, 0.0), 1.0) * (wide - 1), top + min(max(y, 0.0), 1.0) * (high - 1)
        there = _Mouse(
            round((spot[0] - all_x) * 65535 / max(1, all_wide - 1)),
            round((spot[1] - all_y) * 65535 / max(1, all_high - 1)),
            data & 0xFFFFFFFF,
            0x0001 | 0x8000 | 0x4000 | flags,
        )
        self._send(_Input(0, _Either(mouse=there)))

    def release(self, flags: int) -> None:
        self._send(_Input(0, _Either(mouse=_Mouse(flags=flags))))

    def key(self, code: int, down: bool, extended: bool) -> None:
        flags = (0 if down else 0x0002) | (0x0001 if extended else 0)
        scan = _u.MapVirtualKeyW(code, 0)
        self._send(_Input(1, _Either(key=_Key(code, scan, flags))))

    def text(self, text: str) -> None:
        raw = text.encode("utf-16-le", "surrogatepass")
        for at in range(0, len(raw), 2):
            unit = int.from_bytes(raw[at : at + 2], "little")
            self._send(
                _Input(1, _Either(key=_Key(0, unit, 0x0004))),
                _Input(1, _Either(key=_Key(0, unit, 0x0004 | 0x0002))),
            )

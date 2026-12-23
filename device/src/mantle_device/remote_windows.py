"""The Windows pseudo console (ConPTY), through the system library alone."""

import ctypes
import msvcrt
import os
import shutil
import subprocess
import threading
from contextlib import suppress
from ctypes import wintypes as w
from pathlib import Path

from .remote import clean_environment

_ATTRIBUTE = 0x00020016  # PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE
_CREATE = 0x00080000 | 0x00000400  # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
_USE_HANDLES = 0x00000100
CHUNK = 64 * 1024


class _Size(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class _Startup(ctypes.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("reserved", w.LPWSTR),
        ("desktop", w.LPWSTR),
        ("title", w.LPWSTR),
        ("x", w.DWORD),
        ("y", w.DWORD),
        ("width", w.DWORD),
        ("height", w.DWORD),
        ("columns", w.DWORD),
        ("rows", w.DWORD),
        ("fill", w.DWORD),
        ("flags", w.DWORD),
        ("show", w.WORD),
        ("reserved2_size", w.WORD),
        ("reserved2", ctypes.c_void_p),
        ("stdin", w.HANDLE),
        ("stdout", w.HANDLE),
        ("stderr", w.HANDLE),
        ("attributes", ctypes.c_void_p),
    ]


class _Process(ctypes.Structure):
    _fields_ = [
        ("process", w.HANDLE),
        ("thread", w.HANDLE),
        ("pid", w.DWORD),
        ("tid", w.DWORD),
    ]


_k = ctypes.WinDLL("kernel32", use_last_error=True)
_k.CreatePipe.argtypes = [
    ctypes.POINTER(w.HANDLE),
    ctypes.POINTER(w.HANDLE),
    ctypes.c_void_p,
    w.DWORD,
]
_k.CreatePseudoConsole.argtypes = [_Size, w.HANDLE, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
_k.CreatePseudoConsole.restype = ctypes.c_long
_k.ResizePseudoConsole.argtypes = [w.HANDLE, _Size]
_k.ResizePseudoConsole.restype = ctypes.c_long
_k.ClosePseudoConsole.argtypes = [w.HANDLE]
_k.ClosePseudoConsole.restype = None
_k.InitializeProcThreadAttributeList.argtypes = [
    ctypes.c_void_p,
    w.DWORD,
    w.DWORD,
    ctypes.POINTER(ctypes.c_size_t),
]
_k.UpdateProcThreadAttribute.argtypes = [
    ctypes.c_void_p,
    w.DWORD,
    ctypes.c_size_t,
    ctypes.c_void_p,
    ctypes.c_size_t,
    ctypes.c_void_p,
    ctypes.c_void_p,
]
_k.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
_k.CreateProcessW.argtypes = [
    w.LPCWSTR,
    w.LPWSTR,
    ctypes.c_void_p,
    ctypes.c_void_p,
    w.BOOL,
    w.DWORD,
    ctypes.c_void_p,
    w.LPCWSTR,
    ctypes.c_void_p,
    ctypes.POINTER(_Process),
]
_k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
_k.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
_k.CloseHandle.argtypes = [w.HANDLE]


def _failed() -> OSError:
    return ctypes.WinError(ctypes.get_last_error())


def _shell() -> str:
    found = shutil.which("pwsh.exe") or shutil.which("powershell.exe")
    if found:
        return subprocess.list2cmdline([found, "-NoLogo"])
    return subprocess.list2cmdline([os.environ.get("COMSPEC", "cmd.exe")])


class ConPty:
    def __init__(self, folder: Path, cols: int, rows: int) -> None:
        there, write, read, here = (w.HANDLE() for _ in range(4))
        if not _k.CreatePipe(ctypes.byref(there), ctypes.byref(write), None, 0):
            raise _failed()
        if not _k.CreatePipe(ctypes.byref(read), ctypes.byref(here), None, 0):
            raise _failed()
        self._console = w.HANDLE()
        made = _k.CreatePseudoConsole(
            _Size(cols, rows), there, here, 0, ctypes.byref(self._console)
        )
        _k.CloseHandle(there)
        _k.CloseHandle(here)
        assert write.value is not None and read.value is not None
        # From here on the two descriptors own the pipe ends.
        self._in = msvcrt.open_osfhandle(write.value, os.O_BINARY)
        self._out = msvcrt.open_osfhandle(read.value, os.O_RDONLY | os.O_BINARY)
        self._ending = threading.Lock()
        self._ended = made != 0
        if made != 0:
            self._drop_pipes()
            raise OSError("No pseudo console")
        try:
            self._process = self._spawn(folder)
        except BaseException:
            self._finish()
            self._drop_pipes()
            raise
        threading.Thread(target=self._wait, name="mantle-shell", daemon=True).start()

    def _spawn(self, folder: Path) -> w.HANDLE:
        size = ctypes.c_size_t()
        _k.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        attributes = ctypes.create_string_buffer(size.value)
        if not _k.InitializeProcThreadAttributeList(attributes, 1, 0, ctypes.byref(size)):
            raise _failed()
        try:
            if not _k.UpdateProcThreadAttribute(
                attributes,
                0,
                _ATTRIBUTE,
                self._console,
                ctypes.sizeof(w.HANDLE),
                None,
                None,
            ):
                raise _failed()
            start = _Startup()
            start.cb = ctypes.sizeof(_Startup)
            # Empty standard handles: otherwise the shell would write to this client's own.
            start.flags = _USE_HANDLES
            start.attributes = ctypes.addressof(attributes)
            values = clean_environment()
            block = "".join(f"{k}={values[k]}\0" for k in sorted(values, key=str.upper)) + "\0"
            made = _Process()
            if not _k.CreateProcessW(
                None,
                ctypes.create_unicode_buffer(_shell()),
                None,
                None,
                False,
                _CREATE,
                ctypes.create_unicode_buffer(block, len(block)),
                str(folder),
                ctypes.byref(start),
                ctypes.byref(made),
            ):
                raise _failed()
        finally:
            _k.DeleteProcThreadAttributeList(attributes)
        _k.CloseHandle(made.thread)
        return w.HANDLE(made.process)

    def _wait(self) -> None:
        _k.WaitForSingleObject(self._process, 0xFFFFFFFF)
        self._finish()
        _k.CloseHandle(self._process)

    def _finish(self) -> None:
        """Closing the console ends what still runs in it, and then the output."""
        with self._ending:
            if self._ended:
                return
            self._ended = True
        _k.ClosePseudoConsole(self._console)

    def _drop_pipes(self) -> None:
        for name in ("_in", "_out"):
            fd = getattr(self, name)
            setattr(self, name, -1)
            if fd >= 0:
                with suppress(OSError):
                    os.close(fd)

    def read(self) -> bytes:
        try:
            data = os.read(self._out, CHUNK)
        except OSError:
            data = b""
        if not data:
            fd, self._out = self._out, -1
            if fd >= 0:
                with suppress(OSError):
                    os.close(fd)
        return data

    def write(self, data: bytes) -> None:
        # A terminal sends Return for Enter, also when text is pasted.
        while data:
            data = data[os.write(self._in, data[:4096]) :]

    def resize(self, cols: int, rows: int) -> None:
        with self._ending:
            if not self._ended:
                _k.ResizePseudoConsole(self._console, _Size(cols, rows))

    def close(self) -> None:
        self._finish()
        fd, self._in = self._in, -1
        if fd >= 0:
            with suppress(OSError):
                os.close(fd)

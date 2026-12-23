"""Keep black console windows off the screen on Windows.

A console program started by a process without a console gets a window of its own. Every program
the client starts is therefore created with ``NO_WINDOW``: it receives a console nobody sees, and
whatever it starts in turn shares that one.
"""

import subprocess
import sys

NO_WINDOW: int = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
_OURS = ("mantle", "python", "py.exe", "uv.exe", "uvx.exe", "uvw.exe")


def has_console() -> bool:
    """Whether somebody could be reading what this process prints."""
    if sys.platform != "win32":
        return True
    import ctypes

    return bool(ctypes.windll.kernel32.GetConsoleWindow())


def hide_own_console() -> bool:
    """Hide the window Windows opened for the client itself, as the logon task does.

    A window with a shell in it belongs to the person who typed the command and stays.
    """
    if sys.platform != "win32":
        return False
    import ctypes
    from ctypes import wintypes

    import psutil

    kernel = ctypes.WinDLL("kernel32")
    user = ctypes.WinDLL("user32")
    kernel.GetConsoleWindow.restype = wintypes.HWND
    user.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    window = kernel.GetConsoleWindow()
    if not window:
        return False
    attached = (wintypes.DWORD * 64)()
    count = kernel.GetConsoleProcessList(attached, len(attached))
    if not 0 < count <= len(attached):
        return False
    try:
        names = [psutil.Process(pid).name().casefold() for pid in attached[:count]]
    except psutil.Error:
        return False
    if not all(name.startswith(_OURS) for name in names):
        return False
    user.ShowWindow(window, 0)
    return True

"""How far a training is, read from the end of its log (0023 §3). No model is asked."""

import posixpath
import re

_NOT_BEST = r"(?<!best )(?<!best_)(?<!best-)(?<![A-Za-z0-9_])"
_OPEN = r"\s*[:=#]?\s*[\[(]?\s*"
_AT = re.compile(
    _NOT_BEST + r"ep(?:och)?" + _OPEN + r"(\d{1,6})(?![\d.]*\d)(?:\s*(?:/|of)\s*(\d{1,6}))?",
    re.IGNORECASE,
)
_TOTAL = re.compile(
    r"(?:--?|\b)(?:max[-_.]?|num[-_.]?|n[-_.]?|total[-_.]?|train\.)?epochs?[ =:]+(\d{1,6})\b"
    r"|--to[ =]+(\d{1,6})\b",
    re.IGNORECASE,
)
_GPUS = re.compile(
    r"(?:\bCUDA_VISIBLE_DEVICES=[\"']?|--gpu(?:[-_]ids?)?[ =]|\bcuda:)(\d{1,2}(?:,\d{1,2})*)(?![\d.])"
)
_CD = re.compile(r"""^\s*cd\s+("[^"]+"|'[^']+'|[^\s;&|]+)\s*(?:&&|;)""")
_FILE = r"""("[^"]+"|'[^']+'|[^\s;&|<>]+)"""
_REDIRECT = re.compile(r"(?<![0-9&>])(?:1|&)?>{1,2}\s*(?![&>])" + _FILE)
_TEE = re.compile(r"\|\s*tee\s+(?:-a\s+)?" + _FILE)


_SERVICE = re.compile(r"\bqueue\s+worker\b")


def is_service(command: str) -> bool:
    """A command that is meant to run for good, such as the queue worker of a device. It is no
    training: what its log says about epochs belongs to the runs it started."""
    return _SERVICE.search(command) is not None


def epoch_in(log: str) -> tuple[int, int | None] | None:
    """The epoch the log speaks of last, and how many there are when it says so."""
    found = None
    for found in _AT.finditer(log):
        pass
    if found is None:
        return None
    at, total = int(found[1]), int(found[2]) if found[2] else None
    return at, total if total and total >= at else None


def epochs_of(command: str) -> int | None:
    """How many epochs a command line asks for."""
    totals = [int(a or b) for a, b in _TOTAL.findall(command)]
    return totals[-1] if totals and totals[-1] > 0 else None


def gpus_of(command: str) -> tuple[int, ...]:
    """The GPUs a command line names. The device tells later which ones it really uses."""
    names = _GPUS.search(command)
    return tuple(sorted({int(n) for n in names[1].split(",")})) if names else ()


def workdir(command: str, cwd: str) -> str:
    """Where the command works: most start with ``cd``."""
    found = _CD.match(command)
    return place(cwd, found[1].strip("\"'")) if found else cwd


def log_of(command: str, cwd: str) -> str | None:
    """The file a command sends its output to, if it does so itself."""
    names = [m[1].strip("\"'") for m in (*_REDIRECT.finditer(command), *_TEE.finditer(command))]
    names = [name for name in names if not name.startswith("/dev/") and "$" not in name]
    return place(workdir(command, cwd), names[-1]) if names else None


def place(folder: str, name: str) -> str:
    """A path a command names, from the folder it works in."""
    if name.startswith(("/", "~", "\\")) or re.match(r"[A-Za-z]:[\\/]", name):
        return name
    return posixpath.normpath(posixpath.join(folder.replace("\\", "/"), name))

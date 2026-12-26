"""Session-scoped, device-local diagram authoring (0012 §5)."""

import base64
import json
import math
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from functools import cache
from importlib.resources import files
from pathlib import Path
from typing import Any

from . import browser
from .quiet import NO_WINDOW

PREFIX = "mantle.learning.visual."
WRITE = PREFIX + "write"
SUBMIT = PREFIX + "submit"
_LOCAL = ("ids", "check", "render", "sheet")
SNAPSHOT = PREFIX + "snapshot"
NAMES = {PREFIX + op for op in _LOCAL} | {SUBMIT, SNAPSHOT}
_SHARED = ("visuals.js", "check.js", "sheet.js", "recipes.js", "voice.js")
_RECIPES = (
    "compare",
    "pipeline",
    "treeLookup",
    "checkEach",
    "overwrite",
    "states",
    "transfer",
    "substitute",
    "curve",
    "zoom",
    "swap",
    "accumulate",
)
_MAX_TEXT = 512 * 1024
_MAX_PAGES = 4
_MAX_FILM = 6 * 1024 * 1024
_DESCRIPTION = {
    "ids": "List addressable ids, kinds and components. Use spec or recipe + data to expand a recipe into a spec.",
    "check": "Check the diagram and optional explanation locally. Returns up to 32 issues.",
    "render": "Preview one zero-based step locally as SVG text. Defaults to the final step.",
    "sheet": "Preview the captioned contact sheet locally as SVG text.",
    "snapshot": "Look at the diagram before handing it in: real pictures of every step, in the middle "
    "of its motion and at rest, at phone size. Compare them with your storyboard, fix what is wrong "
    "and look again, two rounds at most.",
    "submit": "Send one candidate to visual.write for final checks and owner review.",
}
_OBJ = {"type": "object"}
_FIELDS = {
    "ids": {"recipe": {"type": "string", "enum": list(_RECIPES)}, "data": _OBJ},
    "check": {"explanation": _OBJ},
    "render": {"params": _OBJ, "step": {"type": "integer", "minimum": 0, "maximum": 11}},
    "sheet": {"params": _OBJ},
    "snapshot": {"params": _OBJ},
}


@cache
def _assets() -> tuple[str, dict[str, str]]:
    package = files("mantle_device")
    worker = package.joinpath("visual_worker.mjs").read_text(encoding="utf8")
    source = package.joinpath("_visuals")
    if not source.is_dir():
        # Development checkout only. Never load modules from an agent's project directory.
        device = Path(__file__).resolve().parents[2]
        if device.name != "device" or not (device / "pyproject.toml").is_file():
            raise FileNotFoundError
        source = device.parent / "packages/mantle-visuals/src"
    return worker, {name: source.joinpath(name).read_text(encoding="utf8") for name in _SHARED}


def _node() -> Path:
    # In particular never resolve a Windows node.cmd or executable in the project.
    cwd = Path.cwd().resolve()
    for folder in os.get_exec_path():
        if not Path(folder).is_absolute():
            continue
        exe = (Path(folder) / ("node.exe" if os.name == "nt" else "node")).resolve()
        if (
            (cwd == Path(cwd.anchor) or not exe.is_relative_to(cwd))
            and exe.is_file()
            and os.access(exe, os.X_OK)
        ):
            return exe
    raise FileNotFoundError


def _run(node: Path, payload: str, limit: int = _MAX_TEXT) -> str:
    worker, sources = _assets()
    result = subprocess.run(
        [
            str(node),
            "--permission",
            "--no-addons",
            "--experimental-vm-modules",
            "--disable-proto=throw",
            "--disallow-code-generation-from-strings",
            "--max-old-space-size=64",
            "--input-type=module",
            "--eval",
            worker,
        ],
        cwd=node.parent,
        env={"SystemRoot": os.environ["SystemRoot"]} if os.name == "nt" else {},
        input=json.dumps([sources, payload], ensure_ascii=False).encode(),
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=4,
        check=True,
        creationflags=NO_WINDOW,
    )
    if not result.stdout or len(result.stdout) > limit:
        raise ValueError
    return result.stdout.decode()


@cache
def _probe(node: Path) -> bool:
    return _run(node, '["probe", {}]') == "ready"


def reserved(name: str) -> bool:
    # No accidental relay of preview inputs, unsupported media, or arbitrary JS tools.
    return (name.startswith(PREFIX) and name != WRITE) or name == "mantle.learning.asset.put"


def augment(catalog: dict[str, dict[str, Any]]) -> None:
    """The relay's live write schema is the only source of preview capabilities."""
    for name in list(catalog):
        if reserved(name):
            del catalog[name]
    schema = catalog.get(WRITE, {}).get("inputSchema")
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return
    try:
        if not _probe(_node()):
            return
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return
    # Without a browser on this device there are no pictures. The other checks still work.
    looks = ("snapshot",) if browser.usable() is not None else ()
    for op in (*_LOCAL, *looks, "submit"):
        inputs = schema
        if op != "submit":
            inputs = {
                "type": "object",
                "properties": {"spec": _OBJ, **_FIELDS[op]},
                "additionalProperties": False,
            }
            if op == "ids":
                inputs["oneOf"] = [{"required": ["spec"]}, {"required": ["recipe", "data"]}]
            else:
                inputs["required"] = ["spec"]
        catalog[PREFIX + op] = {
            "name": PREFIX + op,
            "description": _DESCRIPTION[op],
            "inputSchema": inputs,
        }


_SVG = "{http://www.w3.org/2000/svg}"
_SHAPES = frozenset(
    "svg g path circle ellipse line rect polygon polyline text tspan title desc defs "
    "marker pattern clipPath mask linearGradient radialGradient stop use animate "
    "animateTransform animateMotion mpath".split()
)
_LINK = "{http://www.w3.org/1999/xlink}href"
_RENDERED = _SHAPES | {
    "style",
    "filter",
    "feTurbulence",
    "feGaussianBlur",
    "feDisplacementMap",
    "feColorMatrix",
    "feComposite",
}
_UNSAFE = re.compile(r"\\|/\*|@|(?:url\s*\(|javascript:|data:|https?:|asset:)", re.I)


def _safe_svg(markup: str, *, generated: bool) -> None:
    """Check decoded XML on both sides. Only passive shapes, their own small animations and
    references to parts of the same picture."""
    if "<!" in markup or "<?" in markup:
        raise ValueError
    root = ET.fromstring(markup)
    if root.tag.removeprefix(_SVG) != "svg":
        raise ValueError
    for element in root.iter():
        tag = element.tag.removeprefix(_SVG)
        if tag not in (_RENDERED if generated else _SHAPES):
            raise ValueError
        if tag == "style" and (_UNSAFE.search(element.text or "") or len(element)):
            raise ValueError
        for name, value in element.items():
            if name.lower() == "href" or name == _LINK:
                if tag not in {"use", "mpath"} or not re.fullmatch(r"#[a-zA-Z][\w-]{0,64}", value):
                    raise ValueError
                continue
            if name.lower() == "attributename" and (
                not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9-]*", value)
                or value.lower().startswith("on")
                or value.lower() in {"href", "style", "src", "id", "class"}
            ):
                raise ValueError
            if name.lower().startswith(("{", "on")) or name.lower() == "src":
                raise ValueError
            if _UNSAFE.search(value) and not re.fullmatch(r"url\(#[a-zA-Z][\w-]{0,64}\)", value):
                raise ValueError


def _plain(value: object, depth: int = 0) -> None:
    if depth > 32:
        raise ValueError
    if isinstance(value, dict):
        for k, v in value.items():
            if k.lower() in {
                "__proto__",
                "prototype",
                "constructor",
                "module",
                "module_blob_id",
                "code",
                "script",
                "html",
                "href",
                "src",
            }:
                raise ValueError
            if k == "markup":
                if value.get("type") != "svg" or not isinstance(v, str):
                    raise ValueError
                _safe_svg(v, generated=False)
            else:
                _plain(v, depth + 1)
    elif isinstance(value, list):
        for item in value:
            _plain(item, depth + 1)
    elif isinstance(value, str) and re.search(
        r"\0|<\s*(?:script|iframe|foreignobject|img|object|embed|svg)|(?:https?|javascript|data|asset):",
        value,
        re.I,
    ):
        raise ValueError


def _payload(op: str, args: dict[str, Any]) -> str:
    raw = json.dumps([op, args], ensure_ascii=False, allow_nan=False)
    if len(raw.encode()) > 128 * 1024 or args.keys() - {"spec", *_FIELDS[op]}:
        raise ValueError
    _plain(args)
    if op == "ids" and set(args) == {"recipe", "data"}:
        if args["recipe"] not in _RECIPES or not isinstance(args["data"], dict):
            raise ValueError
        return raw
    if "recipe" in args or "data" in args or not isinstance(args.get("spec"), dict):
        raise ValueError
    if not isinstance(args.get("explanation", {}), dict):
        raise ValueError
    step = args.get("step", 0)
    if type(step) is not int or not 0 <= step < 12:
        raise ValueError
    params = args.get("params", {})
    if (
        not isinstance(params, dict)
        or len(params) > 16
        or not all(
            re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,31}", key)
            and (type(v) in (int, float, bool) and math.isfinite(v))
            for key, v in params.items()
        )
    ):
        raise ValueError
    return raw


_HINTS = {
    "missing_id": ("Unknown element", "Use ids to inspect available targets"),
    "dup_id": ("Duplicate element id", "Use unique ids"),
    "steps_mismatch": ("Inconsistent explanation", "Explain each step"),
    "sanitized": ("Unsafe SVG", "Use passive SVG elements and local paint"),
    "long_caption": ("Caption too long", "Keep each caption under 60 characters"),
    "overlap": ("Overlapping elements", "Move one, or hide the old one in this step"),
    "component": (
        "This component cannot be drawn",
        "Check the {} expressions and field types. No < > & or quotes inside 'words'",
    ),
    "motion": (
        "Incomplete motion",
        "send [{from,to,text}], move [{id,to}] or [{id,by}], morph [{from,to}], camera id or all",
    ),
    "no_change": ("Nothing changes in this step", "Act it out or merge it with the step before"),
    "told_not_shown": (
        "The caption tells of a change that the picture does not show",
        "Use send, move, morph, hide or a value that follows {step}",
    ),
    "jump": ("An element jumps to another place", "Use move, or keep it where it is"),
    "too_busy": ("Too much moves at once", "Split the step"),
    "final_camera": ("The last step does not show the whole picture", "Set camera to all"),
    "slideshow": (
        "Things only appear and light up",
        "Act out the key step: who sends what where, what turns into what",
    ),
    "story": ("No complete storyboard", "Write spec.story: idea, example, beats"),
    "story_steps": ("Storyboard and steps differ in number", "One beat for each step"),
    "small_text": ("Drawn text is too small", "Use font sizes 12 to 15"),
}


def _issues(raw: str) -> str:
    results = []
    for level, code, path in json.loads(raw):
        if level not in ("error", "warn") or not re.fullmatch(r"[a-z_]{1,40}", code):
            raise ValueError
        if not re.fullmatch(r"[a-zA-Z0-9_.\[\]]{1,80}", path):
            path = "spec"
        message, hint = _HINTS.get(code, (code.replace("_", " "), "Review the indicated field"))
        results.append(
            {"level": level, "code": code, "path": path, "message": message, "hint": hint}
        )
    return json.dumps(results)


def preview(name: str, args: dict[str, Any]) -> str:
    op = name.removeprefix(PREFIX)
    if op not in _LOCAL:
        raise ValueError
    raw = _run(_node(), _payload(op, args))
    if op in {"sheet", "render"}:
        _safe_svg(raw, generated=True)
    elif op == "check":
        return _issues(raw)
    else:
        # Recipe titles and IDs are untrusted text, even in a JSON result.
        return raw.replace("<", r"\u003c").replace(">", r"\u003e")
    return raw


def snapshot(args: dict[str, Any]) -> list[dict[str, str]]:
    """Every step as real pictures, as MCP content. They never leave the device."""
    program = browser.usable()
    if program is None:
        raise ValueError
    pages = json.loads(_run(_node(), _payload("snapshot", args), _MAX_FILM))
    if not isinstance(pages, list) or not 1 <= len(pages) <= _MAX_PAGES:
        raise ValueError
    content = []
    for number, svg in enumerate(pages, 1):
        size = re.match(r'<svg [^>]*?width="(\d{1,4})" height="(\d{1,4})"', svg)
        if size is None:
            raise ValueError
        _safe_svg(svg, generated=True)
        image = browser.picture(program, svg, int(size[1]), int(size[2]))
        content += [
            {"type": "text", "text": f"Page {number} of {len(pages)}"},
            {"type": "image", "data": base64.b64encode(image).decode(), "mimeType": "image/png"},
        ]
    return content

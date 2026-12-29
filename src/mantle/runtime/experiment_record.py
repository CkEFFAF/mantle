"""What a bot says about an experiment it starts, and what the device adds (0023 §2).

Whoever starts a training in a research project names its record in the same call. The archive
entry, its sources, the code it runs and the run itself are then written by Mantle, so none of
that depends on the bot remembering it afterwards.
"""

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, cast
from uuid import UUID

from pydantic import JsonValue

from mantle.core.protocol import JsonObject
from mantle.substrate.research_automation_protocol import MAX_LOOKS
from mantle.substrate.research_protocol import BRIEF, IDEA_SLUG, VARIANT_SLUG
from mantle.substrate.research_records_protocol import InvalidExpRecord, check_expect

from .protocol import DeviceView
from .tools import ToolContext, ToolError

SAY_WHICH = (
    "This is a research project, so a background command must say what it is. If it trains or "
    "evaluates a model as an experiment, fill in `experiment`: the idea and variant it belongs "
    "to, why it is run, which findings or documents it comes from, and the files it runs. "
    "Mantle then writes the experiment record, and the script logs into it with the SDK "
    "(mantle device sdk guide). For anything else (download, build, copying, "
    "statistics) set not_experiment=true."
)
_COMMIT = re.compile(r"[0-9a-f]{40}")


def _text(limit: int, about: str) -> JsonObject:
    return {"type": "string", "minLength": 1, "maxLength": limit, "description": about}


EXPERIMENT_SCHEMA: JsonObject = {
    "type": "object",
    "description": "The experiment this starts. Mantle writes its record: idea, variant, sources, "
    "code version and the run. A variant that exists gets another run and is not changed. Keep "
    "each text to a sentence or two: what a finding or document already says is named in `from`, "
    "not written again. The script logs its own metrics and events: `import mantle_sdk as mantle`, "
    "`mantle.init(project=..., config=..., required=False)`, `mantle.log({...}, step=epoch)`. "
    "Started here it needs no address and no token. Add these lines to a script that lacks them; "
    "`mantle device sdk guide` prints all calls. Mark the code that is the idea with "
    "`mantle.core`, and test with `mantle.probe` whether the idea itself works.",
    "properties": {
        "idea": _text(
            48, "Slug of the idea it tests, such as edge-aware. New ones need idea_title"
        ),
        "idea_title": _text(
            120, "Only for an idea that does not exist yet, in the user's language"
        ),
        "variant": _text(48, "Slug of the variant, such as orient-only"),
        "title": _text(120, "What this variant is, in the user's language"),
        "parent": _text(
            97,
            "The variant this change was made on, whichever idea it is in: its slug, or "
            "idea/variant for another idea. The score counts only what is gained over it, so name "
            "the version whose code and config you started from, not the project's first control",
        ),
        "change": _text(
            BRIEF["change_summary"],
            "What differs from the parent or baseline, such as lr 1e-3 → 1e-4",
        ),
        "why": _text(300, "In one or two sentences: the question, and what result would decide it"),
        "from": {
            "type": "array",
            "maxItems": 12,
            "items": {"type": "string", "minLength": 1, "maxLength": 160},
            "description": "Where it comes from, by ref: F-01 (finding, phenomenon, problem), D-04, "
            "C-02, paper:ID, or another idea or idea/variant. Empty only if nothing is on record",
        },
        "files": {
            "type": "array",
            "maxItems": 16,
            "items": {"type": "string", "minLength": 1, "maxLength": 400},
            "description": "The entry script, config and changed source files, relative to cwd",
        },
        "expect": {
            "type": "array",
            "maxItems": 12,
            "description": "Written before it runs and kept as written: what each metric should do. "
            "Needed for a variant with a parent. Name the one that decides (main), those the idea "
            "aims at (target), those that tell where a gain comes from (locate) and those that must "
            "not get worse (guard). A probe of the idea itself counts too, by the name it is logged "
            "under, such as probe/contact/shuffle/mR_50",
            "items": {
                "type": "object",
                "properties": {
                    "metric": _text(160, "The name it is logged under, such as val/mR_50"),
                    "dir": {
                        "type": "string",
                        "enum": ["up", "down", "flat", "hold"],
                        "description": "better, worse, unchanged, not worse",
                    },
                    "role": {"type": "string", "enum": ["main", "target", "locate", "guard"]},
                    "min": {"type": "number", "description": "It must be at least this"},
                    "max": {"type": "number", "description": "It must be at most this"},
                    "against": _text(16, "parent (default) or a baseline such as B-01"),
                    "why": _text(200, "Why the change should do that"),
                },
                "required": ["metric", "role", "why"],
                "additionalProperties": False,
            },
        },
        "log": _text(1024, "File the training writes its progress to, when not its own output"),
        "epochs": {"type": "integer", "minimum": 1, "maximum": 1_000_000},
        "look_at": {
            "type": "array",
            "maxItems": MAX_LOOKS,
            "items": {"type": "integer", "minimum": 1, "maximum": 1_000_000},
            "description": "Epochs at which you are woken to judge whether going on is worth the "
            "GPU, around where this kind of training usually converges. Without it the owner's "
            "setting counts",
        },
    },
    "required": ["idea", "variant", "title", "change", "why", "from", "files"],
    "additionalProperties": False,
}


@dataclass(frozen=True, slots=True)
class Plan:
    idea: str
    variant: str
    title: str
    change: str
    why: str
    sources: tuple[str, ...]
    files: tuple[str, ...]
    idea_title: str = ""
    parent: str = ""
    log: str = ""
    epochs: int | None = None
    expect: JsonObject = field(default_factory=dict)
    look_at: tuple[int, ...] = ()


@dataclass(frozen=True, slots=True)
class Code:
    """What git says about the folder the command works in."""

    root: str
    commit: str
    branch: str
    dirty: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Started:
    label: str
    command: str
    cwd: str
    device: DeviceView
    at: datetime
    code: Code | None = None
    gpus: tuple[int, ...] = ()
    gpu_name: str | None = None


@dataclass(frozen=True, slots=True)
class Recorded:
    run_id: UUID
    variant_id: UUID
    ref: str
    notes: tuple[str, ...] = ()
    """What is missing from the record, for the bot to add."""


class Recorder(Protocol):
    def project(self, call: ToolContext) -> str | None:
        """The research project this work belongs to."""
        ...

    async def check(self, call: ToolContext, scope: str, plan: Plan) -> None:
        """Raise ``ToolError`` for a plan that cannot be recorded, before anything starts."""
        ...

    async def record(
        self, call: ToolContext, scope: str, plan: Plan, started: Started
    ) -> Recorded: ...

    async def context(self, call: ToolContext, scope: str, made: Recorded) -> JsonObject:
        """What the SDK in the script is told: where it belongs, stop rules and references."""
        ...

    async def over(self, call: ToolContext, run_id: UUID, status: str) -> None:
        """The command of this run had ended before it was recorded."""
        ...

    async def drop(self, call: ToolContext, run_id: UUID) -> None:
        """The device did not start it."""
        ...


def plan_of(raw: JsonValue) -> Plan:
    said = cast(Mapping[str, JsonValue], raw)

    def text(key: str) -> str:
        return " ".join(str(said.get(key) or "").split()) if key != "why" else str(said[key])

    def items(key: str) -> tuple[str, ...]:
        found = said.get(key)
        clean = [
            str(v).strip().removeprefix("[[").removesuffix("]]") for v in cast(list[str], found)
        ]
        return tuple(dict.fromkeys(v for v in clean if v))

    if not IDEA_SLUG.fullmatch(text("idea")):
        raise ToolError("experiment.idea is a slug: lower-case letters, digits and hyphens")
    idea, _, parent = text("parent").rpartition("/")
    for key, slug in (("variant", text("variant")), ("parent", parent)):
        if slug and not VARIANT_SLUG.fullmatch(slug):
            raise ToolError(
                f"experiment.{key} is a slug: lower-case letters, digits, . and hyphens"
            )
    if "/" in text("parent") and not (IDEA_SLUG.fullmatch(idea) and parent):
        raise ToolError("experiment.parent is a variant's slug, or idea/variant")
    expect: JsonObject = {}
    for row in cast(list[dict[str, JsonValue]], said.get("expect") or []):
        name = str(row["metric"]).strip()
        if not {"dir", "min", "max"} & set(row):
            raise ToolError(f"experiment.expect: say dir, min or max for {name}")
        expect[name] = {k: v for k, v in row.items() if k != "metric"}
    try:
        check_expect(expect)
    except InvalidExpRecord:
        raise ToolError("experiment.expect is not valid") from None
    epochs = said.get("epochs")
    return Plan(
        text("idea"),
        text("variant"),
        text("title"),
        text("change"),
        text("why").strip(),
        items("from"),
        items("files"),
        text("idea_title"),
        text("parent"),
        text("log"),
        epochs if isinstance(epochs, int) else None,
        expect,
        tuple(sorted({n for n in cast(list[int], said.get("look_at") or [])})),
    )


type Ask = Callable[[list[str], str], Awaitable[str | None]]
"""Run a program in a folder of the device; its output, or ``None`` when it failed."""


async def code_of(ask: Ask, folder: str) -> Code | None:
    """The version of the code in ``folder``. ``None`` where git does not keep it."""
    head = await ask(
        ["git", "rev-parse", "--show-toplevel", "HEAD", "--abbrev-ref", "HEAD"], folder
    )
    lines = (head or "").splitlines()
    if len(lines) != 3 or not _COMMIT.fullmatch(lines[1]):
        return None
    changed = await ask(
        ["git", "-c", "core.quotepath=off", "status", "--porcelain", "--untracked-files=no"], folder
    )
    dirty = [line[3:].split(" -> ")[-1].strip('"') for line in (changed or "").splitlines()]
    return Code(lines[0], lines[1], lines[2][:200], tuple(p for p in dirty if p)[:50])

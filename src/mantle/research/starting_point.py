"""Which experiment a change says it was made on (0024 §2.6).

A score is worth something only against the version the change was made on. Whoever starts an
experiment often writes that in the change ("在 obj-encoder/geoenc-s2020 上只加 …") and leaves the
field empty. Only phrases that say "built on" count: a name that is merely mentioned, or a short
name that several ideas use, is no answer.
"""

import re
from collections.abc import Iterable, Mapping
from uuid import UUID

_NAME = r"\[{0,2}(?P<name>[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)?)\]{0,2}"
_SAYS = re.compile(
    "|".join(
        part.replace("NAME", _NAME.replace("?P<name>", f"?P<n{i}>"))
        for i, part in enumerate(
            (
                r"在\s*NAME\s*(?:的)?\s*(?:默认)?(?:配置|基础)?\s*(?:之)?上",
                r"(?:底座(?:和对照)?|起点)\s*(?:是|为|[:：])?\s*NAME",
                r"(?:基于|同|叠加在)\s*NAME",
                r"相对\s*NAME\s*只",
                r"[与和]\s*NAME\s*(?:的配置)?相同",
                r"\b(?:on top of|based on|same as|built on)\s+NAME",
            )
        )
    ),
    re.IGNORECASE,
)


def _plain(name: str) -> str:
    return name.casefold().replace("_", "-").rstrip(".-")


def said_start(change: str, idea: str, known: Mapping[str, UUID]) -> UUID | None:
    """The variant ``change`` says it starts from. ``known`` maps ``idea/variant`` to its id; a
    short name is looked up in ``idea`` first, then in the project if only one idea has it."""
    full = {_plain(ref): key for ref, key in known.items()}
    short: dict[str, list[UUID]] = {}
    for ref, key in full.items():
        short.setdefault(ref.split("/", 1)[1], []).append(key)
    for hit in _SAYS.finditer(change):
        name = _plain(next(g for g in hit.groups() if g))
        if "/" in name:
            found = full.get(name)
        else:
            same = short.get(name, [])
            found = full.get(f"{_plain(idea)}/{name}") or (same[0] if len(same) == 1 else None)
        if found is not None:
            return found
    return None


def named(rows: Iterable[tuple[str, Iterable[tuple[str, UUID]]]]) -> dict[str, UUID]:
    return {f"{idea}/{slug}": key for idea, variants in rows for slug, key in variants}

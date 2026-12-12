"""Compare matched local replays. Private answers stay in the reviewer's two files."""

import hmac
import json
import os
import secrets
from collections.abc import Callable, Iterator
from importlib import import_module
from pathlib import Path
from statistics import median
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError

from .writer import EvaluationInputError

SESSIONS = 50
type Render = Callable[[dict[str, JsonValue]], tuple[str, str, list[dict[str, str]]]]
type Count = Callable[[str], int]


class Turn(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, str_strip_whitespace=False)
    session_id: str = Field(min_length=1, max_length=256)
    turn_id: str = Field(min_length=1, max_length=256)
    octopus_revision: str = Field(pattern=r"^[0-9a-f]{40}$")
    model: str = Field(min_length=1, max_length=256)
    octopus_messages: list[dict[str, JsonValue]] = Field(min_length=2)
    mantle_request: dict[str, JsonValue]
    mantle_messages: list[dict[str, str]] = Field(min_length=2)
    octopus_answer: str = Field(min_length=1)
    mantle_answer: str = Field(min_length=1)


def _canonical(value: object) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def tokenizer(path: Path) -> Count:
    try:
        encoder = import_module("tokenizers").Tokenizer.from_file(str(path))
        encoder.no_truncation()
        encoder.no_padding()
    except Exception as exc:
        raise EvaluationInputError(
            "Cannot load the local tokenizer, check the eval extra and tokenizer file"
        ) from exc

    def count(text: str) -> int:
        return len(encoder.encode(text, add_special_tokens=False).ids)

    return count


def _turns(path: Path) -> Iterator[Turn]:
    with path.open("rb") as fp:
        for number, line in enumerate(fp, 1):
            try:
                yield Turn.model_validate_json(line)
            except ValidationError as exc:
                raise EvaluationInputError(f"Invalid replay on line {number}") from exc


class Ballot(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    id: str
    question: str
    left: str
    right: str
    choice: Literal["left", "right", "tie"] | None = None


def _review(
    replay: Path, secret: bytes, render: Render, count: Count
) -> tuple[list[Ballot], dict[str, str], dict[str, object]]:
    # Sample one round per session uniformly by keyed priorities. Bind the
    # ballot to the whole recording, including turns outside the sample.
    seen = set()
    cohort = None
    selected: dict[str, tuple[bytes, Turn, str]] = {}
    original = []
    compiled = []
    digest = hmac.new(secret, digestmod="sha256")
    for item in _turns(replay):
        ident = (item.session_id, item.turn_id)
        if ident in seen or not all(
            v.strip() for v in (*ident, item.model, item.octopus_answer, item.mantle_answer)
        ):
            raise EvaluationInputError("Duplicate or missing comparison data")
        seen.add(ident)
        try:
            owner, query, messages = render(item.mantle_request)
        except (ValueError, TypeError, KeyError, OverflowError) as exc:
            raise EvaluationInputError("Invalid Mantle compiler input") from exc
        current = (owner, item.octopus_revision, item.model)
        if cohort is not None and current != cohort:
            raise EvaluationInputError("Mixed accounts, versions or answer models")
        cohort = current
        last = item.octopus_messages[-1]
        if (
            last.get("role") != "user"
            or last.get("content") != query
            or not query.strip()
            or not messages
            or messages[-1]["role"] != "user"
            or messages != item.mantle_messages
            or not any(message.get("role") == "system" for message in item.octopus_messages)
        ):
            raise EvaluationInputError("The recorded prompts do not describe the same user turn")
        original.append(count(_canonical(item.octopus_messages)))
        compiled.append(count(_canonical(messages)))
        digest.update(_canonical(item.model_dump(mode="json")).encode() + b"\n")
        priority = hmac.digest(secret, _canonical(ident).encode(), "sha256")
        if item.session_id not in selected or priority < selected[item.session_id][0]:
            selected[item.session_id] = (priority, item, query)
        if len(selected) > SESSIONS:
            raise EvaluationInputError("Expected exactly 50 different imported sessions")
    if len(selected) != SESSIONS or min(original + compiled) <= 0:
        raise EvaluationInputError(
            "Expected exactly 50 different imported sessions with nonempty prompts"
        )
    records = []
    mapping = {}
    for priority, item, query in sorted(selected.values(), key=lambda pair: pair[0]):
        key = hmac.digest(secret, digest.digest() + priority, "sha256").hex()
        left = hmac.digest(secret, b"side" + priority, "sha256")[0] % 2 == 0
        mapping[key] = "left" if left else "right"
        records.append(
            Ballot(
                id=key,
                question=query,
                left=item.mantle_answer if left else item.octopus_answer,
                right=item.octopus_answer if left else item.mantle_answer,
            )
        )
    before, after = median(original), median(compiled)
    return (
        records,
        mapping,
        {
            "suite": "octopus",
            "sessions": SESSIONS,
            "turns": len(seen),
            "octopus_median": before,
            "mantle_median": after,
            "reduction": 1 - after / before,
            "token_target": after * 10 <= before * 7,
        },
    )


def _private(path: Path, value: bytes) -> None:
    descriptor = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600)
    with os.fdopen(descriptor, "wb") as fp:
        fp.write(value)


def prepare(replay: Path, ballot: Path, key: Path, render: Render, count: Count) -> None:
    secret = secrets.token_bytes(32)
    rows, _, _ = _review(replay, secret, render, count)
    _private(key, secret)
    try:
        _private(ballot, ("\n".join(row.model_dump_json() for row in rows) + "\n").encode())
    except OSError:
        key.unlink(missing_ok=True)
        raise


def compare(
    replay: Path, ballot: Path, key: Path, render: Render, count: Count
) -> dict[str, object]:
    secret = key.read_bytes()
    if len(secret) != 32:
        raise EvaluationInputError("Invalid blind evaluation key")
    rows, mapping, report = _review(replay, secret, render, count)
    expected = {r.id: r for r in rows}
    wins = ties = losses = 0
    with ballot.open("rb") as fp:
        for line in fp:
            try:
                row = Ballot.model_validate_json(line)
            except ValidationError as exc:
                raise EvaluationInputError("Invalid blind evaluation ballot") from exc
            if not row.choice or row.model_copy(update={"choice": None}) != expected.pop(
                row.id, None
            ):
                raise EvaluationInputError("Incomplete, duplicate or modified ballot")
            if row.choice == "tie":
                ties += 1
            elif row.choice == mapping[row.id]:
                wins += 1
            else:
                losses += 1
    if expected:
        raise EvaluationInputError("Missing blind evaluation decisions")
    quality = wins + ties >= losses
    return {
        **report,
        "wins": wins,
        "ties": ties,
        "losses": losses,
        "quality_target": quality,
        "passed": quality and report["token_target"],
    }

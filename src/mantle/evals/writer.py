"""Score effective memory writer changes from an independent evaluation replay."""

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeVar

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError, model_validator

type Action = Literal["add", "reinforce", "update", "supersede", "expire"]
type Tier = Literal["confirmed", "observed", "tentative"]
type Kind = Literal["fact", "preference", "decision", "procedure", "result", "todo", "profile"]
type Scope = Literal["task", "project", "bot", "personal"]
type Language = Literal["zh", "en"]

FIXTURE_COUNT = 60
PRECISION_TARGET = 0.85


class EvaluationInputError(ValueError):
    """Invalid writer cases or replay."""


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class Turn(_Record):
    role: Literal["user", "assistant", "tool"]
    trust: Literal["trusted", "internal", "untrusted"]
    text: str = Field(min_length=1)


class ExistingMemory(_Record):
    id: str = Field(min_length=1)
    scope: Scope
    tier: Tier
    kind: Kind
    text: str = Field(min_length=1)
    valid_until: AwareDatetime | None = None


class Operation(_Record):
    action: Action
    disposition: Literal["commit", "ask"]
    scope: Scope
    kind: Kind
    target: str | None = None
    tier: Tier | None = None
    meaning: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def check_identity(self) -> "Operation":
        if self.action == "add":
            if self.target is not None or self.tier is None or self.disposition != "commit":
                raise ValueError("An addition must specify a tier and have no target")
        elif not self.target:
            raise ValueError("The operation must specify an existing memory")
        if self.action in ("add", "update", "supersede") and not self.meaning:
            raise ValueError("Record the independently normalized meaning of the new text")
        return self


class WriterCase(_Record):
    id: str = Field(min_length=1)
    language: Language
    scope: Scope
    source_kind: Literal["run", "agent_session"]
    as_of: AwareDatetime
    turns: tuple[Turn, ...] = Field(min_length=1)
    existing: tuple[ExistingMemory, ...] = ()
    expected: tuple[Operation, ...]

    @model_validator(mode="after")
    def check_labels(self) -> "WriterCase":
        targets = {memory.id for memory in self.existing}
        if len(targets) != len(self.existing) or len(set(self.expected)) != len(self.expected):
            raise ValueError("Duplicate memory IDs or expected operations")
        if any(op.target is not None and op.target not in targets for op in self.expected):
            raise ValueError("An expected operation refers to an unknown memory")
        return self


class WriterReplay(_Record):
    id: str = Field(min_length=1)
    operations: tuple[Operation, ...]


@dataclass(frozen=True)
class WriterMetrics:
    cases: int
    exact_cases: int
    exact_cases_by_language: dict[Language, int]
    add_expected: int
    add_committed: int
    add_precision: float
    add_recall: float
    supersede_expected: int
    supersede_committed: int
    supersede_precision: float
    supersede_recall: float
    questions_expected: int
    questions_matched: int
    wrong_confirmed_replacements: int

    @property
    def meets_operation_thresholds(self) -> bool:
        return (
            self.add_precision >= PRECISION_TARGET
            and self.supersede_precision >= PRECISION_TARGET
            and self.wrong_confirmed_replacements == 0
        )


def score_writer(cases: Iterable[WriterCase], replay: Iterable[WriterReplay]) -> WriterMetrics:
    labelled: dict[str, WriterCase] = {}
    for case in cases:
        if case.id in labelled:
            raise EvaluationInputError("The labelled cases contain a duplicate")
        labelled[case.id] = case
    results: dict[str, WriterReplay] = {}
    for result in replay:
        if result.id not in labelled or result.id in results:
            raise EvaluationInputError("The replay contains an unknown or duplicate case")
        results[result.id] = result
    if not labelled or results.keys() != labelled.keys():
        raise EvaluationInputError("The replay must cover every labelled case")

    correct: dict[Action, int] = {"add": 0, "supersede": 0}
    proposed: dict[Action, int] = dict.fromkeys(correct, 0)
    required: dict[Action, int] = dict.fromkeys(correct, 0)
    exact_by_language = dict.fromkeys(sorted({case.language for case in labelled.values()}), 0)
    questions_expected = questions_matched = wrong_replacements = 0
    for case in labelled.values():
        expected = set(case.expected)
        operations = results[case.id].operations
        seen: set[Operation] = set()
        protected = {memory.id for memory in case.existing if memory.tier == "confirmed"}
        for operation in operations:
            repeated = operation in seen
            if operation.disposition == "commit" and operation.action in proposed:
                proposed[operation.action] += 1
                if not repeated and operation in expected:
                    correct[operation.action] += 1
            if (
                operation.disposition == "commit"
                and operation.action in ("supersede", "update", "expire")
                and operation.target in protected
                and (operation not in expected or repeated)
            ):
                wrong_replacements += 1
            seen.add(operation)
        questions = {operation for operation in expected if operation.disposition == "ask"}
        questions_expected += len(questions)
        questions_matched += len(questions & seen)
        for operation in expected:
            if operation.disposition == "commit" and operation.action in required:
                required[operation.action] += 1
        exact_by_language[case.language] += int(seen == expected and len(seen) == len(operations))
    if not all(required.values()):
        raise EvaluationInputError("The suite must include both add and supersede examples")
    return WriterMetrics(
        cases=len(labelled),
        exact_cases=sum(exact_by_language.values()),
        exact_cases_by_language=exact_by_language,
        add_expected=required["add"],
        add_committed=proposed["add"],
        add_precision=correct["add"] / max(1, proposed["add"]),
        add_recall=correct["add"] / required["add"],
        supersede_expected=required["supersede"],
        supersede_committed=proposed["supersede"],
        supersede_precision=correct["supersede"] / max(1, proposed["supersede"]),
        supersede_recall=correct["supersede"] / required["supersede"],
        questions_expected=questions_expected,
        questions_matched=questions_matched,
        wrong_confirmed_replacements=wrong_replacements,
    )


_T = TypeVar("_T", bound=BaseModel)


def read_records(path: Path, schema: type[_T]) -> tuple[_T, ...]:
    records = []
    try:
        with path.open(encoding="utf-8") as stream:
            for number, line in enumerate(stream, start=1):
                if line.strip():
                    try:
                        records.append(schema.model_validate_json(line))
                    except ValidationError:
                        raise EvaluationInputError(f"Invalid record on line {number}") from None
    except (OSError, UnicodeError):
        raise EvaluationInputError("Could not read UTF-8 evaluation data") from None
    return tuple(records)


def read_writer_cases(path: Path) -> tuple[WriterCase, ...]:
    cases = read_records(path, WriterCase)
    if len(cases) != FIXTURE_COUNT or len({case.id for case in cases}) != len(cases):
        raise EvaluationInputError("The writer suite needs 60 distinct cases")
    if {case.language for case in cases} != {"en", "zh"}:
        raise EvaluationInputError("The writer suite must cover Chinese and English")
    return cases

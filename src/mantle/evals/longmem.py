"""Pinned, offline session retrieval probe. Labels never reach the ranker."""

import asyncio
import hashlib
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any, BinaryIO
from urllib.request import urlopen
from uuid import NAMESPACE_URL, uuid5

import ijson  # type: ignore[import-untyped]

from mantle.core.protocol import Clock
from mantle.substrate.evaluations_protocol import WeeklyScore, WeeklyStore
from mantle.substrate.jobs_protocol import Job

from .writer import EvaluationInputError

REVISION = "98d7416c24c778c2fee6e6f3006e7a073259d48f"
DIGEST = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
SIZE = 277_383_467
URL = f"https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/{REVISION}/longmemeval_s_cleaned.json"
PROTOCOL = "longmemeval-s-120-v1"
TYPES = (
    "single-session-user",
    "single-session-assistant",
    "single-session-preference",
    "temporal-reasoning",
    "knowledge-update",
    "multi-session",
)
PER_TYPE = 20
COUNT = PER_TYPE * len(TYPES)
REFERENCE_PPM = 684_583  # Frozen with the ranking code on 0a31e30.
_WORD = re.compile(r"[a-z0-9]+")
type Rank = Callable[[str, tuple[str, ...], tuple[int, ...]], tuple[int, ...]]


def _check(fp: BinaryIO) -> None:
    if fp.seek(0, 2) != SIZE:
        raise EvaluationInputError("Wrong LongMemEval file size")
    fp.seek(0)
    digest = hashlib.sha256()
    while chunk := fp.read(1024 * 1024):
        digest.update(chunk)
    if digest.hexdigest() != DIGEST:
        raise EvaluationInputError("Wrong LongMemEval file digest")
    fp.seek(0)


def download(path: Path) -> None:
    """An explicit download is the only network path. Never replace existing files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x+b") as out:
            try:
                with urlopen(URL, timeout=90) as response:
                    while chunk := response.read(1024 * 1024):
                        if out.tell() + len(chunk) > SIZE:
                            raise EvaluationInputError(
                                "LongMemEval download exceeds the pinned size"
                            )
                        out.write(chunk)
                _check(out)
            except BaseException:
                out.close()
                path.unlink(missing_ok=True)
                raise
    except OSError as exc:
        raise EvaluationInputError("Cannot download LongMemEval to a new file") from exc


@dataclass(frozen=True, slots=True)
class Probe:
    query: str
    sessions: tuple[str, ...]
    expected: frozenset[int]


def _select(rows: Iterable[dict[str, Any]]) -> frozenset[str]:
    strata: dict[str, list[str]] = defaultdict(list)
    for row in rows:
        key = row["question_id"]
        ids = row["haystack_session_ids"]
        # A duplicate session ID makes the ground truth ambiguous.
        if not key.endswith("_abs") and len(set(ids)) == len(ids):
            strata[row["question_type"]].append(key)
    selected = frozenset(
        key
        for kind in TYPES
        for key in sorted(strata[kind], key=lambda k: hashlib.sha256(k.encode()).digest())[
            :PER_TYPE
        ]
    )
    if len(selected) != COUNT:
        raise EvaluationInputError("Incomplete LongMemEval strata")
    return selected


def _probes(fp: BinaryIO) -> Iterator[Probe]:
    _check(fp)
    selected = _select(ijson.items(fp, "item"))
    fp.seek(0)
    for row in ijson.items(fp, "item"):
        if row["question_id"] not in selected:
            continue
        ids = row["haystack_session_ids"]
        expected = frozenset(ids.index(session) for session in row["answer_session_ids"])
        sessions = tuple(
            "\n".join(turn["content"] for turn in session) for session in row["haystack_sessions"]
        )
        if not expected or len(sessions) != len(ids):
            raise EvaluationInputError("Invalid LongMemEval evidence")
        yield Probe(row["question"], sessions, expected)


def lexical(query: str, sessions: tuple[str, ...]) -> tuple[int, ...]:
    """BM25 candidate adapter for full transcripts, without embeddings or generated summaries."""
    terms = set(_WORD.findall(query.casefold()))
    documents = []
    frequency: Counter[str] = Counter()
    for session in sessions:
        words = _WORD.findall(session.casefold())
        hits = Counter(word for word in words if word in terms)
        frequency.update(hits.keys())
        documents.append((len(words), hits))
    size = len(documents)
    mean = sum(length for length, _ in documents) / max(1, size) or 1
    weights = {word: math.log(1 + (size - n + 0.5) / (n + 0.5)) for word, n in frequency.items()}
    scores = []
    for i, (length, hits) in enumerate(documents):
        if hits:
            norm = 1.2 * (0.25 + 0.75 * length / mean)
            value = sum(weights[word] * n * 2.2 / (n + norm) for word, n in hits.items())
            scores.append((-value, i))
    return tuple(i for _, i in sorted(scores)[:40])


@dataclass(frozen=True, slots=True)
class PublicScore:
    questions: int
    recall_ppm: int
    hit_at_5: int
    all_at_5: int

    def report(self, previous: int) -> dict[str, object]:
        return {
            "suite": "longmemeval",
            "protocol": PROTOCOL,
            "sha256": DIGEST,
            "questions": self.questions,
            "hit_at_5": self.hit_at_5,
            "all_at_5": self.all_at_5,
            "recall_ppm": self.recall_ppm,
            "recall_at_5": self.recall_ppm / 1_000_000,
            "previous_ppm": previous,
            "delta_points": (self.recall_ppm - previous) / 10_000,
            "passed": self.recall_ppm >= previous - 20_000,
        }


def score(probes: Iterable[Probe], rank: Rank) -> PublicScore:
    hits = complete = total = 0
    coverage = Fraction()
    for probe in probes:
        candidates = lexical(probe.query, probe.sessions)
        found = rank(probe.query, probe.sessions, candidates)[:5]
        if not set(found) <= set(candidates) or len(set(found)) != len(found):
            raise EvaluationInputError("Invalid ranked candidates")
        matched = len(probe.expected.intersection(found))
        hits += matched > 0
        complete += matched == len(probe.expected)
        coverage += Fraction(matched, len(probe.expected))
        total += 1
    if not total:
        raise EvaluationInputError("Empty public benchmark")
    return PublicScore(total, round(coverage * 1_000_000 / total), hits, complete)


def evaluate(path: Path, rank: Rank) -> PublicScore:
    with path.open("rb") as fp:
        result = score(_probes(fp), rank)
    if result.questions != COUNT:
        raise EvaluationInputError("Incomplete LongMemEval subset")
    return result


async def run_weekly(store: WeeklyStore, job: Job, path: Path, rank: Rank, clock: Clock) -> None:
    started = clock.now()
    week = date.fromisoformat(job.payload["week"])
    if job.owner_id is not None or week.weekday() != 0:
        raise EvaluationInputError("Invalid public evaluation job")
    metrics = await asyncio.to_thread(evaluate, path, rank)
    ident = uuid5(NAMESPACE_URL, f"mantle:longmemeval:{week.isoformat()}")
    result = WeeklyScore(
        ident,
        week,
        started,
        clock.now(),
        metrics.recall_ppm,
        REFERENCE_PPM,
        metrics.hit_at_5,
        metrics.all_at_5,
    )
    if not await store.record(job, result):
        raise EvaluationInputError("Invalid public evaluation lease")

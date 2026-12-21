"""Rank eligible context candidates and suppress redundant suggestions."""

import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from mantle.substrate.memory_protocol import RRF_K, tokens

from .protocol import ContextKind, ContextPiece, KnowledgeBoundary, Tier

_TIER_WEIGHT: dict[Tier, float] = {"confirmed": 1.0, "observed": 0.8, "tentative": 0.5}
_HALF_LIFE: dict[ContextKind, int] = {"todo": 14, "fact": 180}
_ACKNOWLEDGMENTS = frozenset(
    {
        "谢谢",
        "谢谢你",
        "好的",
        "明白",
        "感谢",
        "谢谢啦",
        "thank you",
        "thanks",
        "ok",
        "okay",
        "got it",
    }
)
_MIN_VECTOR_SIMILARITY = 0.35
_MMR_RELEVANCE = 0.7
_WORDS = re.compile(r"[a-z0-9]+")
_CJK_TEXT = re.compile(r"[\u3400-\u9fff\u3040-\u30ff]{4,}")


@dataclass(frozen=True, slots=True)
class RankedCandidate:
    piece: ContextPiece
    relevance: float


def _phrases(text: str) -> set[str]:
    words = _WORDS.findall(text.casefold())
    phrases = {" ".join(triple) for triple in zip(words, words[1:], words[2:])}
    distinctive = {phrase for phrase in phrases if len(phrase) >= 14}
    for part in _CJK_TEXT.findall(text):
        distinctive.update(part[index : index + 4] for index in range(len(part) - 3))
    return distinctive


def referenced_pieces(pieces: tuple[ContextPiece, ...], reply: str) -> frozenset[UUID]:
    source_phrases = {piece.id: _phrases(piece.text) for piece in pieces}
    frequency = Counter(phrase for phrases in source_phrases.values() for phrase in phrases)
    reply_phrases = _phrases(reply)
    normalized = reply.casefold()
    return frozenset(
        key
        for key, phrases in source_phrases.items()
        if str(key) in normalized
        or any(frequency[phrase] == 1 for phrase in phrases & reply_phrases)
    )


def rank_candidates(
    query: str,
    candidates: tuple[ContextPiece, ...],
    boundary: KnowledgeBoundary,
    now: datetime,
    *,
    exclude_ids: frozenset[UUID] = frozenset(),
    explicit: bool = False,
) -> list[RankedCandidate]:
    query = query.strip().casefold().rstrip(".!?。！？")
    if not query or (not explicit and query in _ACKNOWLEDGMENTS):
        return []
    ranked = []
    observed = set(exclude_ids)
    for piece in candidates:
        proximity = boundary.memory_proximity(piece.scope_id)
        if (
            not proximity
            or piece.id in observed
            or (not explicit and piece.valid_until is not None and piece.valid_until <= now)
        ):
            continue
        ranks = (
            piece.text_rank,
            piece.vector_rank if (piece.similarity or 0.0) >= _MIN_VECTOR_SIMILARITY else None,
        )
        fused = sum(1 / (RRF_K + rank) for rank in ranks if rank is not None and 1 <= rank <= 40)
        if not fused:
            continue
        half_life = _HALF_LIFE.get(piece.kind)
        age_days = max(0.0, (now - piece.at).total_seconds() / 86400)
        freshness = 1.0 if half_life is None else 0.5 ** (age_days / half_life)
        score = fused * (RRF_K + 1) / 2 * _TIER_WEIGHT[piece.tier] * freshness * proximity
        ranked.append(RankedCandidate(piece, round(score, 8)))
        observed.add(piece.id)
    return ranked


def mmr(candidates: list[RankedCandidate]) -> list[RankedCandidate]:
    terms = {candidate.piece.id: tokens(candidate.piece.text) for candidate in candidates}
    selected: list[RankedCandidate] = []
    remaining = sorted(candidates, key=lambda candidate: candidate.piece.id)
    redundancy = dict.fromkeys(terms, 0.0)

    def objective(candidate: RankedCandidate) -> float:
        return (
            _MMR_RELEVANCE * candidate.relevance
            - (1 - _MMR_RELEVANCE) * redundancy[candidate.piece.id]
        )

    while remaining:
        best = max(remaining, key=objective)
        remaining.remove(best)
        selected.append(best)
        known = terms[best.piece.id]
        remaining = [
            candidate
            for candidate in remaining
            if (
                candidate.piece.kind != best.piece.kind
                or candidate.piece.text.strip().casefold() != best.piece.text.strip().casefold()
            )
        ]
        for candidate in remaining:
            key = candidate.piece.id
            current = terms[key]
            overlap = len(current & known) / max(1, len(current | known))
            redundancy[key] = max(redundancy[key], overlap)
    return selected

"""Composition root for offline memory evaluation and the weekly public benchmark."""

from datetime import UTC, datetime
from uuid import UUID

from pydantic import JsonValue, TypeAdapter

from mantle.context.protocol import CompileRequest, KnowledgeBoundary
from mantle.context.scoring import mmr, rank_candidates
from mantle.context.service import ContextCompiler, TokenEstimator
from mantle.substrate.context_protocol import ContextPiece

# Isolated public transcripts have no real tenant, projects, recency or trust labels.
_OWNER = UUID(int=1)
_ROOT = f"user:{_OWNER}"
_BOUNDARY = KnowledgeBoundary(_OWNER, f"{_ROOT}/bot:benchmark", ())
_EPOCH = datetime(2000, 1, 1, tzinfo=UTC)


def rank_sessions(
    query: str, sessions: tuple[str, ...], candidates: tuple[int, ...]
) -> tuple[int, ...]:
    pieces = tuple(
        ContextPiece(
            UUID(int=i + 1),
            _ROOT,
            "episode",
            sessions[i],
            f"episode:{i + 1}",
            "internal",
            _EPOCH,
            text_rank=rank,
        )
        for rank, i in enumerate(candidates, 1)
    )
    ranked = rank_candidates(query, pieces, _BOUNDARY, _EPOCH, explicit=True)
    return tuple(c.piece.id.int - 1 for c in mmr(ranked))


_REQUEST = TypeAdapter(CompileRequest)


def compile_turn(raw: dict[str, JsonValue]) -> tuple[str, str, list[dict[str, str]]]:
    request = _REQUEST.validate_python(raw)
    if (
        request.now.tzinfo is None
        or request.window_tokens <= 0
        or min(request.output_tokens, request.tool_tokens) < 0
        or not {"stable", "conversation"}.issubset(request.blocks)
        or any(
            piece.at > request.now
            for group in (
                request.profile,
                request.pins,
                request.recent,
                request.earlier,
                request.candidates,
            )
            for piece in group
        )
    ):
        raise ValueError("Invalid comparison context")
    output = ContextCompiler(TokenEstimator()).compile(request)
    return (
        str(request.boundary.user_id),
        request.query,
        [{"role": m.role, "content": m.text} for m in output.messages],
    )


def main(argv: list[str] | None = None) -> int:
    from mantle.evals.cli import main as evaluate

    return evaluate(argv, rank=rank_sessions, render=compile_turn)


if __name__ == "__main__":
    raise SystemExit(main())

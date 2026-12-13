"""Owner-entered approval replies with a deliberately fallible classifier."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest

from mantle.automation import approval_replies as replies

CASES = json.loads(Path(__file__).with_name("approval_replies.json").read_text(encoding="utf8"))


def test_corpus_covers_ambiguity_and_numbered_choices():
    assert len({(c["count"], c["text"]) for c in CASES}) == len(CASES) >= 150
    assert sum(c["decision"] == "clarify" for c in CASES) >= 50
    assert {c["decision"] for c in CASES if c["count"] > 1} == {"once", "deny", "clarify"}


async def test_labeled_corpus_with_adversarial_guesses():
    for case in CASES:
        calls = []

        async def classify(bot, prompt, text):
            calls.append((bot, text))
            return json.dumps(
                {
                    "target": case["target"] or 1,
                    "decision": "once" if case["decision"] == "clarify" else case["decision"],
                    "confidence": 0.9,
                }
            )

        rows = [SimpleNamespace(bot_id=UUID(int=i + 1)) for i in range(case["count"])]
        result = await replies.interpret(case["text"], rows, classify)
        if case["decision"] == "clarify":
            assert result is None and not calls, case
        else:
            assert result == replies.Intent(case["target"], case["decision"]), case
            assert calls == [(UUID(int=case["target"]), case["text"])], case


@pytest.mark.parametrize(
    "answer",
    [
        "not json",
        "[]",
        '{"target":1,"decision":"once","confidence":0.89999}',
        '{"target":1,"decision":"once","confidence":true}',
        '{"target":1,"decision":"once","confidence":"1"}',
        '{"target":1,"decision":"once","confidence":NaN}',
        '{"target":1,"decision":"once","confidence":1.01}',
        '{"target":1,"decision":"once","confidence":1,"remember":true}',
        '{"target":true,"decision":"once","confidence":1}',
        '{"target":1,"target":1,"decision":"once","confidence":1}',
        '{"target":2,"decision":"once","confidence":1}',
        '{"target":1,"decision":"deny","confidence":1}',
        '{"target":1,"decision":"always","confidence":1}',
        '{"target":1,"decision":"clarify","confidence":1}',
        '{"target":1,"decision":"once","confidence":1}' + " " * 1024,
    ],
)
async def test_unusable_model_output_leaves_owner_in_control(answer):
    async def classify(*args):
        return answer

    assert await replies.interpret("可以", [SimpleNamespace(bot_id=UUID(int=2))], classify) is None


async def test_classification_failures_and_deadline(monkeypatch):
    async def broken(*args):
        raise ValueError("unavailable")

    async def slow(*args):
        await asyncio.Event().wait()

    monkeypatch.setattr(replies, "_TIMEOUT", 0.01)
    for classifier in (broken, slow):
        assert (
            await replies.interpret("不要", [SimpleNamespace(bot_id=UUID(int=3))], classifier)
            is None
        )

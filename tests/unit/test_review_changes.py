"""The next version against the adopted opinions: words are compared, nothing is judged (0018 §8)."""

import json
from time import perf_counter

import pytest

from mantle.core.protocol import JsonObject
from mantle.review import opinions
from mantle.review.changes import brief, compared, outcome, unasked

OLD = "# 先验\n\n共 1,335 个场景。划分沿用官方的。\n\n背景说明。\n\n长尾谓词按频次重采样。\n\n最后一段。"


def span(quote: str, text: str = OLD) -> tuple[int, int]:
    at = text.index(quote)
    return at, at + len(quote)


def seen(new: str, quote: str) -> tuple[str, str, str]:
    found = outcome(OLD, new, compared(OLD, new), *span(quote))
    return found.state, found.before, found.after


def test_each_opinion_shows_what_became_of_its_sentence() -> None:
    new = OLD.replace("共 1,335 个场景。", "共 1,335 个场景（脚本见附录）。").replace(
        "长尾谓词按频次重采样。\n\n", ""
    )
    # The quoted words still stand in the changed sentence.
    assert seen(new, "1,335 个场景") == (
        "near",
        "共 1,335 个场景。",
        "共 1,335 个场景（脚本见附录）。",
    )
    assert seen(new, "共 1,335 个场景。")[0] == "changed"
    assert seen(new, "长尾谓词按频次重采样。") == ("removed", "长尾谓词按频次重采样。", "")
    # The sentence stands, and the one beside it was changed.
    assert seen(new, "划分沿用官方的。")[0] == "near"


def test_an_example_added_beside_the_sentence_counts_as_near() -> None:
    new = OLD.replace("背景说明。", "背景说明。\n\n例如厨房。")
    assert seen(new, "背景说明。") == ("near", "", "例如厨房。")
    assert seen(new, "共 1,335 个场景。")[0] == "same"
    assert seen(OLD, "背景说明。") == ("same", "背景说明。", "")


def test_only_spacing_is_no_change() -> None:
    assert compared(OLD, OLD.replace("\n\n", "\n \n\n")) == []


def test_the_new_wording_is_found_in_a_rewritten_passage() -> None:
    new = OLD.replace(
        "长尾谓词按频次重采样。", "先说明口径。长尾谓词改为按类别重采样。" + "再补一句别的话。" * 12
    )
    state, _, after = seen(new, "长尾谓词按频次重采样。")
    assert (state, after) == ("changed", "长尾谓词改为按类别重采样。")


def test_changes_nobody_asked_for_are_listed() -> None:
    new = OLD.replace("1,335", "1,336").replace("最后一段。", "换了结尾。")
    left = unasked(compared(OLD, new), [span("共 1,335 个场景。")], OLD)
    assert [(c.before, c.after) for c in left] == [("最后一段。", "换了结尾。")]


def test_a_reviewer_of_the_changes_may_only_speak_about_them() -> None:
    new = OLD.replace("最后一段。", "换了结尾。")
    asked: list[JsonObject] = [{"quote": "共 1,335 个场景。", "suggestion": "写明脚本"}]
    again = brief(OLD, new, asked, [span("共 1,335 个场景。")])
    assert again["asked"] == asked
    assert again["changes"] == [{"before": "最后一段。", "after": "换了结尾。"}]
    raw: JsonObject = {
        "opinions": [
            {"quote": q, "problem": "问题", "suggestion": "改法", "importance": 2}
            # A change, a wish that was not met, and a sentence that was read last time.
            for q in ("换了结尾。", "共 1,335 个场景。", "背景说明。")
        ]
    }
    data = json.loads(json.dumps({"content": new, "again": again}))
    assert [o["quote"] for o in opinions.read(data, raw)] == ["换了结尾。", "共 1,335 个场景。"]
    # Nothing to say about the changes is an answer, not a mistake to repeat.
    only: JsonObject = {"opinions": [raw["opinions"][2]]}  # type: ignore[index]
    assert opinions.read(data, only) == []


@pytest.mark.parametrize("line", ["同一句话。\n", "第{}句话。\n"])
def test_long_content_is_compared_quickly(line: str) -> None:
    old = "".join(line.format(n) for n in range(20_000))
    begun = perf_counter()
    assert compared(old, old + "结尾。")
    assert perf_counter() - begun < 10

"""An analysis says why, in fixed parts, and every point names its source (0025 §5.1)."""

import sys
from types import SimpleNamespace
from typing import Any

import pytest

from mantle.core.errors import MantleError
from mantle.core.principal import PrincipalKind
from mantle.core.protocol import JsonObject
from mantle.gateway.routes.research import keep_brief
from mantle.gateway.routes.research_records import NotesBody
from mantle.research.automation import analysis_text, look_text, review_text
from mantle.runtime.background import ANALYSE, COMPARE
from mantle.runtime.research_context import agent_research_context
from mantle.substrate.research_protocol import (
    ANALYSIS_PARTS,
    ANALYSIS_RULE,
    BRIEF,
    analysis_gaps,
    analysis_parts,
    summary_gaps,
)

GOOD = """【设计】新编码器看局部形状。
【优点】
- 物体认得更准。来源（已验证）：编码器。依据：单独训练的对照。
【缺点】
- 认错时更自信。来源（有迹象）：记住了训练物体。依据：训练房间 94.8，验证房间 64.1。
【梯度与模块】
- 编码器几乎不再收到梯度。
【还不知道】换种子是否成立。
【下一步】分折训练编码器。"""


def test_a_complete_analysis_has_no_gaps() -> None:
    assert analysis_gaps(GOOD) == []
    assert tuple(analysis_parts(GOOD)) == ANALYSIS_PARTS
    assert (
        analysis_gaps(GOOD.replace("- 物体认得更准。来源（已验证）：编码器。", "没有，", 1)) == []
    )


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("mR@50 +0.34，不符。", "【设计】"),
        (GOOD.replace("【梯度与模块】\n- 编码器几乎不再收到梯度。\n", ""), "【梯度与模块】"),
        (GOOD.replace("换种子是否成立。", ""), "【还不知道】"),
        (GOOD.replace("来源（已验证）：", "因为"), "【优点】每条"),
        (GOOD.replace("来源（有迹象）：", "来源（大概）："), "【缺点】每条"),
        (GOOD.replace("依据：单独训练的对照。", ""), "【优点】每条的「来源」和「依据"),
        (GOOD.replace("认错时更自信。", "@1 +1.93、@3 −6.92、@5 +0.93。"), "【缺点】的现象"),
        (GOOD.replace("- 认错时更自信。", "认错时更自信。"), "【缺点】每条"),
        (GOOD.replace("\n【梯度", "\n- 还有一条没写来源。\n【梯度"), "【缺点】每条"),
        (GOOD.replace("物体认得更准", ""), "【优点】每条"),
        (GOOD.replace("编码器。依据", " 。依据"), "【优点】每条"),
        (GOOD.replace("单独训练的对照", "……"), "【优点】每条"),
        (GOOD.replace("\n【梯度", "\n漏写了标签。\n【梯度"), "【缺点】每条"),
        (GOOD.replace("认错时更自信", "下降 20%、21％、22 %"), "【缺点】的现象"),
    ],
)
def test_what_is_missing_is_named(text: str, said: str) -> None:
    assert any(gap.startswith(said) for gap in analysis_gaps(text))


@pytest.mark.parametrize(
    "empty",
    [
        "没有",
        "没有。",
        "没有，依据：…",
        "没有，理由如下\n- 无来源",
        "没有。\n理由：…",
        "没有。\n- 无来源",
    ],
)
def test_no_findings_still_requires_a_reason(empty: str) -> None:
    point = GOOD.splitlines()[2]
    assert analysis_gaps(GOOD.replace(point, empty))
    assert not analysis_gaps(GOOD.replace(point, "没有，单种子"))
    assert not analysis_gaps(GOOD.replace(point, "没有。\n理由：单种子，看不出差别。"))


def test_a_conclusion_is_not_a_list_of_metrics() -> None:
    assert summary_gaps("物体认得更准，三元组 +2.4，零样本 +6.9；代价是大小类变差。") == []
    assert summary_gaps("67.50、34.21、70.63、85.49、55.93")
    assert summary_gaps("1%、2 %、3％、4%、5.0%、6.0")
    assert not summary_gaps("mR@50 对比 2 轮，1%、2.0%、3％、4.0")
    assert BRIEF["result_summary"] == 200


def test_everyone_who_writes_is_held_to_it() -> None:
    token: Any = SimpleNamespace(kind=PrincipalKind.PAT)
    owner: Any = SimpleNamespace(kind=PrincipalKind.SESSION)
    keep_brief(token, NotesBody(analysis=GOOD))
    keep_brief(token, NotesBody(hypothesis="只写假设"))
    keep_brief(owner, NotesBody(analysis="随手记一句"))
    with pytest.raises(MantleError) as refused:
        keep_brief(token, NotesBody(analysis="涨了 0.3"))
    assert refused.value.status_code == 422 and "【缺点】" in refused.value.message


def test_every_request_for_an_analysis_states_the_rule() -> None:
    from datetime import date
    from uuid import UUID

    who = UUID(int=1)
    chat = agent_research_context("user:x/domain:research/project:hub", who, who, who)
    assert chat is not None
    for text in (
        analysis_text([]),
        review_text(date(2026, 12, 28), [], [], {}),
        ANALYSE,
        COMPARE,
        chat[1],
    ):
        assert ANALYSIS_RULE in text and "逐条对照" not in text
    assert "不要写进记录" in look_text([], high=True)


class _Vec(list):  # type: ignore[type-arg]
    requires_grad = True

    def __mul__(self, other: Any) -> "_Vec":
        return _Vec(a * b for a, b in zip(self, other, strict=True))

    def sum(self) -> float:
        return float(sum(self))


def test_gradients_say_which_loss_moves_what(monkeypatch: pytest.MonkeyPatch) -> None:
    sdk = "/packages/mantle-sdk/src"
    monkeypatch.syspath_prepend(str(__import__("pathlib").Path(__file__).parents[2]) + sdk)
    from mantle_sdk import probe

    pulls = {"obj": [_Vec([3, 0]), None], "rel": [_Vec([-1, 0]), _Vec([0, 0])], "aux": [None, None]}
    asked: list[bool] = []

    def grad(loss: Any, weights: list[Any], *, retain_graph: bool, allow_unused: bool) -> list[Any]:
        asked.append(retain_graph and allow_unused)
        return pulls[loss.name]

    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setitem(sys.modules, "torch.autograd", SimpleNamespace(grad=grad))
    kept: list[JsonObject] = []
    monkeypatch.setattr(probe, "_run", lambda name: object())
    monkeypatch.setattr(probe, "_keep", lambda *a: kept.append({"kind": a[2], "rows": a[5]}))
    losses = {k: SimpleNamespace(name=k, requires_grad=True) for k in pulls}
    losses["off"] = SimpleNamespace(name="off", requires_grad=False)
    frozen = SimpleNamespace(requires_grad=False)
    found = probe.gradients("main", losses, {"enc": [_Vec([1, 1]), _Vec([1, 1])], "cold": [frozen]})
    assert found == {("enc", "obj"): 0.75, ("enc", "rel"): 0.25}
    assert all(asked) and len(asked) == 3
    assert kept == [
        {
            "kind": "gradients",
            "rows": [
                ["enc", "obj", 0.75, 3.0, "rel", -1.0],
                ["enc", "rel", 0.25, 1.0, "obj", -1.0],
            ],
        }
    ]
    monkeypatch.setattr(probe, "_run", lambda name: None)
    assert probe.gradients("main", losses, {}) == {}

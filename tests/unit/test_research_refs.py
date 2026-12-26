"""Reading ``[[...]]`` and the browser routes on top of it (0019 §3)."""

from uuid import UUID

import pytest

from mantle.gateway.routes import research_refs
from mantle.substrate.research_refs_fakes import InMemoryResearchRefs
from mantle.substrate.research_refs_protocol import (
    MAX_REFS,
    Excerpt,
    Ref,
    RefCard,
    RefEntry,
    parse_ref,
    refs_in,
)
from tests.unit.test_research_routes import Gateway
from tests.unit.test_research_routes import api as api
from tests.unit.test_research_services import ME, SCOPE

PAPER, FINDING, DOC = (UUID(int=n) for n in (9001, 9002, 9003))
MARK = f"paper:{PAPER}#s-1-p2"


@pytest.mark.parametrize(
    ("raw", "ref"),
    [
        (" F-01 ", Ref("F-01", "finding")),
        ("C-2", Ref("C-2", "claim")),
        ("B-01", Ref("B-01", "baseline")),
        ("M-03", Ref("M-03", "doc")),
        ("T-01", Ref("T-01", "snapshot")),
        ("G-01", Ref("G-01", "snapshot")),
        ("prior", Ref("prior", "idea")),
        ("prior/v3", Ref("prior/v3", "variant")),
        (f"run:{DOC}", Ref(f"run:{DOC}", "run", DOC)),
        (MARK, Ref(MARK, "paper", PAPER, "s-1-p2")),
        (f"board:{DOC}#part", None),
        ("paper:not-an-id", None),
        ("X-01/..", None),
        ("a b", None),
        ("1, 2", None),
        ("../../etc", None),
    ],
)
def test_references_name_one_kind(raw: str, ref: Ref | None) -> None:
    assert parse_ref(raw) == ref


def test_a_text_is_read_once_per_reference() -> None:
    text = f"[[F-01]] 与 [[prior/v3]]，再说一次 [[ F-01 ]]。x[[1, 2]] [[{MARK}]] [F-02] [[F-03"
    assert [ref.raw for ref in refs_in(text)] == ["F-01", "prior/v3", MARK]
    assert len(refs_in(" ".join(f"[[F-{n}]]" for n in range(300)))) == MAX_REFS


@pytest.fixture
def store(api: Gateway) -> InMemoryResearchRefs:
    store = InMemoryResearchRefs(
        cards={
            (ME.user_id, SCOPE): [
                RefCard(RefEntry("finding", FINDING, "F-01", "召回"), f"见 [[{MARK}]]"),
                RefCard(RefEntry("paper", PAPER, f"paper:{PAPER}", "Gated")),
                RefCard(RefEntry("doc", DOC, "D-01", "笔记"), "依据 [[F-01]]"),
            ]
        },
        excerpts={(ME.user_id, PAPER, "s-1-p2"): Excerpt("We gate the loss.", 3)},
    )
    api.app.dependency_overrides[research_refs.refs] = lambda: store
    return store


async def test_an_object_is_found_named_and_followed_both_ways(
    api: Gateway, store: InMemoryResearchRefs
) -> None:
    api.browser()
    found = await api.client.post("refs/search", json={"scope": SCOPE, "q": "召", "kinds": []})
    assert found.status_code == 200
    assert [row["ref"] for row in found.json()] == ["F-01"]
    assert found.headers["Cache-Control"] == "private, no-store"

    reply = await api.client.post(
        "refs/resolve", json={"scope": SCOPE, "refs": ["F-01", MARK, "F-99", "1, 2", "F-01"]}
    )
    rows = reply.json()
    assert [row["ref"] for row in rows] == ["F-01", MARK, "F-99", "1, 2"]
    assert rows[0]["object"]["title"] == "召回"
    assert rows[1]["object"]["kind"] == "paper"
    assert rows[1]["excerpt"] == {
        "text": "We gate the loss.",
        "page": 3,
        "kind": "para",
        "label": "",
    }
    assert rows[2]["object"] is rows[3]["object"] is None

    card = (await api.client.get(f"refs/finding/{FINDING}", params={"scope": SCOPE})).json()
    assert [(r["object"]["ref"], r["rel"], r["anchor"]) for r in card["out"]] == [
        (f"paper:{PAPER}", "mentions", "s-1-p2")
    ]
    assert [r["object"]["ref"] for r in card["into"]] == ["D-01"]


async def test_strangers_tokens_and_bad_input_are_refused(
    api: Gateway, store: InMemoryResearchRefs
) -> None:
    asked = {"scope": SCOPE, "refs": ["F-01"]}
    api.token("experiments.read")
    assert (await api.client.post("refs/resolve", json=asked)).status_code == 401
    api.browser()
    for body in (
        {"scope": SCOPE, "refs": []},
        {"scope": SCOPE, "refs": ["F-01"] * (MAX_REFS + 1)},
        {"scope": SCOPE, "refs": ["x" * 161]},
        asked | {"extra": "sentinel"},
    ):
        reply = await api.client.post("refs/resolve", json=body)
        assert reply.status_code == 422
        assert "sentinel" not in reply.text
    assert (
        await api.client.post("refs/search", json={"scope": SCOPE, "kinds": ["secret"]})
    ).status_code == 422
    missing = await api.client.get(f"refs/claim/{FINDING}", params={"scope": SCOPE})
    assert missing.status_code == 404
    foreign = SCOPE.replace(str(ME.user_id), str(UUID(int=77)))
    for reply in (
        await api.client.post("refs/search", json={"scope": foreign}),
        await api.client.post("refs/resolve", json=asked | {"scope": foreign}),
        await api.client.get(f"refs/finding/{FINDING}", params={"scope": foreign}),
    ):
        assert reply.status_code == 404
        assert reply.json()["error"]["code"] == "not_found"

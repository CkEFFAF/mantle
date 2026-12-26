"""V-03 uses the real shared checker offline, including when approving a legacy draft."""

import asyncio
import json
import re
import tomllib
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

import pytest
from httpx2 import ASGITransport, AsyncClient

from mantle.auth.fakes import FakeAuth
from mantle.auth.principal import _issue_principal
from mantle.core.principal import PrincipalKind
from mantle.core.tenancy import TenantContext
from mantle.gateway import authentication
from mantle.gateway.app import create_app
from mantle.gateway.fakes import FakeReadiness
from mantle.gateway.routes import learning_visuals
from mantle.learning import visual_checker as checker
from mantle.learning.visual_checker import draw_stills
from mantle.learning.visuals import Visuals, check_visual
from mantle.substrate.learning_fakes import InMemoryLearningStore
from mantle.substrate.learning_protocol import (
    InvalidLearning,
    LearningNotFound,
    Membership,
    Node,
    Space,
)
from mantle.substrate.learning_visuals_fakes import InMemoryVisualStore
from mantle.substrate.learning_visuals_protocol import Visual

EXAMPLES = Path(__file__).resolve().parents[2] / "packages/mantle-visuals/examples"
ME, OTHER = TenantContext(UUID(int=1)), TenantContext(UUID(int=2))
SPACE = UUID(int=3)
NOW = datetime(2026, 12, 20, tzinfo=UTC)
ONE = {"components": [{"type": "box", "id": "box"}], "steps": [{"say": "Start"}]}


def test_worker_uses_the_wheel_sources_verbatim():
    project = tomllib.loads((EXAMPLES.parents[2] / "pyproject.toml").read_text(encoding="utf-8"))
    manifest = project["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    _, renderer, checks = checker._sources()
    for name, text in (("visuals.js", renderer), ("check.js", checks)):
        assert manifest[f"packages/mantle-visuals/src/{name}"] == f"mantle/learning/{name}"
        assert text == (EXAMPLES.parent / "src" / name).read_text(encoding="utf-8")


def explanation(steps=1):
    return {
        "what": "What?",
        "legend": [["q", "Q"]],
        "steps": ["How"] * steps,
        "myths": ["A", "B"],
        "remember": "Summary",
        "quiz": {"q": "Q", "a": "A"},
    }


@pytest.fixture
async def service():
    web = InMemoryLearningStore()
    await web.save_space(ME, Space(SPACE, "Study"), NOW)
    return Visuals(
        InMemoryVisualStore({(ME.user_id, SPACE)}), web, lambda: UUID(int=4), lambda: NOW
    )


@pytest.mark.parametrize(
    "example",
    [
        "attention-board",
        "attention-scaling",
        "bptree-lookup",
        "bptree-studio",
        "freeform-parts",
        "freeform-svg",
        "generated-image",
        "rejection-sampling",
    ],
)
async def test_shared_examples_submit_as_candidates(service, example):
    spec = json.loads((EXAMPLES / f"{example}.json").read_text(encoding="utf-8"))
    about = explanation(len(spec["steps"]))
    if example == "attention-scaling":
        about = json.loads((EXAMPLES / f"{example}.explain.json").read_text(encoding="utf-8"))
    warnings = []
    row = await service.propose(ME, SPACE, example, example, "flow", spec, about, warnings=warnings)
    assert row.status == "candidate" and row.spec == spec
    assert await service.store.visuals(ME, status="approved") == []
    assert all(w.level == "warn" for w in warnings)
    if example == "generated-image":
        assert "needs_generation" in {w.code for w in warnings}


async def test_step_and_cue_issues_are_structured_and_never_echo_values(service):
    broken = {
        **ONE,
        "steps": [{"say": "start", "hi": ["wrong-target"], "cues": [{"word": "not-spoken"}]}],
    }
    with pytest.raises(checker.InvalidVisual) as err:
        await service.propose(ME, SPACE, "bad", "Bad", "flow", broken, explanation())
    assert {(issue.code, issue.path) for issue in err.value.issues} >= {
        ("missing_id", "steps[0].hi[0]"),
        ("cue_word", "steps[0].cues[0].word"),
    }
    assert "wrong-target" not in repr(err.value.issues)
    assert "not-spoken" not in repr(err.value.issues)
    assert not await service.store.visuals(ME)


async def test_motions_are_checked_with_places_and_static_advice():
    box = {"type": "box", "at": [40, 40, 90, 40]}
    parts = [{**box, "id": "a"}, {**box, "id": "b", "at": [300, 40, 90, 40], "size": 16}]
    wrong = {
        "components": parts,
        "steps": [{"say": "甲"}, {"say": "乙", "send": [{"from": "a", "to": "private"}]}],
    }
    with pytest.raises(checker.InvalidVisual) as err:
        await checker.check_frames(*check_visual(wrong, explanation(2)))
    found = {(i.code, i.path) for i in err.value.issues}
    assert ("missing_id", "steps[1].send[0].to") in found
    assert err.value.ids == ("a", "b") and "private" not in repr(err.value.issues)

    unread = {"components": [{**box, "id": "a", "text": "{step < 2 ? '<60' : 'b'}"}]}
    unread["steps"] = [{"say": "甲"}, {"say": "乙"}]
    with pytest.raises(checker.InvalidVisual) as err:
        await checker.check_frames(*check_visual(unread, explanation(2)))
    assert [(i.code, i.path) for i in err.value.issues][0] == ("component", "components[0]")

    flat = {"components": parts, "steps": [{"say": "甲"}, {"say": "把 1 改成 2", "hi": ["a"]}]}
    advice = checker.worth_a_round(await checker.check_frames(*check_visual(flat, explanation(2))))
    codes = {i["code"]: i for i in advice}
    assert set(codes) == {"story", "told_not_shown"}
    crowded = {**flat, "steps": [{"say": "甲", "show": ["a"], "hi": ["a", "b"]}, {"say": "乙"}]}
    remarks = await checker.check_frames(*check_visual(crowded, explanation(2)))
    assert ("many_focus", "steps[0].hi") in {(i.code, i.path) for i in remarks}
    assert codes["story"]["path"] == "story" and "send" in str(codes["told_not_shown"]["hint"])


async def test_every_remark_of_the_checker_has_an_answer_for_the_author():
    source = (EXAMPLES.parent / "src/check.js").read_text(encoding="utf-8")
    # The storyboard file has its own command and never reaches the server.
    source = source[: source.index("export function checkStoryboard")]
    codes = set(re.findall(r'"(?:error|warn)"\)?, [^;]*?, "([a-z_]+)", ', source))
    assert len(codes) > 40
    silent = {"image_src", "image_empty", "unsafe_text", "too_big", "hotspot", "components", "spec"}
    assert codes - silent - set(checker._MESSAGES) == set()


async def test_free_form_quality_issues_are_advisory_and_approval_still_required(service):
    spec = {
        "renderer": "1",
        "components": [{"id": "cell", "type": "svg", "markup": "<svg><circle r='5'/></svg>"}],
        "steps": [{"hi": ["cell.unknown"]}],
    }
    warnings = []
    row = await service.propose(
        ME, SPACE, "diagram", "Cell", "flow", spec, explanation(), warnings=warnings
    )
    assert row.status == "candidate"
    assert any(w.level == "warn" and w.code == "missing_id" for w in warnings)
    approved = await service.decide(ME, row.id, "approve", "", 1)
    assert approved.status == "approved"


@pytest.mark.parametrize(
    "fragment",
    [
        "<script/>",
        "<foreignObject/>",
        "<circle onload='run()'/>",
        "<path fill='url(//example.invalid/x)'/>",
        "<use href='&#x68;ttps://example.invalid'/>",
        "<animate attributeName='href' values='//example.invalid'/>",
        "<animate attributeName='onload' values='run()'/>",
        "<rect style='fill:u&#x72;l(//example.invalid)'/>",
        "<image href='asset:unknown'/>",
        "<desc><iframe/></desc>",
        "<path>",
        "<!DOCTYPE svg>",
    ],
)
def test_unsafe_svg_is_rejected_before_render(fragment):
    component = {"type": "svg", "id": "v", "markup": f"<svg>{fragment}</svg>"}
    with pytest.raises(InvalidLearning, match="svg"):
        check_visual({**ONE, "components": [component]}, explanation())


@pytest.mark.parametrize(
    "patch",
    [
        {"module_blob_id": "unsafe"},
        {"components": [{"type": "module", "id": "m"}]},
        {"components": [{"type": "image", "src": "file:///x"}]},
        {"components": [{"type": "box", "html": "<body>"}]},
        {"components": [{"type": "box", "fill": "javascript:void(0)"}]},
        {"components": [{"type": "box", "fill": "x);background:url(//example.invalid)"}]},
        {"components": [{"type": "label", "size": "4);color:red"}]},
        {"components": [{"type": "bars", "items": [{"role": "url(//example.invalid)"}]}]},
        {"theme": {"__proto__": {}}},
        {"legend": [{}]},
        {"unknown": float("inf")},
        {"title": "x" * 65536},
    ],
)
def test_untrusted_modules_references_and_oversize_input_never_reach_worker(patch):
    with pytest.raises(InvalidLearning):
        check_visual({**ONE, **patch}, explanation())


async def test_recheck_legacy_candidates_but_allow_rejection(service):
    spec = {**ONE, "steps": [{"caption": "Start", "hi": ["gone"]}]}
    row = Visual(UUID(int=5), SPACE, "legacy", "Old", "flow", spec, explanation())
    await service.store.save_visual(ME, row, NOW)
    with pytest.raises(LearningNotFound):
        await service.decide(OTHER, row.id, "approve", "", 1)
    with pytest.raises(checker.InvalidVisual):
        await service.decide(ME, row.id, "approve", "", 1)
    assert (await service.store.get_visual(ME, row.id)).status == "candidate"
    rejected = await service.decide(ME, row.id, "reject", "replace", 1)
    assert rejected.status == "rejected"


async def test_approval_rechecks_membership_and_anonymous_legacy_shape(service):
    spec = {"components": [{"type": "box"}], "steps": [{"caption": "start"}]}
    node = UUID(int=9)
    await service.web.save_node(ME, Node(node, "point"), NOW)
    await service.web.set_membership(ME, Membership(SPACE, node), NOW)
    row = await service.propose(
        ME, SPACE, "legacy", "Diagram", "flow", spec, explanation(), node_ids=(node,)
    )
    assert row.spec["components"][0]["id"] == "part0"
    assert "id" not in spec["components"][0]
    await service.web.remove_membership(ME, SPACE, node)
    with pytest.raises(LearningNotFound):
        await service.decide(ME, row.id, "approve", "", 1)
    assert (await service.store.get_visual(ME, row.id)).status == "candidate"


async def test_worker_has_no_ambient_host_access_or_dynamic_code(monkeypatch):
    worker, renderer, _ = checker._sources()
    probe = """
    export function check() {
      let blocked = false;
      try { Function("return 0")(); } catch { blocked = true; }
      if (!blocked || typeof process !== "undefined" || typeof require !== "undefined"
          || typeof fetch !== "undefined" || typeof WebSocket !== "undefined"
          || typeof Deno !== "undefined") throw Error();
      return [];
    }
    """
    monkeypatch.setattr(checker, "_sources", lambda: (worker, renderer, probe))
    assert await checker.check_frames(ONE, explanation()) == ()
    for name in ("node:fs", "node:net"):
        module = f'import "{name}"; ' + probe
        monkeypatch.setattr(checker, "_sources", lambda: (worker, renderer, module))
        with pytest.raises(checker.CheckerUnavailable):
            await checker.check_frames(ONE, explanation())


async def test_worker_timeout_and_invalid_report_fail_closed(monkeypatch, service):
    async def blocked(_):
        await asyncio.Event().wait()

    async def invalid(_):
        return b"bad"

    monkeypatch.setattr(checker, "_DEADLINE", 0.1)
    for run in (blocked, invalid):
        monkeypatch.setattr(checker, "_run", run)
        with pytest.raises(checker.CheckerUnavailable):
            await service.propose(ME, SPACE, "bad", "Bad", "flow", ONE, explanation())
    assert not await service.store.visuals(ME)


async def test_cancelling_the_request_reaps_the_worker(monkeypatch):
    real_spawn = asyncio.create_subprocess_exec
    children = asyncio.Queue()

    async def spawn(*args, **kwargs):
        child = await real_spawn(*args, **kwargs)
        children.put_nowait(child)
        return child

    monkeypatch.setattr(checker, "_sources", lambda: ("setInterval(() => {}, 1000)", "", ""))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    request = asyncio.create_task(checker.check_frames(ONE, explanation()))
    child = await asyncio.wait_for(children.get(), timeout=3)
    request.cancel()
    with pytest.raises(asyncio.CancelledError):
        await request
    assert child.returncode is not None


async def test_browser_submission_issues_access_and_availability(service, monkeypatch):
    app = create_app(readiness=FakeReadiness())
    app.include_router(learning_visuals.router)
    app.dependency_overrides[learning_visuals.visuals] = lambda: service

    def login(user=None, kind=PrincipalKind.SESSION):
        principal = (
            _issue_principal(kind=kind, user_id=user.user_id, session_id=UUID(int=10))
            if user
            else None
        )
        app.dependency_overrides[authentication.resolve_principal] = FakeAuth(
            principal
        ).resolve_principal

    body = {
        "key": "sample",
        "title": "Sample",
        "kind": "flow",
        "space_id": str(SPACE),
        "spec": ONE,
        "explanation": explanation(),
    }
    url = "/v1/learning/visuals"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        login()
        assert (await client.post(url, json=body)).status_code == 401
        login(ME, PrincipalKind.PAT)
        assert (await client.post(url, json=body)).status_code == 401
        login(OTHER)
        assert (await client.post(url, json=body)).status_code == 404
        login(ME)
        hidden = {**ONE, "components": [{"type": "image", "id": "im", "src": "asset:other"}]}
        assert (await client.post(url, json={**body, "spec": hidden})).status_code == 404
        bad = {**ONE, "steps": [{"say": "step", "hi": ["private-input"]}]}
        invalid = await client.post(url, json={**body, "spec": bad})
        assert invalid.status_code == 422
        assert "private-input" not in invalid.text
        issue = invalid.json()["error"]["details"]["issues"][0]
        assert issue["level"] == "error" and issue["code"] == "missing_id"
        with monkeypatch.context() as patch:
            patch.setattr(checker.shutil, "which", lambda _: None)
            assert (await client.post(url, json=body)).status_code == 503
        assert not await service.store.visuals(ME)
        prompt = {**ONE, "components": [{"type": "image", "id": "pic", "prompt": "Tree"}]}
        saved = await client.post(url, json={**body, "spec": prompt})
        assert saved.status_code == 201
        assert saved.json()["warnings"][0]["code"] == "needs_generation"


async def test_every_step_becomes_a_picture_and_a_broken_visual_gives_none() -> None:
    guide = Path(__file__).parents[2] / "packages/mantle-visuals/skill/BOT.md"
    example = re.findall(r"```json\n([\s\S]*?)\n```", guide.read_text(encoding="utf-8"))[0]
    spec = json.loads(example)["spec"]
    pictures, broken = await draw_stills([spec, {"steps": 3}])
    assert len(pictures) == len(spec["steps"]) and broken == []
    assert all(x.startswith("<svg ") and x.endswith("</svg>") for x in pictures)
    assert len(set(pictures)) == len(pictures)
    assert await draw_stills([spec]) == [pictures]
    assert await draw_stills([]) == []

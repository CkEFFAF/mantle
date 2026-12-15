"""Untrusted input conversion produces a complete graph or no definition."""

import json
from uuid import UUID

import pytest

from mantle.automation.workflow_import import ImportSource, convert

BOT = UUID(int=1)
SOURCE = """name: Nightly
on: workflow_dispatch
jobs:
  warm:
    runs-on: ubuntu-latest
    steps:
      - run: sleep 60
  plan:
    steps:
      - uses: mantle/approval@v1
        with: {summary: 'Check results'}
      - uses: mantle/task@v1
        with: {title: 'Analyse run', description: 'Compare the two trials'}
  report:
    needs: [warm, plan]
    steps:
      - run: echo "Results available"
"""


def preview(text, bot=BOT):
    return convert(
        ImportSource.model_validate({"format": "github_actions", "source": text, "bot_id": bot})
    )


def test_layers_need_complete_join_and_explicit_binding():
    result = preview(SOURCE)
    assert not result.issues
    graph = result.definition.graph
    fork, join, report = graph.nodes
    assert [n.kind for n in graph.nodes] == ["parallel", "join", "notify"]
    assert fork.branches[0][0].seconds == 60
    approval, task = fork.branches[1]
    assert approval.bot_id == task.bot_id == BOT and task.task_template.title == "Analyse run"
    assert report.text == "Results available"
    assert preview(SOURCE.replace("warm, plan", "warm")).issues[0].code == "connections"
    assert [x.code for x in preview(SOURCE, None).issues] == ["bot", "bot"]


def test_all_issues_and_no_source_echo():
    source = (
        SOURCE.replace("sleep 60", "python arbitrary.py")
        .replace('echo "Results available"', "echo ${{ secrets.MY_KEY }}")
        .replace("mantle/task@v1", "actions/checkout@v4")
    )
    result = preview(source)
    assert result.definition is None
    assert [i.at for i in result.issues] == [
        "jobs[1].steps[1]",
        "jobs[2].steps[2]",
        "jobs[3].steps[1]",
    ]
    assert "MY_KEY" not in result.model_dump_json() and "arbitrary" not in result.model_dump_json()


@pytest.mark.parametrize(
    "value",
    [
        "jobs: &x [*x]",
        "!bad [1]",
        "foo: !!str a",
        "jobs: {}\njobs: {}",
        "jobs: {}\n---\njobs: {}",
        "jobs: {<<: {}}",
        "[" * 25 + "]" * 25,
        "jobs: {a: {steps: [null]}}",
        "jobs: {a: {steps: [{run: ['echo hi']}]}}",
        "jobs: {a: {steps: [{uses: []}]}}",
        SOURCE.replace("workflow_dispatch", "push"),
        SOURCE.replace("warm, plan", "report"),
        SOURCE.replace("warm, plan", "missing"),
        SOURCE.replace("warm, plan", "warm, warm"),
        SOURCE.replace("ubuntu-latest", "self-hosted"),
        SOURCE.replace("sleep 60", "sleep 0"),
        SOURCE.replace("sleep 60", "echo hi && true"),
        SOURCE.replace("sleep 60", "echo $HOME"),
        SOURCE.replace("sleep 60", "sleep 1\n        if: success()"),
        SOURCE.replace("sleep 60", "sleep 1; echo no"),
        SOURCE.replace("sleep 60", "echo 'hello'\n        env: {token: abc}"),
        "漢" * 50000,
    ],
)
def test_yaml_rejects_unsupported_input(value):
    result = preview(value)
    assert result.definition is None and result.issues


def n8n(nodes, connections):
    return convert(
        ImportSource.model_validate(
            {
                "format": "n8n",
                "source": json.dumps({"nodes": nodes, "connections": connections}),
                "bot_id": BOT,
            }
        )
    )


START = {"name": "Open", "type": "n8n-nodes-base.manualTrigger", "parameters": {}}
WAIT = {
    "name": "Wait",
    "type": "n8n-nodes-base.wait",
    "parameters": {"amount": 3, "unit": "minutes"},
}
NOTIFY = {"name": "Report", "type": "mantle.notify", "parameters": {"text": "Done"}}


def edge(name):
    return {"main": [[{"node": name, "index": 0, "type": "main"}]]}


def test_n8n_order_and_units():
    edges = {"Open": edge("Wait"), "Wait": edge("Report")}
    graph = n8n([NOTIFY, START, WAIT], edges).definition.graph
    wait, report = graph.nodes
    assert wait.seconds == 180 and report.text == "Done" and wait.id == "n3"
    for broken in (
        {},
        {**edges, "Report": edge("Open")},
        {"Open": edge("Lost")},
        {**edges, "Open": {"main": [[], []]}},
    ):
        result = n8n([NOTIFY, START, WAIT], broken)
        assert not result.definition and result.issues[0].code == "connections"


def test_n8n_rejects_every_unmappable_node():
    result = n8n(
        [
            START,
            {"name": "one", "type": "n8n-nodes-base.code"},
            {"name": "two", "type": "n8n-nodes-base.httpRequest"},
            {**WAIT, "credentials": {"something": "secret"}},
            {**NOTIFY, "parameters": {"text": "={{ foo }}"}},
        ],
        {},
    )
    assert result.definition is None and [e.at for e in result.issues] == [
        f"nodes[{i}]" for i in range(2, 6)
    ]
    assert "secret" not in result.model_dump_json()


@pytest.mark.parametrize(
    "text", ['{"nodes":[],"nodes":[]}', "null", "{}", "[1]", "{", "NaN", "[" * 2000 + "]" * 2000]
)
def test_invalid_json(text):
    assert convert(ImportSource.model_validate({"format": "n8n", "source": text})).issues


def test_sticky_note_cannot_shadow_an_executable_node():
    note = {"name": "Wait", "type": "n8n-nodes-base.stickyNote"}
    for pair in ([note, WAIT], [WAIT, note]):
        preview = n8n([START, *pair], {"Open": edge("Wait")})
        assert preview.definition is None and preview.issues[0].code == "connections"

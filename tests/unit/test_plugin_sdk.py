"""Plugin authoring, offline builds and local fake host behaviour."""

import os
import sys
from pathlib import Path
from typing import get_args

import pytest
from mantle_plugin import ActionClass, Context, Plugin, on_event, record_schema, tool
from mantle_plugin.testing import FakeHost
from pydantic import BaseModel, ValidationError, model_serializer

from mantle.core.permissions import ActionClass as ServerAction
from mantle.plugins.builder import build, from_source, render
from mantle.plugins.cli import main
from mantle.plugins.manifest import MAX_MANIFEST_BYTES, ManifestError, parse_manifest, read_manifest
from mantle.plugins.project import scaffold, write_new

EXAMPLE = Path(__file__).resolve().parents[2] / "examples/plugins/hello"
BASE = read_manifest(EXAMPLE / "mantle-plugin.toml")
SOURCE = (EXAMPLE / "hello.py").read_bytes()


@record_schema("reading", version=2)
class Reading(BaseModel):
    score: int


@tool("lab.save", action_class="record.write")
async def save(ctx: Context, score: int) -> str:
    await ctx.records.put("reading", "first", {"score": score})
    return "saved"


@on_event("run.ended")
async def finished(ctx: Context, event: dict[str, str]) -> None:
    await ctx.storage.put("latest", event["id"])


async def test_plugin_contributions_are_explicit_and_local_to_the_entry() -> None:
    assert get_args(ActionClass.__value__) == get_args(ServerAction.__value__)
    plugin = Plugin(Reading, save, finished)
    assert plugin.declarations[0].version == 2
    assert plugin.declarations[1].action_class == "record.write"
    assert plugin.validate_record("reading", {"score": 3}) == {"score": 3}
    with pytest.raises(ValidationError):
        plugin.validate_record("reading", {"score": "3"})
    host = FakeHost(records=["reading"], events=["run.ended"])
    assert await plugin.invoke("lab.save", host.context, {"score": 3}) == "saved"
    assert await host.context.records.list("reading") == [{"score": 3}]
    assert host.calls[0].params == {"kind": "reading", "key": "first", "body": {"score": 3}}
    await plugin.dispatch("run.ended", host.context, {"id": "run-1"})
    assert host.subscriptions == {"run.ended"}
    assert await host.context.storage.get("latest") == "run-1"
    with pytest.raises(KeyError):
        await Plugin().invoke("lab.save", host.context, {"score": 3})
    with pytest.raises(KeyError):
        await Plugin().dispatch("run.ended", host.context, {})
    with pytest.raises(TypeError):
        await plugin.invoke("lab.save", host.context, {"ctx": {}, "score": 2})


def test_rejects_invalid_registrations() -> None:
    with pytest.raises(ValueError):
        Plugin(save, save)
    with pytest.raises(TypeError):
        Plugin(lambda: None)
    with pytest.raises(TypeError):
        tool("bad", action_class="read")(lambda: None)
    with pytest.raises(ValueError):
        tool("bad", action_class="unknown")
    with pytest.raises(ValueError):
        on_event("changed")(save)
    with pytest.raises(ValueError):
        record_schema("reading", version=True)
    with pytest.raises(ValueError):
        record_schema("r" * 65, version=1)(BaseModel)
    with pytest.raises(TypeError):
        record_schema("sample", version=1)(str)
    with pytest.raises(TypeError):
        FakeHost(records="reading")


def test_registration_rejects_handlers_that_cannot_be_called() -> None:
    async def one(ctx: Context) -> None:
        pass

    async def positional(ctx: Context, value: str, /) -> None:
        pass

    async def keyword(*, ctx: Context) -> None:
        pass

    with pytest.raises(TypeError):
        on_event("changed")(one)
    with pytest.raises(TypeError):
        tool("bad", action_class="read")(positional)
    with pytest.raises(TypeError):
        tool("bad", action_class="read")(keyword)


def test_record_must_serialize_to_an_object() -> None:
    @record_schema("sample", version=1)
    class Sample(BaseModel):
        @model_serializer
        def serialize(self) -> str:
            return "scalar"

    with pytest.raises(ValidationError):
        Plugin(Sample).validate_record("sample", {})


async def test_host_never_treats_registration_as_an_approval() -> None:
    host = FakeHost()
    ctx = host.context
    plugin = Plugin(Reading, save, finished)
    for request in [
        plugin.invoke("lab.save", ctx, {"score": 3}),
        plugin.dispatch("run.ended", ctx, {"id": "r"}),
        ctx.records.list("reading"),
        ctx.records.get("reading", "first"),
        ctx.tools.invoke("device.run", {}),
        ctx.memory.recall("query"),
        ctx.notify("message"),
        ctx.http.fetch("https://example.test/"),
        host.call("unknown"),
    ]:
        with pytest.raises(PermissionError):
            await request
    assert not host.calls and not host.notifications and not host.subscriptions


async def test_fake_returns_copies_and_keeps_users_and_storage_separate() -> None:
    a = FakeHost(records=["reading"], storage_bytes=24)
    b = FakeHost(records=["reading"])
    body = {"nested": {"value": "original"}}
    await a.context.records.put("reading", "first", body)
    body["nested"]["value"] = "changed"
    fetched = await a.context.records.get("reading", "first")
    assert fetched == {"nested": {"value": "original"}}
    fetched.clear()
    assert await a.context.records.list("reading") == [{"nested": {"value": "original"}}]
    assert a.calls[0].params["body"] == {"nested": {"value": "original"}}
    assert await b.context.records.get("reading", "first") is None
    await a.context.storage.put("name", "Ada")
    with pytest.raises(ValueError, match="quota"):
        await a.context.storage.put("name", "中" * 10)
    assert await a.context.storage.get("name") == "Ada"
    assert await b.context.storage.get("name") is None
    await a.context.storage.delete("name")
    assert await a.context.storage.get("name") is None


async def test_network_memory_and_tools_are_explicit_fixtures_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unexpected(*args: object) -> None:
        pytest.fail("real network access")

    monkeypatch.setattr("socket.getaddrinfo", unexpected)
    monkeypatch.setattr("socket.socket.connect", unexpected)
    host = FakeHost(tools=["notify", "memory.recall", "compute.job"], network=["api.example.test"])
    ctx = host.context
    host.memories = [{"summary": "sample"}]
    host.tool_results["compute.job"] = {"run": "r"}
    host.responses["https://api.example.test/path"] = {"status": 200}
    assert await ctx.memory.recall("query") == [{"summary": "sample"}]
    assert await ctx.tools.invoke("compute.job", {}) == {"run": "r"}
    await ctx.notify("done")
    assert host.notifications == ["done"]
    assert await ctx.http.fetch("https://api.example.test/path") == {"status": 200}
    with pytest.raises(KeyError):
        await ctx.http.fetch("https://api.example.test/unconfigured")
    for url in (
        "http://api.example.test",
        "https://other.example.test",
        "https://api.example.test:443",
        "https://x@api.example.test",
        "https://api.example.test/?a=b",
    ):
        with pytest.raises(PermissionError):
            await ctx.http.fetch(url)


def test_scaffold_build_and_run_the_documented_example(tmp_path: Path) -> None:
    root = tmp_path / "new"
    cmd = ["new", BASE.id, "--directory", str(root), "--panel"]
    assert main(cmd) == 0
    assert main(cmd) == 2
    for filename in ("hello.py", "mantle-plugin.toml", "test_plugin.py", "panel.html"):
        assert (root / filename).read_text("utf-8") == (EXAMPLE / filename).read_text("utf-8")
    assert main(["build", str(root), "--check"]) == 0
    assert main(["test", str(root)]) == 0
    assert "hello" not in sys.modules
    assert main(["new", "../bad", "--directory", str(tmp_path / "bad")]) == 2
    assert not (tmp_path / "bad").exists()


def test_build_refreshes_declarations_without_executing_or_overwriting(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "project"
    scaffold("org.example.study", root, False)
    path = root / "hello.py"
    marker = tmp_path / "executed"
    source = path.read_text("utf-8").replace('"hello.greet"', '"study.greet"')
    path.write_text(source + f"\nopen({str(marker)!r},'w').close()\n", encoding="utf-8")
    assert main(["build", str(root), "--check"]) == 2
    assert main(["test", str(root)]) == 2
    assert main(["build", str(root)]) == 0
    result = parse_manifest(capsys.readouterr().out.encode())
    assert result.contributes.tools[0].name == "study.greet"
    assert read_manifest(root / "mantle-plugin.toml") != result
    assert not result.contributes.panels
    dest = tmp_path / "output.toml"
    assert main(["build", str(root), "--output", str(dest)]) == 0
    assert read_manifest(dest) == result
    assert main(["build", str(root), "--output", str(dest)]) == 2
    assert not marker.exists()


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ('"greeting", "latest"', '"unknown", "latest"'),
        ('"greeting", "latest"', 'name, "latest"'),
        ('@on_event("run.ended")', '@on_event("another.event")'),
        (
            'await ctx.storage.put("last_run", event["id"])',
            'await ctx.tools.invoke("compute.job",{})',
        ),
        ('await ctx.storage.put("last_run", event["id"])', 'await ctx.memory.recall("query")'),
        ('await ctx.storage.put("last_run", event["id"])', 'await ctx.notify("message")'),
        (
            'await ctx.storage.put("last_run", event["id"])',
            'await ctx.http.fetch("https://api.example.test/rpc")',
        ),
        ("await ctx.records.put", "alias=ctx.records.put\n    await alias"),
        ("await ctx.records.put", "await ctx.unknown.put"),
        ('action_class="record.write"', 'action_class="unknown"'),
        ("version=1", "version=True"),
        ("async def greet", "def greet"),
        ("class Greeting(BaseModel)", "class Greeting"),
        ("class Greeting(BaseModel)", "class Greeting(object)"),
        ("from pydantic import BaseModel", "from other import BaseModel"),
        ("return message.text", "yield message.text"),
        ("name: str) ->", "name: str, /) ->"),
        ("ctx: Context, event: dict[str, str]", "ctx: Context"),
        ("event: dict[str, str]", "*, event: dict[str, str]"),
        ("event: dict[str, str]", "event, extra"),
        ("event: dict[str, str]", "event, *, extra"),
        ("Plugin(Greeting, greet, finished)", "Plugin(Greeting, greet)"),
        ("Plugin(Greeting, greet, finished)", "Plugin(Greeting, greet, greet, finished)"),
        ("Plugin(Greeting, greet, finished)", "Plugin(*items)"),
        ("plugin = Plugin", "plugin = 1\nplugin = Plugin"),
        ("plugin = Plugin", "greet = lambda: None\nplugin = Plugin"),
        ("from mantle_plugin import", "# coding: latin-1\nfrom mantle_plugin import"),
    ],
)
def test_static_build_fails_closed_for_unresolved_permissions_and_ambiguous_entries(
    old: str, new: str
) -> None:
    assert old.encode() in SOURCE
    with pytest.raises(ManifestError):
        from_source(BASE, SOURCE.replace(old.encode(), new.encode()))


def test_build_covers_declared_capabilities_and_preserves_panel() -> None:
    raw = (EXAMPLE / "mantle-plugin.toml").read_bytes()
    base = parse_manifest(
        raw.replace(b"tools = []", b'tools = ["memory.recall","notify","compute.job"]').replace(
            b"network = []", b'network = ["api.example.test"]'
        )
    )
    extended = SOURCE.replace(
        b"    return message.text",
        b"""    await ctx.http.fetch(url="https://api.example.test/rpc")
    await ctx.tools.invoke("compute.job", {})
    await ctx.events.subscribe("run.ended")
    await ctx.memory.recall("query")
    await ctx.notify("done")
    return message.text""",
    )
    result = from_source(base, extended)
    assert result == base and parse_manifest(render(result)) == base
    assert result.contributes.panels[0].name == "hello.panel"


def test_static_errors_do_not_leak_project_contents(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "project"
    scaffold("org.example.study", root, False)
    for data in [b"private-value !", b"\xff", b"x" * (MAX_MANIFEST_BYTES + 1)]:
        (root / "hello.py").write_bytes(data)
        assert main(["build", str(root)]) == 2
        assert "private-value" not in capsys.readouterr().err
    with pytest.raises(ManifestError):
        build(tmp_path)


def test_runner_fails_empty_and_failing_suites(tmp_path: Path) -> None:
    root = tmp_path / "sample"
    scaffold("org.example.sample", root, False)
    for tests in [
        "",
        "raise SystemExit(0)\n",
        "import unittest\nclass T(unittest.TestCase):\n    @unittest.skip('later')\n    def test_skip(self): pass\n",
        "import unittest\nclass T(unittest.TestCase):\n    def test_fail(self): self.fail()\n",
    ]:
        (root / "test_plugin.py").write_text(tests, encoding="utf-8")
        assert main(["test", str(root)]) == 1


def test_failed_output_and_project_publication_can_be_retried(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "sample"
    output = tmp_path / "output.mpk"
    link = os.link

    def fail(src: str, dst: Path) -> None:
        if dst.name in ("test_plugin.py", "output.mpk"):
            raise OSError("simulated disk error")
        link(src, dst)

    with monkeypatch.context() as patch:
        patch.setattr(os, "link", fail)
        with pytest.raises(ManifestError):
            write_new(output, b"data")
        with pytest.raises(ManifestError):
            scaffold("org.example.sample", project, True)
        assert not list(tmp_path.iterdir())
    scaffold("org.example.sample", project, True)
    write_new(output, b"complete")
    assert output.read_bytes() == b"complete"


def test_rollback_preserves_an_unrelated_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = tmp_path / "sample"
    link = os.link

    def conflict(src: str, dst: Path) -> None:
        if dst.name == "test_plugin.py":
            dst.write_bytes(b"someone else's work")
        link(src, dst)

    monkeypatch.setattr(os, "link", conflict)
    with pytest.raises(ManifestError):
        scaffold("org.example.sample", project, False)
    assert list(project.iterdir()) == [project / "test_plugin.py"]
    assert (project / "test_plugin.py").read_bytes() == b"someone else's work"

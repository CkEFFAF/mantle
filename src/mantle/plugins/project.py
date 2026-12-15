"""Local development commands. Only the explicit test command runs project code."""

import json
import os
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile

from .builder import build, from_source, render
from .manifest import MAX_MANIFEST_BYTES, ManifestError, parse_manifest, read_regular

_SOURCE = """from mantle_plugin import Context, Plugin, on_event, record_schema, tool
from pydantic import BaseModel


@record_schema("greeting", version=1)
class Greeting(BaseModel):
    text: str


@tool("hello.greet", action_class="record.write")
async def greet(ctx: Context, name: str) -> str:
    message = Greeting(text=f"Hello, {name}!")
    await ctx.records.put("greeting", "latest", message.model_dump(mode="json"))
    return message.text


@on_event("run.ended")
async def finished(ctx: Context, event: dict[str, str]) -> None:
    await ctx.storage.put("last_run", event["id"])


plugin = Plugin(Greeting, greet, finished)
"""
_TEST = """from unittest import IsolatedAsyncioTestCase

from hello import plugin
from mantle_plugin.testing import FakeHost


class HelloTest(IsolatedAsyncioTestCase):
    async def test_greeting(self) -> None:
        host = FakeHost(records=["greeting"], events=["run.ended"])
        text = await plugin.invoke("hello.greet", host.context, {"name": "Ada"})
        self.assertEqual(text, "Hello, Ada!")
        self.assertEqual(host.calls[0].method, "records.put")
        row = await host.context.records.get("greeting", "latest")
        self.assertEqual(row, {"text": text})
        await plugin.dispatch("run.ended", host.context, {"id": "r1"})
        self.assertEqual(await host.context.storage.get("last_run"), "r1")

    async def test_missing_grant(self) -> None:
        host = FakeHost()
        with self.assertRaises(PermissionError):
            await plugin.invoke("hello.greet", host.context, {"name": "Ada"})
        self.assertFalse(host.calls)
"""
_PANEL = """<!doctype html>
<html lang="en"><meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'">
<title>Greeting</title><p>Hello from Mantle</p></html>
"""


def write_new(path: Path, data: bytes) -> os.stat_result:
    # Publish only a fully closed file. A hard link fails if another writer won the name.
    try:
        with NamedTemporaryFile(dir=path.parent, delete_on_close=False) as out:
            out.write(data)
            out.close()
            identity = os.stat(out.name)
            os.link(out.name, path)
            return identity
    except FileExistsError:
        raise ManifestError("Output already exists") from None
    except OSError:
        raise ManifestError("Cannot create output file") from None


def scaffold(plugin_id: str, root: Path, panel: bool) -> None:
    declaration = (
        f'id = {json.dumps(plugin_id)}\nversion = "0.1.0"\nmantle = ">=0.1.dev0,<2"\n'
        '[runtime]\nkind = "python"\nentry = "hello:plugin"\n'
        '[permissions]\nevents = ["run.ended"]\n'
    )
    if panel:
        declaration += '[[contributes.panels]]\nname = "hello.panel"\n'
    manifest = from_source(parse_manifest(declaration.encode()), _SOURCE.encode())
    rendered = render(manifest)
    try:
        root.mkdir()
    except OSError:
        raise ManifestError("Use a new project directory with an existing parent") from None
    files = {
        "hello.py": _SOURCE.encode(),
        "test_plugin.py": _TEST.encode(),
        "mantle-plugin.toml": rendered,
    }
    if panel:
        files["panel.html"] = _PANEL.encode()
    created: dict[Path, os.stat_result] = {}
    try:
        for filename, data in files.items():
            path = root / filename
            created[path] = write_new(path, data)
    except ManifestError:
        for path, identity in created.items():
            with suppress(OSError):
                if os.path.samestat(identity, path.lstat()):
                    path.unlink()
        with suppress(OSError):
            root.rmdir()
        raise


# A project test is trusted local code. Use a separate interpreter and do not pass server settings.
_RUNNER = """
import runpy, sys, types, unittest
from pathlib import Path
import mantle_plugin.testing
sys.path.insert(0, str(Path.cwd()))
test_plugin = types.ModuleType("test_plugin")
try:
    vars(test_plugin).update(runpy.run_path("test_plugin.py", run_name="test_plugin"))
    suite = unittest.defaultTestLoader.loadTestsFromModule(test_plugin)
except SystemExit:
    sys.exit(1)
result=unittest.TextTestRunner(verbosity=1).run(suite)
if not result.wasSuccessful() or not result.testsRun or result.skipped:
    sys.exit(1)
"""


def run_tests(root: Path) -> int:
    build(root, check=True)
    read_regular(root / "test_plugin.py", MAX_MANIFEST_BYTES)
    keep = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL"}
    try:
        result = subprocess.run(
            [sys.executable, "-I", "-B", "-c", _RUNNER],
            env={k: v for k, v in os.environ.items() if k.upper() in keep},
            cwd=root,
            stdin=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ManifestError("Local test process could not complete") from None
    return 0 if result.returncode == 0 else 1

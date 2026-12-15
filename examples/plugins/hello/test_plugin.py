from unittest import IsolatedAsyncioTestCase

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

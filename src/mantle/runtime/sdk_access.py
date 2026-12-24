"""A bot asks for the experiment SDK on a device, and the owner's yes turns it on (m32 §4.18)."""

from collections.abc import Mapping

from pydantic import JsonValue

from mantle.substrate.device_access_protocol import SDK_ACCESS

from .device_notes import find_device
from .protocol import DeviceBridge, DeviceOffline
from .tool_permissions import ToolPermissions
from .tools import DEVICE_SDK, Tool, ToolContext, ToolError, ToolResult

SDK_FEATURE = "client.sdk.v1"
SDK_ON = (
    "The experiment SDK is on there. A local agent on that device has it from its next turn on "
    "(python -m mantle_sdk); in device.run use: mantle device sdk ARGS"
)


def build_sdk_tool(*, bridge: DeviceBridge, permissions: ToolPermissions) -> Tool:
    async def ask(call: ToolContext, args: Mapping[str, JsonValue]) -> ToolResult:
        device = await find_device(bridge, call, args["device"])
        if not device.online:
            raise ToolError(f"{device.name} is offline", trust="untrusted")
        if SDK_FEATURE not in device.features:
            raise ToolError(f"The Mantle client on {device.name} must be updated first")
        try:
            found = await bridge.invoke(
                call.tenant, device.id, SDK_ACCESS, {}, run_id=call.run.id, timeout_s=40
            )
        except (DeviceOffline, TimeoutError):
            raise ToolError(f"{device.name} did not answer", trust="untrusted") from None
        if not found.ok or not isinstance(found.data, dict):
            raise ToolError(f"{device.name} did not answer", trust="untrusted")
        problem = found.data.get("problem")
        if (found.data.get("own") or found.data.get("stored")) and problem is None:
            return ToolResult(SDK_ON)
        if problem in ("missing", "unreachable") or found.data.get("own"):
            # Asking the owner would not help with any of these.
            raise ToolError(
                {
                    "missing": f"The SDK is not installed with the Mantle client on {device.name}",
                    "unreachable": f"{device.name} has the SDK but cannot reach Mantle with it",
                }.get(str(problem), f"The access token set by hand on {device.name} is refused")
            )
        return await permissions.request_sdk(call, device.id, device.name)

    return Tool(
        DEVICE_SDK,
        "Check that the experiment SDK (mantle_sdk) works on a device. When it is not turned on "
        "there, the owner gets a request to allow it and the work goes on after their answer. Use "
        "this when the SDK says MANTLE_TOKEN is missing, instead of sending them to Settings.",
        {
            "type": "object",
            "properties": {"device": {"type": "string", "minLength": 1, "maxLength": 200}},
            "required": ["device"],
            "additionalProperties": False,
        },
        "read",
        ask,
        resolves_device=True,
        timeout_s=60,
    )

from uuid import UUID

from mantle.core.clock import SystemClock
from mantle.runtime.agent_meter import finish_session
from mantle.substrate.agents_protocol import AgentSession


def test_agent_output_does_not_control_cost_or_workspace_fields() -> None:
    now = SystemClock().now()
    run = AgentSession(UUID(int=1), UUID(int=2), UUID(int=3), 0, {"tier": "acp"}, now)
    report = finish_session(
        run,
        "done",
        now,
        {
            "usage": {"input_tokens": 3, "output_tokens": -10, "secret": "hidden"},
            "delivery": {"branch": "mantle/" + "b" * 32, "patch": "../bad", "secret": "hidden"},
        },
    )
    assert report.usage == {"input_tokens": 3}
    assert report.workspace == {"tier": "acp", "branch": "mantle/" + "b" * 32}

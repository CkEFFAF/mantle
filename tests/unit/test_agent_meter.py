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


def test_patch_digest_belongs_to_the_exact_session():
    now = SystemClock().now()
    session = AgentSession(UUID(int=5), UUID(int=2), UUID(int=3), 0, {"tier": "acp"}, now)
    patch = session.id.hex + ".patch"
    for name, digest, available in [
        (patch, "d" * 64, True),
        (patch, "bad", False),
        ("a" * 32 + ".patch", "d" * 64, False),
    ]:
        record = finish_session(
            session, "done", now, {"delivery": {"patch": name, "patch_sha256": digest}}
        )
        assert ("patch_sha256" in record.workspace) is available

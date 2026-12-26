"""Connection capabilities without importing their operation handlers."""

import os

from .local_model import LocalModel

PROXY = "proxy.v1"
PROXY_SOCKET = "proxy.ws.v1"
RELAY = "relay.v1"
RELAY_ENROLL = "relay.enroll.v1"
AGENT_CATALOG = "agents.v1"
AGENT_PATCH = "agent.patch.v1"
TRANSFER_DIRECT = "transfer.direct.v1"
SYSTEM_STATUS = "system.status.v1"
AGENT_QUOTA = "agent.quota.v1"
AGENT_MODELS = "agent.models.v1"
CLIENT_UPDATE = "client.update.v1"
CLIENT_SDK = "client.sdk.v1"
REMOTE = "remote.v1"
DUTY_WEB = "duty.web.v1"
ADMIN = "admin.v1"
BACKGROUND = "background.v1"
BACKGROUND_SDK = "background.sdk.v1"
PATIENCE = "shell.patience.v1"
GUEST_IMAGE_ENV = "MANTLE_GUEST_IMAGE"

FEATURES = (
    "invoke.v1",
    "call.v1",
    "duty.v1",
    "brief.v1",
    "files",
    "files.v2",
    "files.links.v1",
    "files.delete.v1",
    "files.mkdir.v1",
    "transfer.v1",
    "shell",
    "acp",
    "jobs.v1",
    "outbox",
    PROXY,
    PROXY_SOCKET,
    RELAY,
    RELAY_ENROLL,
    AGENT_CATALOG,
    AGENT_PATCH,
    TRANSFER_DIRECT,
    SYSTEM_STATUS,
    AGENT_QUOTA,
    AGENT_MODELS,
    CLIENT_UPDATE,
    CLIENT_SDK,
    REMOTE,
    DUTY_WEB,
    ADMIN,
    BACKGROUND,
    BACKGROUND_SDK,
    PATIENCE,
)


def advertised_features(local_model: LocalModel | None) -> tuple[str, ...]:
    features = FEATURES
    if os.environ.get("MANTLE_MCP_STDIO"):
        features = (*features, "connector.stdio.v1")
    if os.environ.get(GUEST_IMAGE_ENV):
        from .guest import image

        if image():
            features = (*features, "guest.v1")
    if local_model is not None:
        from mantle_protocol.model_completion import MODEL_COMPLETE, model_id_feature

        return (*features, MODEL_COMPLETE, model_id_feature(local_model.model))
    return features

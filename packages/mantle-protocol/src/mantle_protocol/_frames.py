from collections.abc import Hashable
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    FiniteFloat,
    JsonValue,
    field_serializer,
    model_validator,
)

from ._errors import ErrorCode


def _uuid(value: str) -> str:
    if str(UUID(value)) != value:
        raise ValueError("The identifier must use canonical UUID text")
    return value


def _distinct[T: Hashable](values: list[T]) -> list[T]:
    if len(values) != len(set(values)):
        raise ValueError("The list contains a duplicate entry")
    return values


def _error_code(value: object) -> object:
    return ErrorCode(value) if isinstance(value, str) else value


Uint64 = Annotated[int, Field(ge=0, le=2**64 - 1)]
Version = Annotated[int, Field(ge=1, le=255)]
Versions = Annotated[list[Version], Field(min_length=1, max_length=16), AfterValidator(_distinct)]
Feature = Annotated[str, Field(max_length=64, pattern=r"^[a-z][a-z0-9_.-]*$")]
Features = Annotated[list[Feature], Field(max_length=64), AfterValidator(_distinct)]
Identifier = Annotated[str, Field(min_length=36, max_length=36), AfterValidator(_uuid)]
DisplayText = Annotated[str, Field(min_length=1, max_length=4096)]
InventoryCategory = Literal[
    "system",
    "processor_memory",
    "storage",
    "accelerators",
    "environment",
    "browsers",
    "agents_models",
    "display_power",
    "network",
]


class _WireModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, hide_input_in_errors=True)


class EmptyPayload(_WireModel):
    pass


class HelloPayload(_WireModel):
    versions: Versions
    features: Features
    client_version: str = Field(max_length=64, pattern=r"^[0-9A-Za-z][0-9A-Za-z_.+\-]*$")
    device_id: Identifier


class WelcomePayload(_WireModel):
    version: Literal[4]
    features: Features
    heartbeat_s: int = Field(default=25, ge=1, le=3600)
    server_time: Uint64


class ChallengePayload(_WireModel):
    nonce: bytes = Field(min_length=32, max_length=32)
    server_time: Uint64


class ProofPayload(_WireModel):
    signature: bytes = Field(min_length=64, max_length=64, repr=False)


class InventoryPayload(_WireModel):
    full: bool
    hash: str = Field(min_length=64, max_length=64, pattern=r"^[a-f0-9]{64}$")
    data: dict[InventoryCategory, dict[str, JsonValue]]
    excluded: Annotated[list[InventoryCategory], Field(max_length=9), AfterValidator(_distinct)]

    @model_validator(mode="after")
    def validate_exclusions(self) -> Self:
        if self.data.keys() & set(self.excluded):
            raise ValueError("Excluded inventory categories cannot appear in the report")
        return self


class TimestampPayload(_WireModel):
    ts: Uint64


class RenewCSRPayload(_WireModel):
    csr: str = Field(
        max_length=16_384,
        pattern=r"^-----BEGIN CERTIFICATE REQUEST-----\r?\n"
        r"(?:[A-Za-z0-9+/=]+\r?\n)+-----END CERTIFICATE REQUEST-----\r?\n?$",
        repr=False,
    )


class RenewedPayload(_WireModel):
    certificate_pem: str = Field(
        max_length=16_384,
        pattern=r"^-----BEGIN CERTIFICATE-----\r?\n"
        r"(?:[A-Za-z0-9+/=]+\r?\n)+-----END CERTIFICATE-----\r?\n?$",
        repr=False,
    )


class ErrorPayload(_WireModel):
    code: Annotated[ErrorCode, BeforeValidator(_error_code)]
    message: DisplayText

    @field_serializer("code")
    def serialize_code(self, code: ErrorCode) -> str:
        return code.value


class InvokePayload(_WireModel):
    op: Annotated[str, Field(max_length=128, pattern=r"^[a-z][a-z0-9_-]*(\.[a-z][a-z0-9_-]*)+$")]
    args: dict[str, JsonValue]
    run_id: Identifier
    lease_epoch: Uint64


class ResultPayload(_WireModel):
    ok: bool
    data: JsonValue = None
    error: ErrorPayload | None = None

    @model_validator(mode="after")
    def validate_outcome(self) -> Self:
        if self.ok and self.error is not None:
            raise ValueError("A successful result cannot include an error")
        if not self.ok and (self.error is None or self.data is not None):
            raise ValueError("A failed result requires an error without result data")
        return self


class ProgressPayload(_WireModel):
    percent: FiniteFloat = Field(ge=0, le=100)
    message: DisplayText | None = None


class LogPayload(_WireModel):
    ts: Uint64
    level: Literal["debug", "info", "warning", "error"]
    message: DisplayText


ToolName = Annotated[str, Field(max_length=64, pattern=r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")]


class CallPayload(_WireModel):
    """A tool call a device makes for the operation it is running (``re`` = that invoke)."""

    tool: ToolName
    args: dict[str, JsonValue]


class CallResultPayload(_WireModel):
    ok: bool
    content: Annotated[str, Field(max_length=65536)] = ""
    error: DisplayText | None = None

    @model_validator(mode="after")
    def validate_outcome(self) -> Self:
        if len(self.content.encode()) > 65_536 or (not self.ok and self.content):
            raise ValueError("Invalid call result content")
        if self.ok == (self.error is not None):
            raise ValueError("A call result has content when it succeeds and an error otherwise")
        return self


class _Envelope(_WireModel):
    id: Uint64
    re: Uint64 | None = None

    @model_validator(mode="before")
    @classmethod
    def validate_reply_reference(cls, data: object) -> object:
        if isinstance(data, dict) and "re" in data and data["re"] is None:
            raise ValueError("An explicit reply reference must be an unsigned integer")
        return data


class _ReplyEnvelope(_Envelope):
    re: Uint64 = Field()


class OutboxItem(_WireModel):
    seq: int = Field(ge=1, le=2**63 - 1)
    kind: Literal["run.progress", "run.result"]
    epoch: int = Field(ge=1, le=2**31 - 1)
    run_id: Identifier
    dispatch_id: Identifier
    payload: dict[str, JsonValue]

    @model_validator(mode="after")
    def bounded(self) -> Self:
        if self.kind == "run.progress":
            percent = self.payload.get("percent")
            if (
                set(self.payload) != {"percent"}
                or type(percent) is not int
                or not 0 <= percent <= 100
            ):
                raise ValueError("Expected bounded job progress")
        else:
            code = self.payload.get("exit_code")
            if (
                set(self.payload) != {"exit_code", "timed_out"}
                or type(code) is not int
                or not -(2**31) <= code < 2**32
                or type(self.payload.get("timed_out")) is not bool
            ):
                raise ValueError("Expected a job exit code and timeout flag")
        return self


class OutboxReceipt(_WireModel):
    seq: int = Field(ge=1, le=2**63 - 1)
    result: Literal["applied", "duplicate", "fenced", "rejected"]


class OutboxBatch(_WireModel):
    items: list[OutboxItem] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def ordered(self) -> Self:
        if [i.seq for i in self.items] != sorted({i.seq for i in self.items}):
            raise ValueError("Outbox sequence numbers must strictly increase")
        return self


class OutboxAck(_WireModel):
    results: list[OutboxReceipt] = Field(min_length=1, max_length=256)


class OutboxBatchFrame(_Envelope):
    t: Literal["outbox.batch"] = "outbox.batch"
    p: OutboxBatch


class OutboxAckFrame(_ReplyEnvelope):
    t: Literal["outbox.ack"] = "outbox.ack"
    p: OutboxAck


class HelloFrame(_Envelope):
    t: Literal["hello"] = "hello"
    p: HelloPayload


class WelcomeFrame(_Envelope):
    t: Literal["welcome"] = "welcome"
    p: WelcomePayload


class ChallengeFrame(_Envelope):
    t: Literal["challenge"] = "challenge"
    p: ChallengePayload


class ProofFrame(_Envelope):
    t: Literal["proof"] = "proof"
    p: ProofPayload


class InventoryFrame(_Envelope):
    t: Literal["inventory"] = "inventory"
    p: InventoryPayload


class PingFrame(_Envelope):
    t: Literal["ping"] = "ping"
    p: TimestampPayload


class PongFrame(_Envelope):
    t: Literal["pong"] = "pong"
    p: TimestampPayload


class RenewFrame(_Envelope):
    t: Literal["renew"] = "renew"
    p: EmptyPayload


class RenewCSRFrame(_Envelope):
    t: Literal["renew_csr"] = "renew_csr"
    p: RenewCSRPayload


class RenewedFrame(_Envelope):
    t: Literal["renewed"] = "renewed"
    p: RenewedPayload


class RevokedFrame(_Envelope):
    t: Literal["revoked"] = "revoked"
    p: EmptyPayload


class ErrorFrame(_Envelope):
    t: Literal["error"] = "error"
    p: ErrorPayload


class InvokeFrame(_Envelope):
    t: Literal["invoke"] = "invoke"
    p: InvokePayload


class ResultFrame(_ReplyEnvelope):
    t: Literal["result"] = "result"
    p: ResultPayload


class ProgressFrame(_ReplyEnvelope):
    t: Literal["progress"] = "progress"
    p: ProgressPayload


class LogFrame(_ReplyEnvelope):
    t: Literal["log"] = "log"
    p: LogPayload


class CallFrame(_ReplyEnvelope):
    t: Literal["call"] = "call"
    p: CallPayload


class CallResultFrame(_ReplyEnvelope):
    t: Literal["call_result"] = "call_result"
    p: CallResultPayload


Frame = Annotated[
    HelloFrame
    | WelcomeFrame
    | ChallengeFrame
    | ProofFrame
    | InventoryFrame
    | OutboxBatchFrame
    | OutboxAckFrame
    | PingFrame
    | PongFrame
    | RenewFrame
    | RenewCSRFrame
    | RenewedFrame
    | RevokedFrame
    | ErrorFrame
    | InvokeFrame
    | ResultFrame
    | ProgressFrame
    | LogFrame
    | CallFrame
    | CallResultFrame,
    Field(discriminator="t"),
]

import mantle_protocol as protocol
import msgpack
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import JsonValue

from mantle.core.errors import ErrorCode

DEVICE_ID = "01952f50-98d0-7000-8000-000000000004"
CSR = "-----BEGIN CERTIFICATE REQUEST-----\nAA==\n-----END CERTIFICATE REQUEST-----\n"
CERTIFICATE = "-----BEGIN CERTIFICATE-----\nAA==\n-----END CERTIFICATE-----\n"

UINT = st.integers(min_value=0, max_value=2**64 - 1)
FEATURES = st.lists(st.sampled_from(("inventory.delta", "signed.challenge")), unique=True)
JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers(-(2**63), 2**64 - 1) | st.text(max_size=20),
    lambda children: (
        st.lists(children, max_size=4) | st.dictionaries(st.text(max_size=8), children, max_size=4)
    ),
    max_leaves=12,
)


@given(
    frame_id=UINT,
    timestamp=UINT,
    features=FEATURES,
    nonce=st.binary(min_size=32, max_size=32),
    signature=st.binary(min_size=64, max_size=64),
    data=JSON_VALUES,
    code=st.sampled_from(tuple(protocol.ErrorCode)),
    percent=st.floats(min_value=0, max_value=100, allow_nan=False, allow_infinity=False),
)
@settings(max_examples=60)
def test_every_frame_round_trips_as_messagepack(
    frame_id: int,
    timestamp: int,
    features: list[str],
    nonce: bytes,
    signature: bytes,
    data: JsonValue,
    code: protocol.ErrorCode,
    percent: float,
) -> None:
    error = protocol.ErrorPayload(code=code, message="A device operation failed")
    frames: list[protocol.Frame] = [
        protocol.HelloFrame(
            id=frame_id,
            p=protocol.HelloPayload(
                versions=[4, 3], features=features, client_version="1.2.0-dev", device_id=DEVICE_ID
            ),
        ),
        protocol.WelcomeFrame(
            id=frame_id,
            p=protocol.WelcomePayload(version=4, features=features, server_time=timestamp),
        ),
        protocol.ChallengeFrame(
            id=frame_id, p=protocol.ChallengePayload(nonce=nonce, server_time=timestamp)
        ),
        protocol.ProofFrame(id=frame_id, p=protocol.ProofPayload(signature=signature)),
        protocol.InventoryFrame(
            id=frame_id,
            p=protocol.InventoryPayload(
                full=bool(frame_id & 1),
                hash="a" * 64,
                data={"system": {"sample": data}},
                excluded=["agents_models"],
            ),
        ),
        protocol.PingFrame(id=frame_id, p=protocol.TimestampPayload(ts=timestamp)),
        protocol.OutboxBatchFrame(
            id=frame_id,
            p=protocol.OutboxBatch(
                items=[
                    protocol.OutboxItem(
                        seq=1,
                        kind="run.progress",
                        epoch=1,
                        run_id=DEVICE_ID,
                        dispatch_id=DEVICE_ID,
                        payload={"percent": int(percent)},
                    ),
                    protocol.OutboxItem(
                        seq=2,
                        kind="run.result",
                        epoch=1,
                        run_id=DEVICE_ID,
                        dispatch_id=DEVICE_ID,
                        payload={"exit_code": 0, "timed_out": False},
                    ),
                ]
            ),
        ),
        protocol.OutboxAckFrame(
            id=frame_id,
            re=UINT_BOUNDARY,
            p=protocol.OutboxAck(
                results=[
                    protocol.OutboxReceipt(seq=1, result="applied"),
                    protocol.OutboxReceipt(seq=2, result="fenced"),
                ]
            ),
        ),
        protocol.PongFrame(
            id=frame_id, re=UINT_BOUNDARY, p=protocol.TimestampPayload(ts=timestamp)
        ),
        protocol.RenewFrame(id=frame_id, p=protocol.EmptyPayload()),
        protocol.RenewCSRFrame(id=frame_id, p=protocol.RenewCSRPayload(csr=CSR)),
        protocol.RenewedFrame(id=frame_id, p=protocol.RenewedPayload(certificate_pem=CERTIFICATE)),
        protocol.RevokedFrame(id=frame_id, p=protocol.EmptyPayload()),
        protocol.ErrorFrame(id=frame_id, p=error),
        protocol.InvokeFrame(
            id=frame_id,
            p=protocol.InvokePayload(
                op="compute.job", args={"fixture": data}, run_id=DEVICE_ID, lease_epoch=timestamp
            ),
        ),
        protocol.ResultFrame(
            id=frame_id, re=UINT_BOUNDARY, p=protocol.ResultPayload(ok=True, data=data)
        ),
        protocol.ResultFrame(
            id=frame_id, re=UINT_BOUNDARY, p=protocol.ResultPayload(ok=False, error=error)
        ),
        protocol.ProgressFrame(
            id=frame_id, re=UINT_BOUNDARY, p=protocol.ProgressPayload(percent=percent)
        ),
        protocol.LogFrame(
            id=frame_id,
            re=UINT_BOUNDARY,
            p=protocol.LogPayload(ts=timestamp, level="info", message="A result is ready"),
        ),
        protocol.CallFrame(
            id=frame_id,
            re=UINT_BOUNDARY,
            p=protocol.CallPayload(tool="memory.recall", args={"query": data}),
        ),
        protocol.CallResultFrame(
            id=frame_id, re=UINT_BOUNDARY, p=protocol.CallResultPayload(ok=True, content="found")
        ),
        protocol.CallResultFrame(
            id=frame_id,
            re=UINT_BOUNDARY,
            p=protocol.CallResultPayload(ok=False, error="The tool is not available"),
        ),
    ]
    for frame in frames:
        message = protocol.encode_frame(frame)
        assert protocol.decode_frame(message) == frame
        wire = msgpack.unpackb(message, raw=False)
        assert set(wire) == ({"t", "id", "p", "re"} if frame.re is not None else {"t", "id", "p"})
        assert wire["id"] == frame_id
        assert wire["t"] == frame.t


UINT_BOUNDARY = 2**64 - 1


def test_wire_defaults_and_version_negotiation() -> None:
    payload = protocol.WelcomePayload(version=4, features=[], server_time=1735689600000)
    wire = {
        "t": "welcome",
        "id": 2,
        "p": {"version": 4, "features": [], "server_time": payload.server_time},
    }
    assert protocol.decode_frame(msgpack.packb(wire)) == protocol.WelcomeFrame(id=2, p=payload)
    assert payload.heartbeat_s == 25
    message = msgpack.packb(
        {
            "t": "hello",
            "id": 1,
            "p": {
                "versions": [2, 3],
                "features": [],
                "client_version": "0.1",
                "device_id": DEVICE_ID,
            },
        }
    )
    hello = protocol.decode_frame(message)
    assert isinstance(hello, protocol.HelloFrame)
    with pytest.raises(protocol.ProtocolError) as error:
        protocol.negotiate_version(hello.p.versions)
    assert error.value.close_code is protocol.CloseCode.UNSUPPORTED_VERSION
    assert protocol.negotiate_version([2, 4, 5]) == protocol.VERSION == 4


def test_close_codes_and_error_codes_match_the_wire_contract() -> None:
    assert [code.value for code in protocol.CloseCode] == [4400, 4401, 4406, 4408, 4409, 4429]
    assert {code.value for code in protocol.ErrorCode} == {code.value for code in ErrorCode}


@pytest.mark.parametrize(
    "wire",
    [
        {"t": "unknown", "id": 1, "p": {}},
        {"t": "ping", "id": True, "p": {"ts": 0}},
        {"t": "ping", "id": 1, "re": None, "p": {"ts": 0}},
        {"t": "ping", "id": 1, "p": {"ts": "0"}},
        {"t": "ping", "id": 1, "p": {"ts": -1}},
        {"t": "ping", "id": 1, "p": {"ts": 1, "junk": False}},
        {"t": "ping", "id": 1, "p": {"ts": 1}, "extra": False},
        {"t": "welcome", "id": 1, "p": {"version": 3, "features": [], "server_time": 0}},
        {"t": "welcome", "id": 1, "p": {"features": [], "server_time": 0}},
        {"t": "challenge", "id": 1, "p": {"nonce": b"-" * 31, "server_time": 0}},
        {"t": "challenge", "id": 1, "p": {"nonce": "a" * 32, "server_time": 0}},
        {"t": "proof", "id": 1, "p": {"signature": b"-" * 65}},
        {"t": "renew_csr", "id": 1, "p": {"csr": "arbitrary text"}},
        {"t": "revoked", "id": 1, "p": {"message": "extra field"}},
        {"t": "result", "id": 1, "p": {"ok": True}},
        {"t": "result", "id": 1, "re": 0, "p": {"ok": False}},
        {"t": "progress", "id": 1, "re": 0, "p": {"percent": float("nan")}},
        {"t": "progress", "id": 1, "re": 0, "p": {"percent": 101}},
        {"t": "error", "id": 1, "p": {"code": "unknown-private-value", "message": "Error"}},
        {
            "t": "inventory",
            "id": 1,
            "p": {"full": True, "hash": "a" * 64, "data": {"system": {}}, "excluded": ["system"]},
        },
        {
            "t": "inventory",
            "id": 1,
            "p": {"full": True, "hash": "a" * 64, "data": {"history": {}}, "excluded": []},
        },
        {
            "t": "inventory",
            "id": 1,
            "p": {
                "full": True,
                "hash": "a" * 64,
                "data": {"system": {b"text": "only"}},
                "excluded": [],
            },
        },
        {"t": "result", "id": 1, "re": 0, "p": {"ok": True, "data": msgpack.ExtType(1, b"x")}},
        {"t": "result", "id": 1, "re": 0, "p": {"ok": True, "data": msgpack.Timestamp(0, 0)}},
    ],
)
def test_invalid_payloads_are_rejected_without_echoing_input(wire: object) -> None:
    with pytest.raises(protocol.ProtocolError) as error:
        protocol.decode_frame(msgpack.packb(wire, use_bin_type=True))
    assert error.value.close_code is protocol.CloseCode.INVALID_FRAME
    assert str(error.value) == "Invalid device frame"


def test_duplicate_messagepack_keys_are_rejected_at_all_depths() -> None:
    packer = msgpack.Packer(use_bin_type=True)
    outer = (
        packer.pack_map_header(3)
        + packer.pack("t")
        + packer.pack("ping")
        + packer.pack("id")
        + packer.pack(1)
        + packer.pack("p")
    )
    inner = packer.pack_map_header(2) + (packer.pack("ts") + packer.pack(1)) * 2
    with pytest.raises(protocol.ProtocolError, match="Invalid device frame"):
        protocol.decode_frame(outer + inner)


@pytest.mark.parametrize(
    "message", [b"", b"\xc1", b"\x81", b"\x80\x80", b"x" * (protocol.MAX_FRAME_BYTES + 1)]
)
def test_bad_transport_messages_use_invalid_frame_close_code(message: bytes) -> None:
    with pytest.raises(protocol.ProtocolError) as error:
        protocol.decode_frame(message)
    assert error.value.close_code is protocol.CloseCode.INVALID_FRAME


def test_encoder_enforces_size_and_revalidates_mutable_payloads() -> None:
    frame = protocol.ResultFrame(
        id=1, re=5, p=protocol.ResultPayload(ok=True, data="x" * protocol.MAX_FRAME_BYTES)
    )
    with pytest.raises(protocol.ProtocolError, match="Invalid device frame"):
        protocol.encode_frame(frame)
    hello = protocol.HelloFrame(
        id=2,
        p=protocol.HelloPayload(
            versions=[4], features=["inventory.delta"], client_version="1", device_id=DEVICE_ID
        ),
    )
    hello.p.features.append("inventory.delta")
    with pytest.raises(protocol.ProtocolError, match="Invalid device frame"):
        protocol.encode_frame(hello)


def test_decoder_rejects_excessive_depth_and_node_count() -> None:
    deep: JsonValue = 0
    for _ in range(36):
        deep = [deep]
    for data in (deep, [[None] * 4096 for _ in range(4)]):
        message = msgpack.packb({"t": "result", "id": 1, "re": 0, "p": {"ok": True, "data": data}})
        assert len(message) < protocol.MAX_FRAME_BYTES
        with pytest.raises(protocol.ProtocolError, match="Invalid device frame"):
            protocol.decode_frame(message)


def test_call_results_limit_utf8_bytes_and_do_not_mix_content_with_errors() -> None:
    protocol.CallResultPayload(ok=True, content="好" * 21845 + "x")
    with pytest.raises(ValueError):
        protocol.CallResultPayload(ok=True, content="好" * 21846)
    with pytest.raises(ValueError):
        protocol.CallResultPayload(ok=False, content="private", error="failed")

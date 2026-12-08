from collections.abc import Sequence
from math import isfinite
from typing import Literal

import msgpack  # type: ignore[import-untyped]
from pydantic import TypeAdapter
from pydantic_core import PydanticSerializationError

from ._errors import VERSION, CloseCode, ProtocolError
from ._frames import Frame

MAX_FRAME_BYTES = 1_000_000
MAX_CONTAINER_ENTRIES = 4096
MAX_VALUE_DEPTH = 32
MAX_VALUE_NODES = 16_384
_ADAPTER = TypeAdapter[Frame](Frame)


def _checked_map(entries: list[tuple[object, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in entries:
        if not isinstance(key, str) or key in result:
            raise ValueError("Invalid map key")
        result[key] = value
    return result


def _reject_extension(_code: int, _data: bytes) -> None:
    raise ValueError("Unsupported MessagePack extension")


def _check_tree(value: object) -> None:
    stack = [(value, 1)]
    nodes = 0
    content_size = 0
    while stack:
        item, depth = stack.pop()
        nodes += 1
        if nodes > MAX_VALUE_NODES or depth > MAX_VALUE_DEPTH:
            raise ValueError("Frame structure exceeds its bounds")
        if isinstance(item, dict):
            if len(item) > MAX_CONTAINER_ENTRIES:
                raise ValueError("Invalid frame map")
            for key in item:
                if not isinstance(key, str):
                    raise ValueError("Invalid frame map key")
                content_size += len(key)
            stack.extend((child, depth + 1) for child in item.values())
        elif isinstance(item, list):
            if len(item) > MAX_CONTAINER_ENTRIES:
                raise ValueError("Invalid frame list")
            stack.extend((child, depth + 1) for child in item)
        elif isinstance(item, float):
            if not isfinite(item):
                raise ValueError("Non-finite frame value")
        elif isinstance(item, (str, bytes)):
            content_size += len(item)
        elif item is not None and not isinstance(item, (int, bool)):
            raise ValueError("Unsupported MessagePack type")
        if content_size > MAX_FRAME_BYTES:
            raise ValueError("Frame content exceeds its bounds")


def decode_frame(data: bytes) -> Frame:
    """Decode exactly one bounded binary MessagePack message."""
    if not isinstance(data, bytes) or not 1 <= len(data) <= MAX_FRAME_BYTES:
        raise ProtocolError(CloseCode.INVALID_FRAME, "Invalid device frame")
    try:
        decoded: object = msgpack.unpackb(
            data,
            raw=False,
            strict_map_key=True,
            object_pairs_hook=_checked_map,
            ext_hook=_reject_extension,
            max_map_len=MAX_CONTAINER_ENTRIES,
            max_array_len=MAX_CONTAINER_ENTRIES,
            max_str_len=MAX_FRAME_BYTES,
            max_bin_len=MAX_FRAME_BYTES,
            max_ext_len=0,
        )
        _check_tree(decoded)
        return _ADAPTER.validate_python(decoded)
    except (ValueError, TypeError, RecursionError, msgpack.UnpackException):
        raise ProtocolError(CloseCode.INVALID_FRAME, "Invalid device frame") from None


def encode_frame(frame: Frame) -> bytes:
    """Encode a typed frame and enforce the same bounds as the decoder."""
    try:
        message = frame.model_dump(mode="python", warnings="error")
        if message["re"] is None:
            del message["re"]
        _check_tree(message)
        # Containers in frozen Pydantic models can still be mutated by callers.
        _ADAPTER.validate_python(message)
        packed: object = msgpack.packb(message, use_bin_type=True, strict_types=True)
        if not isinstance(packed, bytes) or len(packed) > MAX_FRAME_BYTES:
            raise ValueError("Invalid frame length")
        return packed
    except (ValueError, TypeError, OverflowError, RecursionError, PydanticSerializationError):
        raise ProtocolError(CloseCode.INVALID_FRAME, "Invalid device frame") from None


def negotiate_version(offered_versions: Sequence[int]) -> Literal[4]:
    if any(type(version) is int and version == VERSION for version in offered_versions):
        return VERSION
    raise ProtocolError(CloseCode.UNSUPPORTED_VERSION, "No common device protocol version")

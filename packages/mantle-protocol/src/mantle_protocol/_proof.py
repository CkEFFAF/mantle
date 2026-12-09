from uuid import UUID


def proof_message(nonce: bytes, device_id: UUID, server_time: int) -> bytes:
    """Encode the v4 signature input with UTC Unix milliseconds and a binary UUID."""
    return nonce + device_id.bytes + server_time.to_bytes(8, "big")

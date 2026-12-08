from .protocol import TrustPort


class FakeTrust(TrustPort):
    """In-memory implementation of the trust boundary."""

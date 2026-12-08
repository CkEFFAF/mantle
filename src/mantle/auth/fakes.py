from .protocol import AuthPort


class FakeAuth(AuthPort):
    """In-memory implementation of the auth boundary."""

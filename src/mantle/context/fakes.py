from .protocol import ContextPort


class FakeContext(ContextPort):
    """In-memory implementation of the context boundary."""

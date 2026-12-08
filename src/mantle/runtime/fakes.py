from .protocol import RuntimePort


class FakeRuntime(RuntimePort):
    """In-memory implementation of the runtime boundary."""

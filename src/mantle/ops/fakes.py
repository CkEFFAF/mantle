from .protocol import OpsPort


class FakeOps(OpsPort):
    """In-memory implementation of the ops boundary."""

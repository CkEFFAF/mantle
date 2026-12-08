from .protocol import FabricPort


class FakeFabric(FabricPort):
    """In-memory implementation of the fabric boundary."""

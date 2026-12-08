from .protocol import ImporterPort


class FakeImporter(ImporterPort):
    """In-memory implementation of the importer boundary."""

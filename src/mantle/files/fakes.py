from .protocol import FilesPort


class FakeFiles(FilesPort):
    """In-memory implementation of the files boundary."""

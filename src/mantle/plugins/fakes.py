from .protocol import PluginsPort


class FakePlugins(PluginsPort):
    """In-memory implementation of the plugins boundary."""

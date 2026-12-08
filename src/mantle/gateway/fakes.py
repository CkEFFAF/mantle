class FakeReadiness:
    def __init__(self, unavailable: tuple[str, ...] = ()) -> None:
        self.dependencies = unavailable

    async def unavailable(self) -> tuple[str, ...]:
        return self.dependencies

"""Stand-ins for `IsolatedMarketCheck`, whose real child process test_market_isolated_check covers."""


class PassingMarketCheck:
    """A check every market's files pass: the sync then reads them in this process, as it does
    after a real child finished within its limits."""

    def __init__(self, *args, **kwargs):
        self.checked: list[tuple[list[str], int]] = []

    def check(self, files, pinned_keys) -> None:
        self.checked.append((list(files), len(pinned_keys)))


class RefusingMarketCheck:
    """A check that refuses with `failure` (a `MarketError`), as the real one does for a file
    over a limit."""

    def __init__(self, failure):
        self._failure = failure

    def check(self, files, pinned_keys) -> None:
        raise self._failure

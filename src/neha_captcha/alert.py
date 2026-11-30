class AlertTimer:
    """Decides when the alert sound plays for one appearance of a dialog."""

    def __init__(self, repeat_s: int) -> None:
        self.repeat_s = repeat_s
        self._last: float | None = None
        self._answered = False

    def appeared(self, now: float) -> bool:
        self._last = now
        self._answered = False
        return True

    def due(self, now: float) -> bool:
        if self.repeat_s <= 0 or self._answered or self._last is None:
            return False
        if now - self._last < self.repeat_s:
            return False
        self._last = now
        return True

    def answered(self) -> None:
        self._answered = True

    def gone(self) -> None:
        self._last = None
        self._answered = False

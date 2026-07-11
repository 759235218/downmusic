from __future__ import annotations

import time
from collections.abc import Callable


class SourceRateState:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._cooldown_deadlines: dict[str, float] = {}
        self._blocked: set[str] = set()

    def cool_down(self, source: str, seconds: float = 1800) -> None:
        if seconds <= 0:
            raise ValueError("cooldown seconds must be positive")
        deadline = self._clock() + seconds
        self._cooldown_deadlines[source] = max(
            deadline,
            self._cooldown_deadlines.get(source, deadline),
        )

    def block(self, source: str) -> None:
        self._blocked.add(source)
        self._cooldown_deadlines.pop(source, None)

    def is_available(self, source: str) -> bool:
        if source in self._blocked:
            return False

        deadline = self._cooldown_deadlines.get(source)
        if deadline is None:
            return True
        if deadline <= self._clock():
            del self._cooldown_deadlines[source]
            return True
        return False

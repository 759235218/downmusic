from __future__ import annotations

import time
from collections.abc import Callable


class SourceRateState:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._cooldown_deadlines: dict[str, float] = {}
        self._blocked: set[str] = set()
        self._last_request_at: float | None = None

    def wait_for_request_slot(
        self,
        interval_seconds: float,
        sleeper: Callable[[float], None],
        clock: Callable[[], float] | None = None,
    ) -> None:
        if interval_seconds <= 0:
            raise ValueError("request interval seconds must be positive")

        request_clock = self._clock if clock is None else clock
        now = request_clock()
        if self._last_request_at is not None:
            remaining = interval_seconds - (now - self._last_request_at)
            if remaining > 0:
                sleeper(remaining)
                now = request_clock()
        self._last_request_at = now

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

    def is_blocked(self, source: str) -> bool:
        return source in self._blocked

    def is_in_cooldown(self, source: str) -> bool:
        deadline = self._cooldown_deadlines.get(source)
        if deadline is None:
            return False
        if deadline <= self._clock():
            del self._cooldown_deadlines[source]
            return False
        return True

    def is_available(self, source: str) -> bool:
        return not self.is_blocked(source) and not self.is_in_cooldown(source)

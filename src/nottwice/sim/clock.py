"""Simulated time: a clock that only moves when something waits or is scheduled.

Nothing in the lab sleeps for real. Waiting moves the clock forward, and events scheduled
for a later time (such as a late commit) run in time order as the clock passes them.
"""

from __future__ import annotations

import heapq
from collections.abc import Callable


class SimClock:
    def __init__(self, start: float = 0.0) -> None:
        self._now = start
        self._queue: list[tuple[float, int, Callable[[], None]]] = []
        self._seq = 0

    def now(self) -> float:
        return self._now

    def schedule(self, at: float, action: Callable[[], None]) -> None:
        """Run `action` when the clock reaches `at` (immediately on the next advance if past)."""
        heapq.heappush(self._queue, (at, self._seq, action))
        self._seq += 1

    def sleep(self, seconds: float) -> None:
        self.advance_to(self._now + max(0.0, seconds))

    def advance_to(self, when: float) -> None:
        while self._queue and self._queue[0][0] <= when:
            at, _, action = heapq.heappop(self._queue)
            self._now = max(self._now, at)
            action()
        self._now = max(self._now, when)

    def pending(self) -> int:
        return len(self._queue)

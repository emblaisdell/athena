"""A time-ordered queue of MarvActions.

Marv is a scheduler: reducing a command yields a list of MarvActions, each with a
trigger time; they go on this priority queue and are popped when due. Firing an
action (play its WAV, print its SRT, run its Action) may reduce a follow-on into
more MarvActions, which are scheduled back here — so the queue is the single
source of pending work.

The queue is a binary heap keyed by (trigger, sequence); the monotonic sequence
breaks ties and keeps MarvActions themselves out of the comparison.
"""

from __future__ import annotations

import heapq
import itertools
import time
from typing import Iterable

from marv_actions import MarvAction


class ActionQueue:
    def __init__(self) -> None:
        self._heap: list[tuple[float, int, MarvAction]] = []
        self._seq = itertools.count()

    def schedule(self, action: MarvAction) -> None:
        """Enqueue one action by its trigger time."""
        heapq.heappush(self._heap, (action.trigger, next(self._seq), action))

    def schedule_all(self, actions: Iterable[MarvAction]) -> None:
        for action in actions:
            self.schedule(action)

    def pop_due(self, now: float | None = None) -> list[MarvAction]:
        """Remove and return every action whose trigger is at or before *now*,
        earliest first. Defaults to the current wall-clock time."""
        if now is None:
            now = time.time()
        due: list[MarvAction] = []
        while self._heap and self._heap[0][0] <= now:
            due.append(heapq.heappop(self._heap)[2])
        return due

    def next_trigger(self) -> float | None:
        """Epoch of the earliest pending action, or None if the queue is empty."""
        return self._heap[0][0] if self._heap else None

    def seconds_until_next(self, now: float | None = None) -> float | None:
        """Seconds until the next action is due (0 if overdue), or None if empty."""
        nxt = self.next_trigger()
        if nxt is None:
            return None
        if now is None:
            now = time.time()
        return max(0.0, nxt - now)

    def __len__(self) -> int:
        return len(self._heap)

    def __bool__(self) -> bool:
        return bool(self._heap)

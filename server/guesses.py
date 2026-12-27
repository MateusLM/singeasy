"""Ends guessing: after so many wrong codes from one address, that address has to wait."""

import time
from collections import deque


class Guesses:
    def __init__(self, most: int, seconds: float) -> None:
        self.most = most
        self.seconds = seconds
        self._wrong: dict[str, deque[float]] = {}  # when, by address, the oldest first

    def _forget(self, now: float) -> None:
        for address, times in list(self._wrong.items()):
            while times and now - times[0] >= self.seconds:
                times.popleft()
            if not times:
                del self._wrong[address]

    def too_many(self, address: str) -> bool:
        self._forget(time.monotonic())
        return len(self._wrong.get(address, ())) >= self.most

    def add(self, address: str) -> None:
        self._wrong.setdefault(address, deque(maxlen=self.most)).append(time.monotonic())

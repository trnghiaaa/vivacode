"""A small in-memory sliding-window rate limiter.

Used for the password-reset limit (3 per email per hour, design section 12).
It lives in the backend process, which is enough because production runs one
Uvicorn worker (engineering guide 4.1). A restart clears it, which at worst
allows a few extra emails. Limits tied to stored rows (sign-in failures,
invites per course) count database rows instead.
"""

import hashlib
import math
import threading
import time
from collections import deque
from collections.abc import Callable


class SlidingWindowLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(raw: str) -> str:
        # Keep only a hash in memory, not the email itself.
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def hit(self, raw_key: str) -> int | None:
        """Record one attempt for `raw_key`.

        Returns None when the attempt is allowed, or the number of seconds until
        the next attempt would be allowed. A refused attempt is not recorded.
        """
        now = self._clock()
        key = self._key(raw_key)
        with self._lock:
            self._prune(now)
            hits = self._hits.setdefault(key, deque())
            if len(hits) >= self.limit:
                return max(1, math.ceil(hits[0] + self.window_seconds - now))
            hits.append(now)
            return None

    def _prune(self, now: float) -> None:
        cutoff = now - self.window_seconds
        for key in list(self._hits):
            hits = self._hits[key]
            while hits and hits[0] <= cutoff:
                hits.popleft()
            if not hits:
                del self._hits[key]

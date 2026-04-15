from __future__ import annotations

"""Sliding-window + concurrency rate limiter for Claude API calls.

Two constraints are enforced:
- max_rpm:        at most N requests per 60-second rolling window
- max_concurrent: at most M in-flight calls simultaneously (semaphore)

Usage::

    limiter = RateLimiter(max_rpm=60, max_concurrent=10)

    # As a context manager (auto-releases concurrency slot)
    with limiter:
        response = client.call(...)

    # Or explicit acquire/release
    limiter.acquire()
    try:
        response = client.call(...)
    finally:
        limiter.release()
"""

import threading
import time
from collections import deque


class RateLimiter:
    """Thread-safe sliding-window RPM limiter with concurrency cap."""

    def __init__(self, max_rpm: int = 60, max_concurrent: int = 10):
        self._max_rpm = max_rpm
        self._window = 60.0  # seconds
        self._timestamps: deque[float] = deque()
        self._rpm_lock = threading.Lock()
        self._semaphore = threading.Semaphore(max_concurrent)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def acquire(self) -> None:
        """Block until both the RPM window and concurrency slot are free."""
        self._wait_for_rpm_slot()
        self._semaphore.acquire()

    def release(self) -> None:
        """Release the concurrency slot after the API call completes."""
        self._semaphore.release()

    def __enter__(self) -> "RateLimiter":
        self.acquire()
        return self

    def __exit__(self, *_: object) -> None:
        self.release()

    # ------------------------------------------------------------------
    # Internal
    # ------------------------------------------------------------------

    def _wait_for_rpm_slot(self) -> None:
        """Busy-sleep until there is room in the rolling RPM window."""
        while True:
            with self._rpm_lock:
                now = time.monotonic()
                cutoff = now - self._window
                # Drop timestamps that have aged out of the window
                while self._timestamps and self._timestamps[0] < cutoff:
                    self._timestamps.popleft()

                if len(self._timestamps) < self._max_rpm:
                    self._timestamps.append(now)
                    return  # got a slot, proceed immediately

                # All slots occupied — wait until the oldest expires
                oldest = self._timestamps[0]
                sleep_for = oldest + self._window - now + 0.05  # tiny buffer

            time.sleep(max(sleep_for, 0.05))

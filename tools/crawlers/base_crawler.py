from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod

from tools.schemas import Criteria, Job

USER_AGENTS = [
    # Real Chrome / Edge on Windows 10 (conservative pool)
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.0.0",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:132.0) "
    "Gecko/20100101 Firefox/132.0",
]


class BaseCrawler(ABC):
    """Abstract base for all job platform crawlers.

    v0.1 scope: synchronous requests-based base. Provides throttling
    and user-agent rotation for ToS-respectful behavior.
    """

    platform_name: str = ""

    def __init__(self, criteria: Criteria):
        self.criteria = criteria
        self._last_request_ts: float = 0.0

    @abstractmethod
    def search(self, keyword: str, max_pages: int) -> list[Job]:
        """Return a list of normalized Job objects."""

    def _throttle(self) -> None:
        """Ensure at least `request_delay_sec` seconds between requests."""
        now = time.time()
        elapsed = now - self._last_request_ts
        if elapsed < self.criteria.request_delay_sec:
            time.sleep(self.criteria.request_delay_sec - elapsed)
        self._last_request_ts = time.time()

    def _pick_ua(self) -> str:
        return random.choice(USER_AGENTS)

    def _headers(self) -> dict[str, str]:
        return {
            "User-Agent": self._pick_ua(),
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-TW,zh;q=0.9,en;q=0.8",
        }

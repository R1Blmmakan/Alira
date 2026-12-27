from __future__ import annotations

from collections import deque
from collections.abc import Callable
from contextvars import ContextVar
import math
import time
from types import TracebackType

_MAX_TRACKED_IPS = 1024


class SlidingWindowRateLimiter:
    """In-memory per-IP sliding window rate limiter with bounded key pruning."""

    def __init__(
        self,
        max_requests: int = 4,
        window_seconds: int = 60,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be > 0")
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}

    def _prune_ip(self, client_ip: str, now: float) -> deque[float] | None:
        cutoff = now - self.window_seconds
        dq = self._hits.get(client_ip)
        if dq is None:
            return None
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if not dq:
            self._hits.pop(client_ip, None)
            return None
        return dq

    def _sweep_stale(self, now: float) -> None:
        if len(self._hits) <= _MAX_TRACKED_IPS:
            return
        for ip in list(self._hits.keys()):
            self._prune_ip(ip, now)

    def allow(self, client_ip: str) -> bool:
        """Return True and consume a request slot if under the limit; otherwise False."""
        now = self._clock()
        self._sweep_stale(now)
        dq = self._prune_ip(client_ip, now)
        if dq is not None and len(dq) >= self.max_requests:
            return False
        if dq is None:
            dq = deque()
            self._hits[client_ip] = dq
        dq.append(now)
        return True

    def retry_after_seconds(self, client_ip: str) -> int:
        """Return whole seconds until the caller's oldest hit expires (0 if allowed now)."""
        now = self._clock()
        dq = self._prune_ip(client_ip, now)
        if dq is None or len(dq) < self.max_requests:
            return 0
        remaining = (dq[0] + self.window_seconds) - now
        return max(1, math.ceil(remaining))


class ConcurrencyGuard:
    """Non-blocking active-run cap that rejects excess callers immediately."""

    def __init__(self, max_concurrent: int = 3) -> None:
        if max_concurrent < 1:
            raise ValueError("max_concurrent must be >= 1")
        self.max_concurrent = max_concurrent
        self._active = 0
        self._caller_stack: ContextVar[tuple[bool, ...]] = ContextVar(
            "alira_concurrency_guard_stack",
            default=(),
        )

    @property
    def active_count(self) -> int:
        return self._active

    def try_acquire(self) -> bool:
        """Acquire a slot immediately, returning False if already at max_concurrent."""
        if self._active >= self.max_concurrent:
            return False
        self._active += 1
        return True

    def release(self) -> None:
        """Release one previously acquired slot."""
        if self._active <= 0:
            raise RuntimeError("ConcurrencyGuard released more times than acquired.")
        self._active -= 1

    async def __aenter__(self) -> bool:
        acquired = self.try_acquire()
        self._caller_stack.set((*self._caller_stack.get(), acquired))
        return acquired

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        stack = self._caller_stack.get()
        if not stack:
            return
        acquired = stack[-1]
        self._caller_stack.set(stack[:-1])
        if acquired:
            self.release()

"""In-memory demo sessions and a bounded login-failure limiter (ADR-028).

- Tokens: ``secrets.token_urlsafe(32)``. Only their SHA-256 digest is kept as the
  dictionary key, so a memory dump of the store does not reveal usable tokens.
- Sessions expire at an absolute time (no sliding renewal). Expired sessions are
  removed on access and whenever a session is created.
- At most ``max_sessions`` sessions: when full, expired ones are dropped first,
  then the oldest sessions.
- Thread-safe (one lock); state lives in one process: run a single worker.
  Restarting the backend ends every session.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from src.utils.clock import Clock, utc_now


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class DemoSession:
    account_id: str
    created_at: datetime
    expires_at: datetime
    remember: bool


class SessionStore:
    def __init__(self, *, max_sessions: int, clock: Clock = utc_now) -> None:
        self._max_sessions = max_sessions
        self._clock = clock
        self._lock = threading.Lock()
        # digest -> session, in creation order (oldest first).
        self._sessions: OrderedDict[str, DemoSession] = OrderedDict()

    def create(self, account_id: str, *, ttl: timedelta, remember: bool) -> tuple[str, DemoSession]:
        token = secrets.token_urlsafe(32)
        now = self._clock()
        session = DemoSession(account_id, now, now + ttl, remember)
        with self._lock:
            self._purge_expired(now)
            while len(self._sessions) >= self._max_sessions:
                self._sessions.popitem(last=False)
            self._sessions[_digest(token)] = session
        return token, session

    def get(self, token: str) -> DemoSession | None:
        key = _digest(token)
        now = self._clock()
        with self._lock:
            session = self._sessions.get(key)
            if session is None:
                return None
            if session.expires_at <= now:
                del self._sessions[key]
                return None
            return session

    def revoke(self, token: str) -> bool:
        with self._lock:
            return self._sessions.pop(_digest(token), None) is not None

    def purge_expired(self) -> int:
        with self._lock:
            return self._purge_expired(self._clock())

    def __len__(self) -> int:
        with self._lock:
            return len(self._sessions)

    def _purge_expired(self, now: datetime) -> int:
        expired = [key for key, s in self._sessions.items() if s.expires_at <= now]
        for key in expired:
            del self._sessions[key]
        return len(expired)


class LoginRateLimiter:
    """Counts failed logins per key within a sliding window (bounded memory)."""

    def __init__(
        self,
        *,
        max_failures: int,
        window_seconds: float,
        max_keys: int = 1024,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._max_failures = max_failures
        self._window = window_seconds
        self._max_keys = max_keys
        self._monotonic = monotonic
        self._lock = threading.Lock()
        self._failures: OrderedDict[str, deque[float]] = OrderedDict()

    def retry_after(self, key: str) -> int | None:
        """Seconds until ``key`` may try again, or ``None`` when not blocked."""
        now = self._monotonic()
        with self._lock:
            attempts = self._recent(key, now)
            if attempts is None or len(attempts) < self._max_failures:
                return None
            return max(1, int(attempts[0] + self._window - now) + 1)

    def record_failure(self, key: str) -> None:
        now = self._monotonic()
        with self._lock:
            attempts = self._recent(key, now) or deque()
            attempts.append(now)
            while len(attempts) > self._max_failures:
                attempts.popleft()
            self._failures[key] = attempts
            self._failures.move_to_end(key)
            while len(self._failures) > self._max_keys:
                self._failures.popitem(last=False)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)

    def __len__(self) -> int:
        with self._lock:
            return len(self._failures)

    def _recent(self, key: str, now: float) -> deque[float] | None:
        attempts = self._failures.get(key)
        if attempts is None:
            return None
        while attempts and attempts[0] <= now - self._window:
            attempts.popleft()
        if not attempts:
            del self._failures[key]
            return None
        return attempts

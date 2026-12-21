from __future__ import annotations

import hmac
import time
from urllib.parse import urlparse


def token_matches(expected: str, provided: str | None) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))


def origin_allowed(origin: str | None, host_header: str | None, scheme: str = "http") -> bool:
    """Same-origin check for state-changing browser requests.

    Requests without an Origin header (CLI, curl) are allowed; browsers always
    send Origin on cross-origin state-changing requests.
    """
    if not origin:
        return True
    try:
        parsed = urlparse(origin)
    except ValueError:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    if not parsed.netloc or not host_header:
        return False
    return parsed.netloc.lower() == host_header.lower()


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
        "font-src 'self' data:; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'"
    ),
}


class LoginLimiter:
    """Tiny in-memory limiter for failed auth attempts per client."""

    def __init__(self, max_failures: int = 12, window_s: float = 60.0):
        self.max_failures = max_failures
        self.window_s = window_s
        self._failures: dict[str, list[float]] = {}

    def _prune(self, key: str, now: float) -> list[float]:
        # Keep memory bounded even if many client addresses fail authentication.
        if len(self._failures) > 4096:
            for existing in list(self._failures):
                if not any(now - t < self.window_s for t in self._failures[existing]):
                    self._failures.pop(existing, None)
        items = [t for t in self._failures.get(key, []) if now - t < self.window_s]
        self._failures[key] = items
        return items

    def blocked(self, key: str) -> bool:
        now = time.monotonic()
        return len(self._prune(key, now)) >= self.max_failures

    def fail(self, key: str) -> None:
        now = time.monotonic()
        self._prune(key, now).append(now)

    def reset(self, key: str) -> None:
        self._failures.pop(key, None)

from collections import Counter, deque
from time import monotonic

# Global 5 second interval for unique SOAP poll
POLL_INTERVAL = 5
# 1 hour rolling window
WINDOW = 3600
# 5 status checks per application per hour
STATUS_LIMIT = 5


class RateLimiter:
    def __init__(self) -> None:
        self.last_poll: float | None = None
        self.checks: deque[tuple[float, str]] = deque()

    def record_poll(self, application_id: str | None = None) -> None:
        """Only status checks count toward the per-application limit."""
        self.last_poll = monotonic()
        if application_id is not None:
            self.checks.append((self.last_poll, application_id))

    def polls_allowed(self) -> bool:
        if self.last_poll is None:
            return True
        now = monotonic()
        return now - self.last_poll >= POLL_INTERVAL

    def blocked_applications(self) -> list[str]:
        cutoff = monotonic() - WINDOW
        while self.checks and self.checks[0][0] <= cutoff:
            self.checks.popleft()
        counts = Counter(app for _, app in self.checks)
        return [app for app, count in counts.items() if count >= STATUS_LIMIT]

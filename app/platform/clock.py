"""Clock implementations, shared by every profile."""
from datetime import datetime, timedelta, timezone

from app.platform.ports import Clock


class SystemClock(Clock):
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


class FixedClock(Clock):
    """Replay/test clock: returns the set time until advanced."""

    def __init__(self, start: datetime):
        self._now = start if start.tzinfo else start.replace(tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self._now

    def set(self, when: datetime) -> None:
        self._now = when if when.tzinfo else when.replace(tzinfo=timezone.utc)

    def advance(self, **delta) -> None:
        self._now += timedelta(**delta)

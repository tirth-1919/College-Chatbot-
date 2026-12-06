"""Thread-local cancellation signal for synchronous Celery wrappers awaiting async work."""

from __future__ import annotations

import threading

_context = threading.local()


def set_lease_lost_event(event: threading.Event | None) -> None:
    _context.lease_lost_event = event


def get_lease_lost_event() -> threading.Event | None:
    return getattr(_context, "lease_lost_event", None)

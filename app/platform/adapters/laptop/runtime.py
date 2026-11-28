"""In-process event bus and thread-pool job runner for the laptop profile."""
from __future__ import annotations

import logging
import threading
from collections import defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable

from app.platform.ports import EventBus, JobRunner

logger = logging.getLogger(__name__)


class InProcessEventBus(EventBus):
    """Synchronous: publish() calls each handler in turn. A failing handler is logged, not fatal."""

    def __init__(self):
        self._handlers: dict[str, list[Callable[[dict], None]]] = defaultdict(list)
        self._lock = threading.Lock()

    def subscribe(self, topic: str, handler: Callable[[dict], None]) -> None:
        with self._lock:
            self._handlers[topic].append(handler)

    def publish(self, topic: str, event: dict) -> None:
        with self._lock:
            handlers = list(self._handlers.get(topic, ()))
        for h in handlers:
            try:
                h(event)
            except Exception:
                logger.exception("Event handler for %r failed", topic)


class ThreadPoolJobRunner(JobRunner):
    def __init__(self, max_workers: int = 2):
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="nirikshak-job")

    def submit(self, fn: Callable[..., Any], *args, **kwargs) -> Future:
        return self._pool.submit(fn, *args, **kwargs)

    def shutdown(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait)

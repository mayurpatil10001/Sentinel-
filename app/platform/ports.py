"""
Ports: the only infrastructure interfaces the Nirikshak AI code may use.

The AI (app/nirikshak_ai/) never imports DuckDB, SQLite, Kafka, ... directly.
Each deployment profile (config/profiles/*.yaml) provides adapters for these
ports; moving from the laptop to a cluster means new adapters + a config
change, not new AI code. All state crossing a port is plain data (dicts,
lists, DataFrames, JSON-able values); no binary object serialisation.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from concurrent.futures import Future
from datetime import date, datetime
from typing import Any, Callable, Iterable, Optional

import pandas as pd


class Clock(ABC):
    """Injectable time source, so replays and tests control "now"."""

    @abstractmethod
    def now(self) -> datetime:
        """Current time, timezone-aware (UTC)."""

    def today_ist(self) -> date:
        from datetime import timedelta, timezone
        return self.now().astimezone(timezone(timedelta(hours=5, minutes=30))).date()


class EventBus(ABC):
    """Publish/subscribe of plain-dict events by topic."""

    @abstractmethod
    def publish(self, topic: str, event: dict) -> None: ...

    @abstractmethod
    def subscribe(self, topic: str, handler: Callable[[dict], None]) -> None: ...


class MarketStore(ABC):
    """Tabular market data (bhavcopy, deals, ...), partitioned by trading date."""

    @abstractmethod
    def write(self, dataset: str, day: date, df: pd.DataFrame) -> None:
        """Replace the dataset's partition for `day` with `df` (idempotent)."""

    @abstractmethod
    def read(self, dataset: str, start: Optional[date] = None, end: Optional[date] = None,
             columns: Optional[list[str]] = None) -> pd.DataFrame:
        """Rows with start <= date <= end (inclusive; None = open-ended). Has a `date` column."""

    @abstractmethod
    def dates(self, dataset: str) -> list[date]:
        """Partitions present, ascending."""


class GraphStore(ABC):
    """Weighted directed edges between entities (accounts, clients, scrips)."""

    @abstractmethod
    def add_edges(self, edges: Iterable[tuple[str, str, float, date]]) -> None:
        """(src, dst, weight, day) — weights of the same (src, dst, day) add up."""

    @abstractmethod
    def edges(self, start: Optional[date] = None, end: Optional[date] = None) -> list[tuple[str, str, float]]:
        """Edges with weight summed over the date range."""

    @abstractmethod
    def neighbours(self, node: str) -> list[str]: ...

    @abstractmethod
    def add_links(self, links: Iterable[dict]) -> int:
        """Disclosed links {src, hub, type, day, side, doc}; a link already stored is ignored. Returns the new ones."""

    @abstractmethod
    def links(self, nodes: Iterable[str], start: Optional[date] = None, end: Optional[date] = None) -> list[dict]:
        """Links whose src or hub is one of `nodes`, in a stable order."""

    @abstractmethod
    def clear_links(self) -> None:
        """Delete every link (they are rebuilt from the stored disclosures)."""


class FeatureStore(ABC):
    """Per-entity feature vectors with point-in-time reads (no look-ahead)."""

    @abstractmethod
    def put(self, entity: str, as_of: date, features: dict[str, float], feature_set: str = "v1") -> None: ...

    @abstractmethod
    def get(self, entity: str, as_of: date, feature_set: str = "v1") -> Optional[dict[str, float]]:
        """The latest vector written for a date <= as_of, or None."""


class ModelStore(ABC):
    """Versioned model / knowledge-base state, stored as JSON only."""

    @abstractmethod
    def save(self, name: str, state: dict, meta: Optional[dict] = None) -> int:
        """Store a new version; returns its version number (1, 2, ...)."""

    @abstractmethod
    def load(self, name: str, version: Optional[int] = None) -> Optional[dict]:
        """State of `version` (default: latest), or None if there is none."""

    @abstractmethod
    def versions(self, name: str) -> list[int]: ...


class JobRunner(ABC):
    """Runs background jobs."""

    @abstractmethod
    def submit(self, fn: Callable[..., Any], *args, **kwargs) -> Future: ...

    @abstractmethod
    def shutdown(self, wait: bool = True) -> None: ...


PORTS = {
    "clock": Clock, "event_bus": EventBus, "market_store": MarketStore, "graph_store": GraphStore,
    "feature_store": FeatureStore, "model_store": ModelStore, "job_runner": JobRunner,
}

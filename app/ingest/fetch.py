"""
Polite fetching of public NSE files.

- Every raw file is cached on disk (<data_dir>/raw/<source>/<YYYY-MM-DD>.<ext>)
  and never downloaded again.
- At most one request per host every MIN_INTERVAL_S seconds.
- 404 = no file for that day (holiday / not published) → None.
- 401 / 403 / 429 or exhausted retries = the source refused us → SourceRefused.
  The caller marks it unavailable and stops asking; blocks are never bypassed.
"""
from __future__ import annotations

import threading
import time
from datetime import date
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import requests

from app.ingest.sources import Source
from data.ingest.errors import IngestError
from data.ingest.resilience import retry_with_backoff

MIN_INTERVAL_S = 1.5


class SourceRefused(Exception):
    """The server refused or kept failing; don't ask this source again in this run."""


class _Retryable(IngestError):
    pass


class RawCache:
    def __init__(self, data_dir):
        self.root = Path(data_dir) / "raw"

    def path(self, source: Source, day: date) -> Path:
        return self.root / source.name / f"{day.isoformat()}.{source.ext}"

    def get(self, source: Source, day: date) -> Optional[bytes]:
        p = self.path(source, day)
        return p.read_bytes() if p.exists() else None

    def put(self, source: Source, day: date, raw: bytes) -> None:
        p = self.path(source, day)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".part")
        tmp.write_bytes(raw)
        tmp.replace(p)


    def drop(self, source: Source, day: date) -> None:
        self.path(source, day).unlink(missing_ok=True)


class NSEFetcher:
    """Network fetcher. For "current" sources `day` is only the cache key (the fetch date)."""

    def __init__(self, session=None, min_interval_s: float = MIN_INTERVAL_S):
        if session is None:
            from data.ingest.nse_bhavcopy import _shared_bhav_session
            session = _shared_bhav_session
        self._session = session
        self._min = min_interval_s
        self._last: dict[str, float] = {}
        self._lock = threading.Lock()

    def _wait_turn(self, host: str) -> None:
        with self._lock:
            wait = self._last.get(host, 0.0) + self._min - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last[host] = time.monotonic()

    def fetch(self, source: Source, day: date) -> Optional[bytes]:
        return self.fetch_url(source.url(day), source.name, source.json_api)

    def fetch_url(self, url: str, name: str, json_api: bool = False) -> Optional[bytes]:
        """One file (a filing, an order) with the same rate limit, retries and refusal rules."""
        @retry_with_backoff(max_retries=2, base_delay=2.0, max_delay=20.0, retryable_exceptions=(_Retryable,))
        def get():
            self._wait_turn(urlparse(url).netloc)
            if json_api:
                self._session._ensure_cookies()
                # No brotli decoder is installed, so never accept "br".
                r = self._session._session.get(url, timeout=30, headers={
                    "Accept": "application/json", "Accept-Encoding": "gzip, deflate"})
            elif urlparse(url).netloc.endswith(("nseindia.com", "nseindia.in")):
                r = self._session.get(url)
            else:
                r = requests.get(url, timeout=60, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"})
            if r.status_code in (500, 502, 503, 504):
                raise _Retryable(f"HTTP {r.status_code} from {url}")
            return r

        try:
            r = get()
        except Exception as e:  # retries exhausted / network down
            raise SourceRefused(f"{name}: {e}") from e
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise SourceRefused(f"{name}: HTTP {r.status_code} from {url}")
        return r.content


class DirectoryFetcher:
    """Offline fetcher for tests and replays: serves recorded files from a directory tree.

    Layout: <root>/<YYYYMMDD>/<basename of the source URL>. Missing file → None (like a 404).
    """

    def __init__(self, root):
        self.root = Path(root)
        self.calls: list[tuple[str, date]] = []

    def fetch(self, source: Source, day: date) -> Optional[bytes]:
        self.calls.append((source.name, day))
        name = urlparse(source.url(day)).path.rsplit("/", 1)[-1]
        p = self.root / day.strftime("%Y%m%d") / name
        if not p.exists() and source.json_api:
            p = p.with_name(name + ".json")
        return p.read_bytes() if p.exists() else None

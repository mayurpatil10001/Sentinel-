"""
MarketStore on the laptop: one Parquet file per (dataset, trading date),
queried with DuckDB.

    <root>/<dataset>/date=YYYY-MM-DD/part-0.parquet

Writes are atomic (temp file + rename) and deterministic: the same
DataFrame written twice gives byte-identical files.
"""
from __future__ import annotations

import os
import re
import threading
from datetime import date
from pathlib import Path
from typing import Optional

import duckdb
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from app.platform.ports import MarketStore

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _check_name(dataset: str) -> str:
    if not _NAME.match(dataset):
        raise ValueError(f"Invalid dataset name {dataset!r}: lowercase letters, digits and _ only.")
    return dataset


class ParquetMarketStore(MarketStore):
    """
    Memory: one DuckDB database per store (1 thread, capped memory), a fresh cursor per read, and
    reads one date (file) at a time. Opening a DuckDB instance per call, or reading many days in one
    query, let the process grow by ~1 MB per daily cycle (measured: native memory, not Python objects).
    """

    DERIVED = ("residuals", "anomaly", "network_proximity", "fingerprint_matches", "forecast")     # written by the daily loop (model outputs), not ingested files

    def __init__(self, root: str, memory_limit: str = "256MB", derived_root: Optional[str] = None):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        # The desktop reads the shared backfill (root) but keeps its own model outputs (derived_root), so it
        # never writes into another run's residuals / anomaly scores. Same folder unless configured.
        self.derived_root = Path(derived_root) if derived_root else self.root
        self._db = duckdb.connect(config={"threads": 1, "memory_limit": memory_limit})
        self._lock = threading.Lock()

    def _file(self, dataset: str, day: date) -> Path:
        return self._base(dataset) / f"date={day.isoformat()}" / "part-0.parquet"

    def _base(self, dataset: str) -> Path:
        return (self.derived_root if dataset in self.DERIVED else self.root) / _check_name(dataset)

    def write(self, dataset: str, day: date, df: pd.DataFrame) -> None:
        path = self._file(dataset, day)
        path.parent.mkdir(parents=True, exist_ok=True)
        df = df.drop(columns=["date"], errors="ignore").reset_index(drop=True)
        table = pa.Table.from_pandas(df, preserve_index=False).replace_schema_metadata(None)
        tmp = path.with_suffix(".tmp")
        pq.write_table(table, tmp)
        os.replace(tmp, path)

    def dates(self, dataset: str) -> list[date]:
        base = self._base(dataset)
        if not base.is_dir():
            return []
        return sorted(date.fromisoformat(p.name[5:]) for p in base.iterdir()
                      if p.name.startswith("date=") and (p / "part-0.parquet").exists())

    def _read_day(self, dataset: str, day: date, columns: Optional[list[str]]) -> pd.DataFrame:
        with self._lock:
            cur = self._db.cursor()
        try:
            rel = cur.read_parquet(str(self._file(dataset, day)))
            if columns:
                have = set(rel.columns)
                rel = rel.select(", ".join(f'"{c}"' for c in columns if c in have))
            df = rel.df()
        finally:
            cur.close()
        for c in columns or ():
            if c not in df:
                df[c] = None                 # a column a day doesn't have (schema drift) → missing, like union_by_name
        df["date"] = day
        return df

    def read(self, dataset: str, start: Optional[date] = None, end: Optional[date] = None,
             columns: Optional[list[str]] = None) -> pd.DataFrame:
        days = [d for d in self.dates(dataset) if (start is None or d >= start) and (end is None or d <= end)]
        if not days:
            return pd.DataFrame(columns=(columns or []) + ["date"])
        return pd.concat([self._read_day(dataset, d, columns) for d in days], ignore_index=True)

    def close(self) -> None:
        self._db.close()

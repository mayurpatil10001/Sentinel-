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
    def __init__(self, root: str):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _file(self, dataset: str, day: date) -> Path:
        return self.root / _check_name(dataset) / f"date={day.isoformat()}" / "part-0.parquet"

    def write(self, dataset: str, day: date, df: pd.DataFrame) -> None:
        path = self._file(dataset, day)
        path.parent.mkdir(parents=True, exist_ok=True)
        df = df.drop(columns=["date"], errors="ignore").reset_index(drop=True)
        table = pa.Table.from_pandas(df, preserve_index=False).replace_schema_metadata(None)
        tmp = path.with_suffix(".tmp")
        pq.write_table(table, tmp)
        os.replace(tmp, path)

    def dates(self, dataset: str) -> list[date]:
        base = self.root / _check_name(dataset)
        if not base.is_dir():
            return []
        return sorted(date.fromisoformat(p.name[5:]) for p in base.iterdir()
                      if p.name.startswith("date=") and (p / "part-0.parquet").exists())

    def read(self, dataset: str, start: Optional[date] = None, end: Optional[date] = None,
             columns: Optional[list[str]] = None) -> pd.DataFrame:
        days = [d for d in self.dates(dataset) if (start is None or d >= start) and (end is None or d <= end)]
        if not days:
            return pd.DataFrame(columns=(columns or []) + ["date"])
        files = [str(self._file(dataset, d)) for d in days]
        by_file = {f.replace("\\", "/"): d for f, d in zip(files, days)}
        cols = ", ".join(f'"{c}"' for c in columns) if columns else "*"
        con = duckdb.connect()
        try:  # one query over every file in range; union_by_name tolerates schema drift between days
            df = con.execute(f"SELECT {cols}, filename AS _file FROM read_parquet(?, filename = true, "
                             f"union_by_name = true)", [files]).df()
        finally:
            con.close()
        df["date"] = df.pop("_file").str.replace("\\", "/", regex=False).map(by_file)
        return df.sort_values("date", kind="stable").reset_index(drop=True)

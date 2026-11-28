"""
tests/test_platform_phase_a.py
==============================
Architecture Phase A: ports, laptop adapters, cluster stubs, profile
selection, and the two-format NSE bhavcopy parser (recorded real files in
tests/fixtures/bhavcopy/, no network).
"""
import ast
from datetime import date, datetime, timezone
from pathlib import Path

import pandas as pd
import pytest
import responses as responses_lib

from app.platform import ports
from app.platform.clock import FixedClock, SystemClock
from app.platform.profile import build_platform, load_profile

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures" / "bhavcopy"
LEGACY = FIX / "cm05JUL2024bhav.csv.zip"
UDIFF = FIX / "BhavCopy_NSE_CM_0_0_0_20261127_F_0000.csv.zip"


@pytest.fixture
def laptop(tmp_path):
    p = build_platform("laptop", data_dir=str(tmp_path))
    yield p
    p.job_runner.shutdown()


# ── profiles ──────────────────────────────────────────────────────────────────

def test_laptop_profile_builds_every_port(laptop, tmp_path):
    assert laptop.profile == "laptop" and laptop.data_dir == tmp_path
    for name, port in ports.PORTS.items():
        assert isinstance(getattr(laptop, name), port), name


def test_default_profile_is_laptop(monkeypatch):
    monkeypatch.delenv("NIRIKSHAK_PROFILE", raising=False)
    assert load_profile()["profile"] == "laptop"


@pytest.mark.parametrize("via_env", [False, True])
def test_cluster_profile_fails_with_not_implemented_not_import_error(monkeypatch, tmp_path, via_env):
    if via_env:
        monkeypatch.setenv("NIRIKSHAK_PROFILE", "cluster")
    with pytest.raises(NotImplementedError, match="cluster adapter: see docs/ARCHITECTURE_CLUSTER.md"):
        build_platform(None if via_env else "cluster", data_dir=str(tmp_path))


def test_every_cluster_stub_raises_clearly():
    from app.platform.adapters import cluster

    stubs = [cluster.ClusterEventBus, cluster.ClusterMarketStore, cluster.ClusterGraphStore,
             cluster.ClusterFeatureStore, cluster.ClusterModelStore, cluster.ClusterJobRunner]
    for stub in stubs:
        with pytest.raises(NotImplementedError, match=rf"ARCHITECTURE_CLUSTER\.md \({stub.port} "):
            stub()
    assert {s.port for s in stubs} == {p.__name__ for k, p in ports.PORTS.items() if k != "clock"}


def test_unknown_profile_and_foreign_adapter_rejected(tmp_path, monkeypatch):
    import app.platform.profile as prof

    with pytest.raises(ValueError, match="Unknown profile"):
        load_profile("../../etc")
    (tmp_path / "evil.yaml").write_text(
        "profile: evil\nadapters:\n" + "".join(
            f"  {k}: {{class: 'os:system'}}\n" for k in ports.PORTS), encoding="utf-8")
    monkeypatch.setattr(prof, "PROFILES_DIR", tmp_path)
    with pytest.raises(ValueError, match="must be 'app.platform"):
        build_platform("evil", data_dir=str(tmp_path))


# ── laptop adapters ───────────────────────────────────────────────────────────

def test_market_store_roundtrip_range_and_byte_identical_rewrites(laptop):
    ms = laptop.market_store
    d1, d2, d3 = date(2026, 11, 25), date(2026, 11, 26), date(2026, 11, 27)
    for i, d in enumerate((d3, d1, d2)):
        ms.write("cm_bhavcopy", d, pd.DataFrame({"symbol": ["A", "B"], "close": [1.0 + i, 2.0]}))
    assert ms.dates("cm_bhavcopy") == [d1, d2, d3]
    got = ms.read("cm_bhavcopy", start=d2, end=d3, columns=["symbol", "close"])
    assert list(got["date"].unique()) == [d2, d3] and len(got) == 4
    f = laptop.data_dir / "market" / "cm_bhavcopy" / "date=2026-11-27" / "part-0.parquet"
    before = f.read_bytes()
    ms.write("cm_bhavcopy", d3, pd.DataFrame({"symbol": ["A", "B"], "close": [1.0, 2.0]}))
    assert f.read_bytes() == before                       # idempotent, deterministic
    assert ms.read("nothing_here").empty
    with pytest.raises(ValueError, match="Invalid dataset"):
        ms.write("../x", d1, pd.DataFrame({"a": [1]}))


def test_graph_store_sums_weights_and_lists_neighbours(laptop):
    g = laptop.graph_store
    d = date(2026, 11, 27)
    g.add_edges([("A", "B", 2.0, d), ("A", "B", 3.0, d), ("B", "C", 1.0, date(2026, 11, 28))])
    assert g.edges() == [("A", "B", 5.0), ("B", "C", 1.0)]
    assert g.edges(end=d) == [("A", "B", 5.0)]
    assert g.neighbours("B") == ["A", "C"]


def test_feature_store_is_point_in_time(laptop):
    fs = laptop.feature_store
    fs.put("RELIANCE", date(2026, 11, 25), {"z": 1.0})
    fs.put("RELIANCE", date(2026, 11, 27), {"z": 3.0})
    assert fs.get("RELIANCE", date(2026, 11, 24)) is None
    assert fs.get("RELIANCE", date(2026, 11, 26)) == {"z": 1.0}   # never reads the future
    assert fs.get("RELIANCE", date(2026, 11, 30)) == {"z": 3.0}


def test_model_store_versions_json_only(laptop):
    m = laptop.model_store
    assert m.load("baseline") is None and m.versions("baseline") == []
    assert m.save("baseline", {"mu": [1.0, 2.0]}, meta={"seed": 7}) == 1
    assert m.save("baseline", {"mu": [1.5, 2.0]}) == 2
    assert m.load("baseline") == {"mu": [1.5, 2.0]} and m.load("baseline", 1) == {"mu": [1.0, 2.0]}
    with pytest.raises(TypeError):
        m.save("baseline", {"model": object()})            # not JSON → refused, never pickled
    assert m.versions("baseline") == [1, 2]


def test_event_bus_and_job_runner(laptop):
    seen = []
    laptop.event_bus.subscribe("t", lambda e: 1 / 0)       # a broken handler doesn't stop the others
    laptop.event_bus.subscribe("t", seen.append)
    laptop.event_bus.publish("t", {"x": 1})
    laptop.event_bus.publish("other", {"x": 2})
    assert seen == [{"x": 1}]
    assert laptop.job_runner.submit(lambda a, b: a + b, 2, b=3).result(timeout=5) == 5


def test_clocks():
    c = FixedClock(datetime(2026, 11, 27, 20, 0))           # 20:00 UTC = 01:30 IST next day
    assert c.now().tzinfo == timezone.utc and c.today_ist() == date(2026, 11, 28)
    c.advance(days=1)
    assert c.now() == datetime(2026, 11, 28, 20, 0, tzinfo=timezone.utc)
    assert SystemClock().now().tzinfo is not None


def test_ai_code_imports_no_infrastructure_directly():
    """Part 1: app/nirikshak_ai/ talks to ports only. Global rule: NumPy is its only numeric library
    (PyTorch only under deep/, architecture L3)."""
    banned = {"duckdb", "pyarrow", "sqlite3", "sqlalchemy", "kafka", "fyers_apiv3", "requests",
              "pandas", "scipy", "sklearn", "torch", "yaml", "pickle", "networkx"}
    files = list((ROOT / "app" / "nirikshak_ai").rglob("*.py"))
    assert files, "app/nirikshak_ai/ is expected to exist from Phase C"
    for f in files:
        allowed = {"torch"} if "deep" in f.relative_to(ROOT).parts else set()
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) else [])
            assert not ({n.split(".")[0] for n in names} & banned) - allowed, (f, names)


# ── NSE bhavcopy: legacy + UDiFF → one schema ─────────────────────────────────

def test_url_by_date_from_config():
    from data.ingest.nse_bhavcopy import _bhavcopy_url, is_udiff_date

    assert _bhavcopy_url(date(2024, 7, 5)) == (
        "https://archives.nseindia.com/content/historical/EQUITIES/2024/JUL/cm05JUL2024bhav.csv.zip")
    assert _bhavcopy_url(date(2024, 7, 8)) == (
        "https://nsearchives.nseindia.com/content/cm/BhavCopy_NSE_CM_0_0_0_20240708_F_0000.csv.zip")
    assert not is_udiff_date(date(2024, 7, 5)) and is_udiff_date(date(2024, 7, 8))


def test_both_formats_parse_to_identical_schema():
    from data.ingest.nse_bhavcopy import BHAVCOPY_SCHEMA, _parse_bhavcopy_csv

    old = _parse_bhavcopy_csv(LEGACY.read_bytes(), date(2024, 7, 5))
    new = _parse_bhavcopy_csv(UDIFF.read_bytes(), date(2026, 11, 27))
    assert list(old.columns) == list(new.columns) == list(BHAVCOPY_SCHEMA)
    assert old.dtypes.equals(new.dtypes)
    for df in (old, new):
        assert sorted(df["symbol"]) == ["INFY", "RELIANCE", "SBIN", "TCS"]   # BE / GB / N3 rows dropped
        assert set(df["series"]) == {"EQ"}
    rel_old = old.set_index("symbol").loc["RELIANCE"]
    rel_new = new.set_index("symbol").loc["RELIANCE"]
    assert (rel_old.open, rel_old.close, rel_old.volume, rel_old["isin"]) == (3107.65, 3177.25, 6134855, "INE002A01018")
    assert (rel_new.open, rel_new.close, rel_new.volume, rel_new["isin"]) == (1393.80, 1382.60, 12173225, "INE002A01018")
    assert rel_new.turnover == pytest.approx(16824840078.30)


def test_udiff_missing_column_names_it():
    import io
    import zipfile

    from data.ingest.errors import BhavcopyParseError
    from data.ingest.nse_bhavcopy import _parse_bhavcopy_csv

    z = zipfile.ZipFile(UDIFF)
    text = z.read(z.namelist()[0]).decode().replace("TtlTradgVol", "Volume")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        out.writestr("x.csv", text)
    with pytest.raises(BhavcopyParseError) as e:
        _parse_bhavcopy_csv(buf.getvalue(), date(2026, 11, 27))
    assert "TTLTRADGVOL" in str(e.value)


@responses_lib.activate
def test_fetch_bhavcopy_udiff_date_end_to_end_without_network():
    from data.ingest.nse_bhavcopy import _bhavcopy_url, _delivery_url, fetch_bhavcopy

    d = date(2026, 11, 27)
    responses_lib.add(responses_lib.GET, "https://www.nseindia.com/", status=200)
    responses_lib.add(responses_lib.GET, _bhavcopy_url(d), body=UDIFF.read_bytes(), status=200)
    responses_lib.add(responses_lib.GET, _delivery_url(d), status=404)
    df = fetch_bhavcopy(d)
    assert len(df) == 4 and set(df["date"]) == {d}

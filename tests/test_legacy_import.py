"""
tests/test_legacy_import.py
===========================
First desktop launch: offer to import ./sentinel_dev.db into the empty
%APPDATA% database. Copy only (never move), logged, asked once.
No Qt needed: the question is injected.
"""
import hashlib
import logging
import sqlite3
from pathlib import Path

import pytest

import desktop.settings as settings_mod
from desktop.app import offer_legacy_import
from desktop.legacy_import import import_legacy_db, is_empty, should_offer, table_counts
from desktop.settings import Settings, load_settings


def _make_db(path: Path, instruments=2, alerts=3, keep_open=False):
    con = sqlite3.connect(path)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE instruments (id TEXT PRIMARY KEY, symbol TEXT)")
    con.execute("CREATE TABLE alerts (id TEXT PRIMARY KEY, instrument_id TEXT)")
    con.executemany("INSERT INTO instruments VALUES (?, ?)", [(f"i{i}", f"S{i}") for i in range(instruments)])
    con.executemany("INSERT INTO alerts VALUES (?, ?)", [(f"a{i}", "i0") for i in range(alerts)])
    con.commit()
    if keep_open:
        return con  # rows still only in the -wal file
    con.close()


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def settings_file(tmp_path, monkeypatch):
    path = tmp_path / "appdata" / "settings.json"
    monkeypatch.setattr(settings_mod, "SETTINGS_FILE", path)
    return path


def test_copy_imports_rows_and_leaves_source_untouched(tmp_path, caplog):
    src, dst = tmp_path / "sentinel_dev.db", tmp_path / "appdata" / "nirikshak.db"
    _make_db(src)
    before = (_sha(src), src.stat().st_mtime_ns)

    with caplog.at_level(logging.INFO):
        counts = import_legacy_db(src, dst)

    assert counts == {"instruments": 2, "alerts": 3}
    assert table_counts(dst) == counts
    assert src.exists() and (_sha(src), src.stat().st_mtime_ns) == before  # copy, not move
    assert "instruments=2" in caplog.text and "alerts=3" in caplog.text


def test_copy_includes_rows_still_in_the_wal_file(tmp_path):
    src, dst = tmp_path / "sentinel_dev.db", tmp_path / "out.db"
    con = _make_db(src, keep_open=True)
    try:
        assert import_legacy_db(src, dst) == {"instruments": 2, "alerts": 3}
    finally:
        con.close()


def test_offer_only_when_target_empty(tmp_path):
    legacy = tmp_path / "sentinel_dev.db"
    _make_db(legacy)
    target = tmp_path / "appdata.db"
    assert is_empty(target) and should_offer(legacy, target)          # missing file
    _make_db(target, instruments=0, alerts=0)
    assert is_empty(target) and should_offer(legacy, target)          # schema, no rows
    target.unlink()
    _make_db(target, instruments=1, alerts=0)
    assert not should_offer(legacy, target)                           # has data
    assert not should_offer(None, target)
    assert not should_offer(legacy, legacy)                           # same file


def test_first_launch_accept_imports_and_asks_once(tmp_path, settings_file):
    legacy_dir = tmp_path / "repo"
    legacy_dir.mkdir()
    _make_db(legacy_dir / "sentinel_dev.db")
    s = Settings(db_path=str(tmp_path / "appdata" / "nirikshak.db"))
    asked = []

    counts = offer_legacy_import(s, ask=lambda q: asked.append(q) or True, search_dirs=[legacy_dir])
    assert counts == {"instruments": 2, "alerts": 3}
    assert "not moved or changed" in asked[0]
    assert load_settings(settings_file).legacy_import_offered is True
    assert (legacy_dir / "sentinel_dev.db").exists()

    # Never asked again, even if the desktop DB were empty again.
    assert offer_legacy_import(load_settings(settings_file), ask=lambda q: asked.append(q) or True,
                               search_dirs=[legacy_dir]) == {}
    assert len(asked) == 1


def test_first_launch_decline_imports_nothing(tmp_path, settings_file):
    legacy_dir = tmp_path / "repo"
    legacy_dir.mkdir()
    _make_db(legacy_dir / "sentinel_dev.db")
    target = tmp_path / "appdata" / "nirikshak.db"
    s = Settings(db_path=str(target))

    assert offer_legacy_import(s, ask=lambda q: False, search_dirs=[legacy_dir]) == {}
    assert not target.exists()
    assert load_settings(settings_file).legacy_import_offered is True


def test_no_legacy_db_means_no_question(tmp_path, settings_file):
    s = Settings(db_path=str(tmp_path / "x.db"))
    assert offer_legacy_import(s, ask=lambda q: pytest.fail("should not ask"), search_dirs=[tmp_path]) == {}
    assert load_settings(settings_file).legacy_import_offered is False

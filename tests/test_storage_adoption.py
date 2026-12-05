"""Model-store retention and final-state replay adoption (2026-12-05)."""
from datetime import datetime, timezone

from app.platform.adapters.laptop.sqlite_stores import SQLiteModelStore
from app.services import adopt_service, storage_service


def test_retention_keeps_recent_every_nth_and_lineage():
    vs = list(range(1, 401))
    k = storage_service.keep(vs, {37}, keep_last=20, keep_every=20, max_versions=250)
    assert set(range(381, 401)) <= k and 37 in k                     # recent + referenced by the lineage
    assert 160 in k and 140 not in k and 161 not in k                 # every 20th, only within 250 versions
    assert storage_service.keep([], (), 20, 20, 250) == set()


def test_prune_deletes_old_kb_copies_and_never_briefings(tmp_path):
    ms = SQLiteModelStore(str(tmp_path / "s.db"))
    for i in range(1, 61):
        ms.save("kb", {"day": f"d{i}", "history": {"lineage": [["d3", 3]]}})
        ms.save("daily_briefing", {"day": f"d{i}"})
    out = storage_service.prune(ms, {"keep_last": 5, "keep_every": 20, "max_versions": 250}, vacuum=True)
    assert ms.versions("kb") == [3, 20, 40, 56, 57, 58, 59, 60] and out == {"kb": 52}
    assert len(ms.versions("daily_briefing")) == 60
    assert ms.save("kb", {"day": "d61"}) == 61                         # numbers are never reused


def _store(path, kb_days, brief_days):
    ms = SQLiteModelStore(str(path / "ai_stores.db"))
    for d in kb_days:
        ms.save("kb", {"day": d, "brain": {"who": str(path.name)}, "history": {"lineage": [[d, 99]]}})
    for d in brief_days:
        ms.save("daily_briefing", {"day": d, "who": path.name})
        ms.save("model_lab", {"day": d, "who": path.name})
    return ms


def test_adopt_final_backs_up_keeps_app_history_and_takes_only_the_last_kb(tmp_path, monkeypatch):
    replay, app = tmp_path / "replay", tmp_path / "app"
    replay.mkdir(), app.mkdir()
    _store(replay, ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"], ["2026-12-01", "2026-12-02", "2026-12-04"])
    ms = _store(app, ["2026-12-03", "2026-12-04"], ["2026-12-04"])
    monkeypatch.setattr(adopt_service, "status", lambda m, a: {"same_folder": False, "replay_has_champion": True,
                                                                 "partial": False, "replay_last_day": "2026-12-04"})
    out = adopt_service.adopt_final(replay, app, tmp_path / "backups", datetime(2026, 12, 5, tzinfo=timezone.utc))
    assert ms.versions("kb") == [1, 2, 3] and out["kb_version"] == 3 and out["replay_kb_version"] == 4
    kb = ms.load("kb")
    assert kb["brain"]["who"] == "replay" and kb["history"]["lineage"] == [["2026-12-04", 3]]
    assert ms.load("kb", 2)["brain"]["who"] == "app"                   # the app's own champion stays for rollback
    briefs = [ms.load("daily_briefing", v) for v in ms.versions("daily_briefing")]
    assert [(b["day"], b["who"]) for b in briefs] == [("2026-12-01", "replay"), ("2026-12-02", "replay"),
                                                      ("2026-12-04", "app")]
    events = [ms.load("kb_events", v)["type"] for v in ms.versions("kb_events")]
    assert events == ["champion_backup", "replay_adopted"]
    backup = SQLiteModelStore(out["backup"])
    assert backup.versions("kb") == [1, 2] and not backup.versions("kb_events")

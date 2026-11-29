"""Architecture Phase I: the T3 replay harness runs, writes measured numbers, and labels them SYNTHETIC."""
from tools import t3_replay


def test_t3_replay_harness_runs_and_flags_injected_patterns(tmp_path, monkeypatch):
    monkeypatch.setattr(t3_replay, "ROOT", tmp_path)
    (tmp_path / "docs").mkdir()
    out = t3_replay.main(["--instruments", "4", "--windows", "3", "--rates", "20000,0", "--write"])
    assert len(out["results"]) == 2
    for r in out["results"]:
        assert r["events_per_s"] > 0 and r["windows"] == 12 and r["latency_ms_p50"] is not None
    found, inj = out["results"][1]["found"], out["injected"]
    assert all(found.get(k, 0) >= 1 for k in inj)
    text = (tmp_path / "docs" / "SCALE_TEST.md").read_text(encoding="utf-8")
    assert "SYNTHETIC" in text and "not detection quality on real exchange data" in text

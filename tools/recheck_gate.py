"""
Re-run the L0 gate for one source over days already downloaded — from the raw-file cache only,
never the network — and print before/after counts.

    NIRIKSHAK_DATA_DIR=var/nirikshak python -m tools.recheck_gate fo_bhavcopy
"""
import sys
from collections import Counter
from datetime import date

from app.ingest.backfill import run_backfill
from app.ingest.state import IngestState
from app.platform.profile import build_platform


class CacheOnly:
    """Raw files come from the cache inside run_backfill; anything not cached is 'no file'."""
    def fetch(self, source, day):
        return None


def main():
    name = sys.argv[1] if len(sys.argv) > 1 else "fo_bhavcopy"
    p = build_platform()
    st = IngestState(p.data_dir)
    before = {r["day"]: r["passed"] for r in st.results(name)}
    st.set_baseline(name, None)                 # re-derive any structural change from the start
    first, last = min(before), max(before)
    run_backfill(p, first, last, sources=[name], fetcher=CacheOnly(), force=True)
    after = {r["day"]: r["passed"] for r in st.results(name)}
    failed_before = [d for d, ok in before.items() if not ok]
    now_pass = [d for d in failed_before if after.get(d)]
    newly_failed = [d for d, ok in before.items() if ok and not after.get(d)]
    still = Counter(c["check"] for r in st.results(name) if not r["passed"] for c in r["checks"] if not c["passed"])
    print(f"{name}: {len(before)} downloaded days {first}..{last}")
    print(f"  before: {sum(before.values())} passed, {len(failed_before)} failed")
    print(f"  after:  {sum(after.values())} passed, {sum(not v for v in after.values())} failed")
    print(f"  of the {len(failed_before)} failed days, {len(now_pass)} pass now; previously passing days that fail now: "
          f"{len(newly_failed)}")
    print(f"  checks still failing: {dict(still)}; row-count baseline from: {st.baseline_start(name)}")
    p.job_runner.shutdown()


if __name__ == "__main__":
    main()

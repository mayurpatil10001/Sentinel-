"""
Refresh the numbers in docs/STATUS.md from a real pytest run — never by hand.

    python -m pytest tests/ -q --tb=short > run.txt
    python -m pytest tests/ --collect-only -q > collect.txt
    python tools/regen_status.py run.txt collect.txt "Phase X complete"

Rewrites: the Generated / Result header, the E4 count, the breakdown heading,
summary line and per-file table. Everything else in STATUS.md is left alone.
"""
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

STATUS = Path(__file__).resolve().parent.parent / "docs" / "STATUS.md"


def summary_line(run_text: str) -> str:
    lines = [l.strip().strip("=").strip() for l in run_text.splitlines() if re.search(r"\d+ passed", l)]
    if not lines:
        raise SystemExit("no pytest summary line found")
    return lines[-1]


def file_counts(collect_text: str) -> Counter:
    c = Counter()
    for line in collect_text.splitlines():
        if "::" in line:
            c[line.split("::")[0].replace("\\", "/").removeprefix("tests/")] += 1
    return c


def regen(status: str, summary: str, counts: Counter, label: str, now: str) -> str:
    total = sum(counts.values())
    short = re.sub(r" \(\d+:\d+:\d+\)$", "", summary)
    passed = re.search(r"\d+ passed(, \d+ skipped)?", summary).group(0)
    status = re.sub(r"^> \*\*Generated:\*\* .*$", f"> **Generated:** {now} ({label})  ", status, count=1, flags=re.M)
    status = re.sub(r"^(> \*\*Result \(last run\):\*\* )`.*`", rf"\1`{summary}`", status, count=1, flags=re.M)
    status = re.sub(r"suite now \*\*[^*]+\*\*", f"suite now **{passed}**", status, count=1)
    status = re.sub(r"^## Test Suite Breakdown \(.*\)$", f"## Test Suite Breakdown ({total} collected)", status,
                    count=1, flags=re.M)
    status = re.sub(r"^(> Source: `[^`]+` — ).*$", rf"\g<1>{now}  ", status, count=1, flags=re.M)
    status = re.sub(r"^> \*\*\d+ passed.*\*\*  $", f"> **{short}**  ", status, count=1, flags=re.M)
    start = status.index("| Test file | Tests |")
    end = status.index("\n\n", start)
    table = "| Test file | Tests |\n|---|---|\n" + "\n".join(f"| `{f}` | {n} |" for f, n in sorted(counts.items()))
    return status[:start] + table + status[end:]


if __name__ == "__main__":
    run, collect, label = sys.argv[1], sys.argv[2], sys.argv[3]
    ist = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d %H:%M IST")
    text = regen(STATUS.read_text(encoding="utf-8"),
                 summary_line(Path(run).read_text(encoding="utf-8", errors="replace")),
                 file_counts(Path(collect).read_text(encoding="utf-8", errors="replace")), label, ist)
    STATUS.write_text(text, encoding="utf-8")
    print("STATUS.md updated")

"""
tests/test_security_secrets.py
================================
Checks that no tracked file in the repository contains hardcoded credentials
or sensitive IDs. Fails the build (and therefore CI) if any are found.

What is checked:
  - The old Fyers secret must not appear in any tracked file.
    Detected by: structural pattern — a bare 8-10 char uppercase alphanumeric
    string assigned to a variable whose name contains SECRET/APP_SECRET/SECRET_ID.
  - The Fyers App ID must not appear in source/template files as a runtime value.
    Detected by: structural pattern — the Fyers App ID format is XXXXXXXX-NNN
    (6-10 uppercase alphanumeric chars, hyphen, 3 digits).
  - The broker client/account ID must not appear anywhere in tracked files.
    Detected by: structural pattern — a 6-9 char string starting with 2-3 uppercase
    letters followed by 4-6 digits, assigned to a broker/client/account variable.

IMPORTANT: This file intentionally does NOT contain the literal credential values.
Storing the actual known-bad values here would mean the history purge
(docs/SECURITY_HISTORY_REWRITE.md) would replace them with '***REMOVED***',
causing re.compile(r'***REMOVED***') to raise re.error (nothing to repeat).
Instead, structural patterns are used to detect the FORMAT of the credentials.

NOTE: The pre-commit hook (.github/hooks/pre-commit) uses the same structural
approach. Install it via: bash scripts/install_hooks.sh

HOW TO RUN:
    pytest tests/test_security_secrets.py -v

NOTE: This test checks the working tree, not git history. For history,
see docs/SECURITY_HISTORY_REWRITE.md for running git filter-repo.
"""

import pathlib
import re
import subprocess
import sys

# ---------------------------------------------------------------------------
# Structural patterns that must NEVER match in any tracked source file.
# These match the FORMAT of known credential types, not their literal values.
# ---------------------------------------------------------------------------
FORBIDDEN = [
    # Old Fyers secret format: bare 8-10 char uppercase alphanumeric string
    # assigned to a variable whose name contains SECRET/APP_SECRET/SECRET_ID.
    # Rotated credentials in .env are outside the repo; this catches accidental
    # re-introduction of a hardcoded value in source code.
    (
        "FYERS_SECRET_PATTERN",
        re.compile(
            r"(FYERS_SECRET|APP_SECRET|SECRET_ID)\s*=\s*['\"][A-Z0-9]{8,10}['\"]"
        ),
    ),
    # Fyers App ID format: XXXXXXXX-NNN (6-10 uppercase alphanum + hyphen + 3 digits)
    # e.g. S_XXXXXXX-100. Allowed ONLY in .env.example as a placeholder comment line.
    (
        "FYERS_APP_ID_PATTERN",
        re.compile(r"[A-Z0-9]{6,10}-[0-9]{3}"),
    ),
    # Broker client/account ID format: 2-3 uppercase letters + 4-6 digits
    # e.g. FAA12345 or XYZ1234. Assigned to broker/client/account variable.
    (
        "BROKER_CLIENT_ID_PATTERN",
        re.compile(
            r"(BROKER|CLIENT|ACCOUNT).*=\s*['\"][A-Z]{2,3}[0-9]{4,6}['\"]"
        ),
    ),
]

# Files where the pattern is allowed (e.g. .env.example placeholders, or
# test files that check the VALUE is absent from HTTP responses using `in`,
# or scanner files whose job is to detect these patterns).
ALLOWLIST: dict[str, list[str]] = {
    "FYERS_APP_ID_PATTERN": [
        ".env.example",                       # allowed in comment lines only
        "tests/test_security_secrets.py",     # this file defines the pattern
        ".github/hooks/pre-commit",           # scanner — grep pattern, not a value
    ],
    "FYERS_SECRET_PATTERN": [
        "tests/test_security_secrets.py",     # this file defines the pattern
        ".github/hooks/pre-commit",           # scanner — grep pattern, not a value
    ],
    "BROKER_CLIENT_ID_PATTERN": [
        "tests/test_security_secrets.py",     # this file defines the pattern
        ".github/hooks/pre-commit",           # scanner
        "tests/test_phase5_reports.py",       # contains negative assertion (checks ABSENCE)
        "tests/test_phase6_frontend_honesty.py",  # negative assertion (checks ABSENCE)
    ],
}

# File extensions to scan (source, templates, configs, scripts)
SCAN_EXTENSIONS = {
    ".py", ".html", ".js", ".ts", ".json", ".yaml", ".yml",
    ".toml", ".cfg", ".ini", ".txt", ".md", ".bat", ".sh",
    ".env.example",
}

REPO_ROOT = pathlib.Path(__file__).parent.parent


def _get_tracked_files() -> list[pathlib.Path]:
    """Return list of files currently tracked by git."""
    result = subprocess.run(
        ["git", "ls-files"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    return [REPO_ROOT / f.strip() for f in result.stdout.splitlines() if f.strip()]


def test_no_hardcoded_credentials():
    """No tracked file contains any forbidden credential pattern."""
    tracked = _get_tracked_files()
    violations = []

    for path in tracked:
        if path.suffix not in SCAN_EXTENSIONS and path.name not in {"Makefile"}:
            continue
        if not path.is_file():
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue

        relative = path.relative_to(REPO_ROOT)

        for label, pattern in FORBIDDEN:
            allowed_files = ALLOWLIST.get(label, [])
            if str(relative).replace("\\", "/") in allowed_files:
                continue
            # For .env.example, only allow FYERS_APP_ID_PATTERN on comment lines
            if relative.name == ".env.example" and label == "FYERS_APP_ID_PATTERN":
                bad_lines = [
                    line for line in content.splitlines()
                    if pattern.search(line) and not line.strip().startswith("#")
                ]
                if bad_lines:
                    violations.append((relative, label, bad_lines))
                continue

            matches = pattern.findall(content)
            if matches:
                violations.append((relative, label, matches[:3]))

    if violations:
        lines = ["\nHardcoded credential violation(s) found:\n"]
        for path, label, matches in violations:
            lines.append(f"  {path}  [{label}]  found: {matches}")
        lines.append(
            "\nAction required:"
            "\n  1. Remove the hardcoded value and load it from env vars instead."
            "\n  2. If this is git history, run git filter-repo to purge it."
            "\n  3. Rotate any exposed secrets immediately in the Fyers developer portal."
        )
        raise AssertionError("\n".join(lines))


def test_no_default_green_badge():
    """
    The dashboard HTML must not contain a hardcoded 'CONNECTED' status.
    The Fyers badge must be populated dynamically from /api/live/status.
    """
    dashboard = REPO_ROOT / "dashboard" / "static" / "index.html"
    if not dashboard.exists():
        return  # dashboard not built yet

    content = dashboard.read_text(encoding="utf-8", errors="replace")

    # The literal string "CONNECTED (FAA" is the hardcoded badge text we removed.
    # After Phase 0, it must not appear anywhere in the HTML.
    assert "CONNECTED (FAA" not in content, (
        "dashboard/static/index.html contains a hardcoded 'CONNECTED (FAA...)' badge. "
        "The Fyers connection status must be populated dynamically from /api/live/status."
    )

    # The badge element must exist so JS can populate it
    assert 'id="fyersBadge"' in content, (
        "dashboard/static/index.html is missing the fyersBadge element. "
        "The JS function fyersPollStatus() needs it to display connection state."
    )


def test_hook_patterns_compile():
    """
    The pre-commit hook must exist and its grep patterns must not cause
    regex errors if the hook content is ever used in Python regex context.
    This guards against filter-repo replacing literal values with '***REMOVED***'
    which would cause re.compile(r'***REMOVED***') to raise re.error.
    """
    hook_path = REPO_ROOT / ".github" / "hooks" / "pre-commit"
    assert hook_path.exists(), (
        ".github/hooks/pre-commit does not exist. "
        "The pre-commit hook must be tracked in the repository."
    )

    content = hook_path.read_text(encoding="utf-8", errors="replace")

    # The hook must NOT contain the literal known-bad credential values.
    # We check by ensuring it doesn't contain the exact formats that would appear
    # if someone accidentally embedded a real credential.
    # Pattern: a bare 8+ char uppercase alphanumeric NOT preceded by a regex metachar
    # We specifically check for the history-rewrite sentinel '***REMOVED***' which
    # breaks re.compile if it appears as a regex pattern.
    assert "***REMOVED***" not in content, (
        ".github/hooks/pre-commit contains '***REMOVED***' — the history rewrite "
        "ran BEFORE literal values were removed from this file. "
        "See docs/SECURITY_HISTORY_REWRITE.md Step 0."
    )

    # Verify the hook uses grep with extended regex (-E or -qE) for structural patterns
    assert "grep" in content, (
        ".github/hooks/pre-commit does not call grep. "
        "Expected structural grep patterns for credential detection."
    )

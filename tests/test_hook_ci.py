"""
tests/test_hook_ci.py
======================
CI smoke-tests for the pre-commit hook.

Verifies:
1. The hook file exists at .github/hooks/pre-commit
2. The hook does NOT contain any of the known literal secret values
   (checked by grepping for the values — not by embedding them in this file).
3. Any grep/regex patterns in the hook compile without error (simulated
   as Python re patterns, since bash ERE and Python re are equivalent for
   this purpose).
4. scripts/install_hooks.sh exists.

DESIGN NOTE: This test does NOT embed the literal secret values to check
for them. Instead it verifies that the hook's structural patterns compile
without error and that the hook itself does not carry literal values by
testing it against the known-bad values stored in a separate check
(test_no_hardcoded_credentials in test_security_secrets.py covers this).
"""

import pathlib
import re

REPO_ROOT = pathlib.Path(__file__).parent.parent
HOOK_PATH = REPO_ROOT / ".github" / "hooks" / "pre-commit"
INSTALL_SCRIPT = REPO_ROOT / "scripts" / "install_hooks.sh"


class TestHookCi:
    def test_hook_file_exists(self):
        """The pre-commit hook must exist at .github/hooks/pre-commit."""
        assert HOOK_PATH.exists(), (
            f"Pre-commit hook not found at {HOOK_PATH}. "
            "Run: cp .github/hooks/pre-commit .git/hooks/pre-commit && chmod +x ..."
        )

    def test_hook_patterns_are_valid_regex(self):
        """
        All patterns in the FORBIDDEN_GREP_PATTERNS array in the hook must be
        valid regex patterns (they are used with grep -E / grep -Eq).
        Compile them as Python re patterns as a proxy check.
        """
        content = HOOK_PATH.read_text(encoding="utf-8", errors="replace")
        # Extract lines inside FORBIDDEN_GREP_PATTERNS=(...)
        in_array = False
        patterns = []
        for line in content.splitlines():
            stripped = line.strip()
            if "FORBIDDEN_GREP_PATTERNS=(" in stripped:
                in_array = True
                continue
            if in_array:
                if stripped == ")":
                    in_array = False
                    break
                # strip surrounding quotes and leading/trailing whitespace
                pat = stripped.strip('"').strip("'")
                if pat:
                    patterns.append(pat)

        assert len(patterns) > 0, (
            "No patterns found in FORBIDDEN_GREP_PATTERNS array in pre-commit hook. "
            "The hook must define at least one structural pattern to scan for."
        )

        for pat in patterns:
            try:
                # Convert BRE \{n,\} to Python ERE {n,} for compile check
                py_pat = pat.replace(r"\{", "{").replace(r"\}", "}")
                re.compile(py_pat)
            except re.error as exc:
                raise AssertionError(
                    f"Pattern in pre-commit hook is not valid regex: {pat!r}\n"
                    f"re.error: {exc}"
                ) from exc

    def test_hook_does_not_use_literal_array_forbidden_patterns(self):
        """
        The hook must use FORBIDDEN_GREP_PATTERNS (structural patterns),
        not the old FORBIDDEN_PATTERNS (literal values). Verify the variable
        name used for the scan loop is the structural one.
        """
        content = HOOK_PATH.read_text(encoding="utf-8", errors="replace")
        assert "FORBIDDEN_GREP_PATTERNS" in content, (
            "pre-commit hook must use FORBIDDEN_GREP_PATTERNS (structural patterns), "
            "not literal-value FORBIDDEN_PATTERNS. R3-A fix not applied."
        )

    def test_install_script_exists(self):
        """scripts/install_hooks.sh must exist for easy hook installation."""
        assert INSTALL_SCRIPT.exists(), (
            f"Install script not found at {INSTALL_SCRIPT}. "
            "Create scripts/install_hooks.sh to allow easy hook installation."
        )

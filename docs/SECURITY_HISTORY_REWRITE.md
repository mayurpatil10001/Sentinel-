# SECURITY: Purge Credentials from Git History
## Status: PENDING USER ACTION — do not proceed to Step 3 until you confirm Steps 1 and 2

> **NOTE:** The actual secret values are NOT written in this file.  
> Refer to your Fyers developer portal (myapi.fyers.in) for the current
> App ID (`S08D27**`) and the OLD secret that needs purging.  
> The secret scanner in `tests/test_security_secrets.py` will detect structural
> patterns that match the credential format in any tracked file.

---

> [!IMPORTANT]
> **Step 0 — MERGE THE CODE FIX BEFORE RUNNING THE HISTORY REWRITE**
>
> The R3-A code fix (structural patterns in `tests/test_security_secrets.py` and
> `.github/hooks/pre-commit`) **MUST be merged and pushed to main FIRST**.
>
> Why: `git filter-repo --replace-text` replaces every literal occurrence of the
> old credentials with `***REMOVED***`. If the scanner files still contained the
> literals as regex pattern strings, `re.compile(r"***REMOVED***")` would raise
> `re.error: nothing to repeat` (the `*` is a quantifier with nothing before it),
> breaking both the hook and the CI security test.
>
> Verify before proceeding:
> ```powershell
> cd d:\Sentinel
> python -m pytest tests/test_security_secrets.py -v
> ```
> All tests must pass.

---

## What needs purging

Two values appear in commits `720b9ad`, `6f68912`, and the diff of `93f727e`:

| Item | Placeholder | Commit(s) |
|---|---|---|
| Fyers App ID | `<FYERS_APP_ID>` | 720b9ad, 6f68912, 93f727e diff |
| Fyers App Secret (old) | `<FYERS_APP_SECRET_OLD>` | 720b9ad, 6f68912, 93f727e diff |

Reproduce with (substituting the real values from your portal):
```powershell
git log --all --oneline -S "<FYERS_APP_SECRET_OLD>" --source
git log --all --oneline -S "<FYERS_APP_ID>" --source
```

---

## Step 1 — YOU MUST DO THIS FIRST (cannot be automated)

1. Log in to [myapi.fyers.in](https://myapi.fyers.in)
2. **Rotate the App Secret** — generate a new secret for your app
3. **Revoke all existing access tokens** (the old secret is now invalid)
4. Update your `.env` file (or environment) with `FYERS_SECRET_ID=<new_secret>`
5. Reply "done" so the history rewrite can proceed

> **Why first?** Rotating the secret is what actually protects the account.
> The history rewrite is hygiene only — it does not protect against anyone
> who already cloned the repo before the rewrite, since they already have the
> old value. Once rotated, the leaked value is useless regardless of history.

---

## Step 2 — Reproduce E1 (verify the secret is in history)

```powershell
cd d:\Sentinel
git fetch --unshallow  # only if shallow clone
# substitute <FYERS_APP_SECRET_OLD> and <FYERS_APP_ID> with the real values:
git log --all --oneline -S "<FYERS_APP_SECRET_OLD>" --source
git log --all --oneline -S "<FYERS_APP_ID>" --source
```

Both should return commits. After the rewrite, both should return nothing.

---

## Step 3 — History rewrite (run AFTER steps 0, 1 and 2)

Install `git-filter-repo` if not present:
```powershell
pip install git-filter-repo
```

Create a replacements file `_secrets_to_purge.txt` **outside the repo** (do NOT commit this file).  
**You** must write the real values in this file — they are not stored here:
```
<FYERS_APP_ID>==>REDACTED_APPID
<FYERS_APP_SECRET_OLD>==>REDACTED_SECRET
```

Run the rewrite on all branches:
```powershell
cd d:\Sentinel
git filter-repo --replace-text _secrets_to_purge.txt --force
```

Verify the secrets are gone (substitute real values):
```powershell
git log --all --oneline -S "<FYERS_APP_SECRET_OLD>" --source
git log --all --oneline -S "<FYERS_APP_ID>" --source
# Both must return NO output
```

Then delete the temp file (it contains real secrets):
```powershell
Remove-Item _secrets_to_purge.txt
```

> [!WARNING]
> `git filter-repo` removes the `origin` remote as a safety measure.
> You MUST re-add it before pushing:
> ```powershell
> git remote add origin https://github.com/mayurpatil10001/Sentinel-.git
> git remote -v   # verify it is set correctly
> ```

---

## Step 4 — Force-push all branches AND tags

```powershell
# Force push to remote (this rewrites public history — warn all collaborators)
git push origin --force --all
git push origin --force --tags
```

**Every existing clone** must then run:
```powershell
git fetch origin
git reset --hard origin/main
# or: delete and re-clone
```

> [!CAUTION]
> **GitHub keeps old objects reachable.**  
> After force-pushing, GitHub may still serve old blobs through:
> - Pull-request refs (`refs/pull/*/head`)
> - Cached views and the GitHub web UI for old commits
>
> To request a full garbage collection and cache purge, contact
> [GitHub Support](https://support.github.com) and ask them to run a GC
> on your repository to remove unreachable objects.
>
> Until GitHub Support confirms the purge, treat the secret as potentially
> accessible via GitHub's caches. This is why **rotation (Step 1) is the
> protection; the history rewrite is hygiene.**

---

## Step 5 — Verify (paste the output to confirm)

```powershell
# Substitute real values when running:
git log --all --oneline -S "<FYERS_APP_SECRET_OLD>" --source
git log --all --oneline -S "<FYERS_APP_ID>" --source
git ls-files | Select-String "token"
git check-ignore -v data/fyers_token.json .fyers_token.json
```

Expected output: nothing for the first two commands; gitignore entries for the last two.

---

## What was done in code (already committed)

- `.gitignore` now covers `data/fyers_token.json`, `**/fyers_token.json`, and all `*.token.json`
- `data/ingest/fyers_auth.py`: token default path is `~/.sentinel/fyers_token.json`
  (outside the repo), overridable via `SENTINEL_TOKEN_PATH` env var
- Token is explicitly documented as **plain JSON, NOT encrypted**
- File permissions restricted to owner-only on save (best-effort on Windows)
- The word "encrypted" has been removed from all code comments
- R3-A: Scanner files now use **structural patterns** (not literal credential values),
  so the history rewrite will not break the hook or security tests

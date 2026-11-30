# Known bugs

Bugs we know about but haven't fixed yet. Remove an entry once its fix is merged into `dev`.

## Two sign-in tests fail from 30 Nov 2026 (pinned date)

- **Found:** 30 Nov 2026, on `dev` after PR #4 (sign-in, M1)
- **Area:** Backend core, sign-in tests
- **Severity:** Low. Sign-in works; only the tests are wrong. But they will make CI fail on every pull request once CI is added.

**Failing tests** (`backend/tests/integration/test_auth.py`):

- `test_patch_me_while_locked_allows_profile_and_prefs_but_blocks_password_change` (line 1317)
- `test_patch_me_wrong_current_password_shares_lockout_with_login` (line 1432)

Both now get `401` where they expect `200` or `422`.

**Cause:** each test pins the clock to a fixed date (`fixed_now = datetime(2026, 11, 29, ...)` at lines 1322 and 1437) by patching `auth_service._utc_now`. The sign-in token is created with that time, so it expires 8 hours later, on 29 Nov. But `jwt.decode` in `services/auth.py` (line 215) checks the expiry against the real clock, so from 30 Nov the token is already expired. The tests passed on 29 Nov and fail every day after.

**Fix:** set `fixed_now` relative to the current time instead of a fixed date, for example `datetime.now(UTC).replace(microsecond=0)`, so the token is always valid when the test runs.
